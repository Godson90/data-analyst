"""Strict PDF intake scan (S8): refuse any PDF with a refused action name, and refuse anything
that cannot be inspected exactly.

The file is first read with a small tokenizer over an allowlist of structure:
``N G obj ... endobj`` objects, ``xref`` tables, ``trailer`` dictionaries, ``startxref`` and
comments, with only whitespace between them. Anything else is refused.

Streams are inspected only when that is exact:
- ``/Length`` must be a direct integer; the data is delimited by it and ``endstream`` must follow;
- ``/Filter`` must be absent or the single direct name ``/FlateDecode``; ``/DecodeParms``
  (predictors), ``/F`` and every other filter form are refused;
- inflation must reach the end of the zlib stream and consume all of the data, within a total
  budget;
- ``/ObjStm`` content is parsed again under the same rules; ``/XRefStm`` and ``/Encrypt`` are
  refused.

Names are compared case-sensitively after ``#xx`` escapes are decoded. A refused name anywhere in
a dictionary, array, comment or decoded stream refuses the file.

Defence in depth (R12): the name scan also runs over the whole raw file and over every decoded
stream body (``/XRef`` and ``/ObjStm`` bodies and string contents included), independent of the
parser, so a parser blind spot cannot hide a name. Every classic xref entry, every ``/XRef``
stream entry, every ``/ObjStm`` header offset, every ``startxref`` and every ``/Prev`` must land
exactly on an object or section the parser parsed, so a reader cannot be sent into bytes the
parser read as a string or stream body.

R13: the last ``startxref`` in the file (the one readers use) must be the last one the parser
parsed and may be followed only by whitespace and ``%%EOF``; no stream body, raw or decoded, may
contain ``startxref``, ``%%EOF``, ``xref``, ``trailer`` or an ``N G obj`` header (a file hidden
inside a stream is refused); and finally the bytes are opened with pypdf (strict, already a pinned
runtime dependency) and every object its cross-reference resolves must be one the parser parsed
at the same offset, with no refused name in any dictionary key or name value.
"""

from __future__ import annotations

import io
import logging
import re
import warnings
import zlib

REFUSED_PDF_NAMES = frozenset({
    "JavaScript", "JS",  # script actions and their code
    "Launch",  # runs an external program
    "EmbeddedFile", "EmbeddedFiles",  # carries a file payload
    "URI",  # opens a link
    "OpenAction",  # runs on open
    "AA",  # additional actions: page, field and document triggers
    "SubmitForm",  # sends form data to a URL
    "ImportData",  # pulls data in from a file
    "GoToR", "GoToE",  # jump into another file or an embedded one
    "RichMedia",  # embedded players with their own scripting
    "XFA",  # XML forms, which carry scripts without a /JS name
    "Encrypt",  # content that cannot be inspected
    "XRefStm",  # hybrid references that hide objects from this scan
})
MAX_INFLATED_BYTES = 64 * 1024 * 1024  # total across all streams of one file
MAX_DEPTH = 64

_WS = b"\x00\t\n\x0c\r "
_DELIM = b"()<>[]{}/%"
_REGULAR_END = re.compile(rb"[\x00\t\n\x0c\r ()<>\[\]{}/%]")
_INT = re.compile(rb"[+-]?\d+\Z")
_REAL = re.compile(rb"[+-]?(?:\d+\.\d*|\.\d+)\Z")
_OBJ_HEAD = re.compile(rb"(\d+)[\x00\t\n\x0c\r ]+(\d+)[\x00\t\n\x0c\r ]+obj(?![^\x00\t\n\x0c\r ()<>\[\]{}/%])")
_REF_TAIL = re.compile(rb"[\x00\t\n\x0c\r ]+(\d+)[\x00\t\n\x0c\r ]+R(?![^\x00\t\n\x0c\r ()<>\[\]{}/%])")
_XREF_TOKEN = re.compile(rb"(?:\d+|[nf])(?![^\x00\t\n\x0c\r ])")
_NAME_ESCAPE = re.compile(rb"#([0-9A-Fa-f]{2})")
_ANY_NAME = re.compile(rb"/([^\x00\t\n\x0c\r ()<>\[\]{}/%]+)")
_STRUCT = re.compile(
    rb"(?<![A-Za-z0-9])(?:startxref|%%EOF|xref|trailer)(?![A-Za-z0-9])"
    rb"|\d+[\x00\t\n\x0c\r ]+\d+[\x00\t\n\x0c\r ]+obj(?![A-Za-z0-9])")
_TAIL = re.compile(rb"startxref[\x00\t\n\x0c\r ]+(\d+)[\x00\t\n\x0c\r ]*(?:%%EOF)?"
                   rb"[\x00\t\n\x0c\r ]*\Z")
MAX_WALK_OBJECTS = 500_000
_HEX_OK = re.compile(rb"[0-9A-Fa-f\x00\t\n\x0c\r ]*\Z")


class _Refuse(Exception):
    pass


class Name(str):
    """A decoded PDF name (without the slash)."""


class Ref(tuple):
    pass


def _decode_name(raw: bytes) -> str:
    return _NAME_ESCAPE.sub(lambda m: bytes([int(m.group(1), 16)]), raw).decode("latin-1")


class _Scan:
    def __init__(self) -> None:
        self.names: set[str] = set()
        self.budget = MAX_INFLATED_BYTES
        self.objects: dict[tuple[int, int], set[int]] = {}  # (num, gen) -> start offsets
        self.objstms: dict[int, list[int]] = {}  # container number -> member numbers, in order
        self.xref_offsets: set[int] = set()  # starts of xref tables and xref streams
        self.xref_entries: list[tuple[int, int, int]] = []  # classic (num, offset, gen)
        self.xref_streams: list[tuple[dict, bytes]] = []
        self.startxrefs: list[int] = []
        self.startxref_pos: list[int] = []  # offset of each parsed ``startxref`` keyword
        self.prevs: list[object] = []

    def note_names(self, data: bytes) -> None:
        for m in _ANY_NAME.finditer(data):
            self.names.add(_decode_name(m.group(1)))

    def inflate(self, body: bytes) -> bytes:
        d = zlib.decompressobj()
        try:
            out = d.decompress(body, self.budget + 1)
        except zlib.error as exc:
            raise _Refuse("stream that cannot be inflated for inspection") from exc
        if len(out) > self.budget or d.unconsumed_tail:
            raise _Refuse("stream too large to inspect")
        if not d.eof or d.unused_data:
            raise _Refuse("stream whose compressed data is not exactly its /Length")
        self.budget -= len(out)
        return out


class _Parser:
    def __init__(self, data: bytes, scan: _Scan) -> None:
        self.data, self.pos, self.scan = data, 0, scan

    def skip_ws(self) -> None:
        d, n = self.data, len(self.data)
        while self.pos < n:
            c = d[self.pos:self.pos + 1]
            if c in (b"\x00", b"\t", b"\n", b"\x0c", b"\r", b" "):
                self.pos += 1
            elif c == b"%":
                end = self.pos
                while end < n and d[end] not in b"\r\n":
                    end += 1
                self.scan.note_names(d[self.pos:end])
                self.pos = end
            else:
                return

    def word(self) -> bytes:
        m = _REGULAR_END.search(self.data, self.pos)
        end = m.start() if m else len(self.data)
        w = self.data[self.pos:end]
        self.pos = end
        return w

    def value(self, depth: int = 0):
        if depth > MAX_DEPTH:
            raise _Refuse("objects nested too deeply")
        self.skip_ws()
        d = self.data
        if self.pos >= len(d):
            raise _Refuse("truncated object")
        c = d[self.pos:self.pos + 1]
        if d.startswith(b"<<", self.pos):
            self.pos += 2
            out: dict = {}
            while True:
                self.skip_ws()
                if d.startswith(b">>", self.pos):
                    self.pos += 2
                    return out
                key = self.value(depth + 1)
                if not isinstance(key, Name):
                    raise _Refuse("dictionary key that is not a name")
                if key in out:
                    raise _Refuse("dictionary with a repeated key")
                out[key] = self.value(depth + 1)
        if c == b"<":
            end = d.find(b">", self.pos)
            if end < 0 or not _HEX_OK.match(d[self.pos + 1:end]):
                raise _Refuse("malformed hex string")
            self.pos = end + 1
            return b""
        if c == b"[":
            self.pos += 1
            items = []
            while True:
                self.skip_ws()
                if d.startswith(b"]", self.pos):
                    self.pos += 1
                    return items
                items.append(self.value(depth + 1))
        if c == b"(":
            level, i, n = 1, self.pos + 1, len(d)
            while i < n and level:
                ch = d[i:i + 1]
                if ch == b"\\":
                    i += 1
                elif ch == b"(":
                    level += 1
                elif ch == b")":
                    level -= 1
                i += 1
            if level:
                raise _Refuse("unterminated string")
            self.pos = i
            return b""
        if c == b"/":
            self.pos += 1
            name = Name(_decode_name(self.word()))
            self.scan.names.add(name)
            return name
        if c in (b")", b">", b"]", b"{", b"}"):
            raise _Refuse("unexpected delimiter")
        w = self.word()
        if not w:
            raise _Refuse("unparsed data")
        if _INT.match(w):
            ref = _REF_TAIL.match(d, self.pos)
            if ref and not w.startswith((b"-", b"+")):
                self.pos = ref.end()
                return Ref((int(w), int(ref.group(1))))
            return int(w)
        if _REAL.match(w):
            return float(w)
        if w in (b"true", b"false"):
            return w == b"true"
        if w == b"null":
            return None
        raise _Refuse("unparsed data")

    # -- document structure -------------------------------------------------------------

    def document(self) -> None:
        d = self.data
        while True:
            self.skip_ws()
            if self.pos >= len(d):
                return
            m = _OBJ_HEAD.match(d, self.pos)
            if m:
                start = self.pos
                self.pos = m.end()
                self.scan.objects.setdefault((int(m.group(1)), int(m.group(2))), set()).add(start)
                self.indirect_object(int(m.group(1)), start)
            elif d.startswith(b"xref", self.pos):
                self.scan.xref_offsets.add(self.pos)
                self.pos += 4
                self.xref_table()
            elif d.startswith(b"trailer", self.pos):
                self.pos += 7
                trailer = self.value()
                if not isinstance(trailer, dict):
                    raise _Refuse("trailer that is not a dictionary")
                if "Prev" in trailer:
                    self.scan.prevs.append(trailer["Prev"])
            elif d.startswith(b"startxref", self.pos):
                self.scan.startxref_pos.append(self.pos)
                self.pos += 9
                self.skip_ws()
                w = self.word()
                if not _INT.match(w):
                    raise _Refuse("malformed startxref")
                self.scan.startxrefs.append(int(w))
            else:
                raise _Refuse("unparsed data between objects")

    def _xref_token(self) -> bytes:
        self.skip_ws()
        m = _XREF_TOKEN.match(self.data, self.pos)
        if not m:
            raise _Refuse("malformed xref table")
        self.pos = m.end()
        return m.group()

    def xref_table(self) -> None:
        while True:
            self.skip_ws()
            if self.data.startswith(b"trailer", self.pos):
                return
            first, count = self._xref_token(), self._xref_token()
            if not (first.isdigit() and count.isdigit()) or int(count) > len(self.data):
                raise _Refuse("malformed xref subsection")
            for i in range(int(count)):
                off, gen, kind = self._xref_token(), self._xref_token(), self._xref_token()
                if not (off.isdigit() and gen.isdigit()) or kind not in (b"n", b"f"):
                    raise _Refuse("malformed xref entry")
                if kind == b"n":
                    self.scan.xref_entries.append((int(first) + i, int(off), int(gen)))

    def indirect_object(self, num: int, start: int) -> None:
        d = self.data
        val = self.value()
        self.skip_ws()
        if d.startswith(b"stream", self.pos):
            if not isinstance(val, dict):
                raise _Refuse("stream without a dictionary")
            self.pos += 6
            if d.startswith(b"\r\n", self.pos):
                self.pos += 2
            elif d.startswith(b"\n", self.pos):
                self.pos += 1
            else:
                raise _Refuse("malformed stream keyword")
            length = val.get("Length")
            if not isinstance(length, int) or isinstance(length, bool) or length < 0:
                raise _Refuse("stream without a direct /Length")
            body = d[self.pos:self.pos + length]
            if len(body) != length:
                raise _Refuse("stream shorter than its /Length")
            self.pos += length
            for eol in (b"\r\n", b"\n", b"\r", b""):
                if d.startswith(eol + b"endstream", self.pos):
                    self.pos += len(eol) + 9
                    break
            else:
                raise _Refuse("stream not followed by endstream at its /Length")
            self.inspect_stream(val, body, num, start)
            self.skip_ws()
        if not d.startswith(b"endobj", self.pos):
            raise _Refuse("object not closed by endobj")
        self.pos += 6

    def inspect_stream(self, dic: dict, body: bytes, num: int, start: int) -> None:
        if any(k in dic for k in ("DecodeParms", "DP", "F", "FFilter", "FDecodeParms")):
            raise _Refuse("stream with decode parameters or an external file")
        flt = dic.get("Filter")
        if flt is None:
            data = body
        elif isinstance(flt, Name) and flt in ("FlateDecode", "Fl"):
            data = self.scan.inflate(body)
        else:
            raise _Refuse("stream with a filter that cannot be inspected")
        for part in (body, data):  # a file hidden inside a stream is refused outright
            if _STRUCT.search(part):
                raise _Refuse("stream body containing file structure")
        kind = dic.get("Type")
        self.scan.note_names(data)  # every decoded body, whatever its type
        if kind == "XRef":
            self.scan.xref_offsets.add(start)
            self.scan.xref_streams.append((dic, data))
            if "Prev" in dic:
                self.scan.prevs.append(dic["Prev"])
        elif kind == "ObjStm":
            self.scan.objstms[num] = self.object_stream(dic, data)

    def object_stream(self, dic: dict, data: bytes) -> list[int]:
        count, first = dic.get("N"), dic.get("First")
        if not all(isinstance(x, int) and not isinstance(x, bool) and x >= 0
                   for x in (count, first)) or first > len(data):
            raise _Refuse("malformed object stream")
        header = data[:first].split()
        if len(header) != 2 * count or not all(_INT.match(h) for h in header):
            raise _Refuse("malformed object stream header")
        inner = _Parser(data[first:], self.scan)
        nums = [int(h) for h in header[0::2]]
        offsets = [int(h) for h in header[1::2]]
        if len(set(nums)) != len(nums) or 0 in nums:
            raise _Refuse("malformed object stream header")
        prev_end = 0
        for off in offsets:
            inner.skip_ws()
            # the header offset must reach this member (only whitespace may lie between)
            if off < prev_end or off > inner.pos or inner.data[off:inner.pos].strip(_WS):
                raise _Refuse("object stream offset does not land on a member")
            inner.value()
            prev_end = inner.pos
        inner.skip_ws()
        if inner.pos != len(inner.data):
            raise _Refuse("unparsed data in object stream")
        return nums


def _check_xref_stream(scan: _Scan, dic: dict, data: bytes) -> None:
    w, size, index = dic.get("W"), dic.get("Size"), dic.get("Index", None)
    ints = lambda v: isinstance(v, int) and not isinstance(v, bool) and v >= 0
    if not (isinstance(w, list) and len(w) == 3 and all(ints(x) and x <= 8 for x in w)
            and ints(size)):
        raise _Refuse("malformed xref stream")
    if index is None:
        index = [0, size]
    if not (isinstance(index, list) and len(index) % 2 == 0 and all(ints(x) for x in index)):
        raise _Refuse("malformed xref stream")
    width = sum(w)
    total = sum(index[1::2])
    if width == 0 or total * width != len(data):
        raise _Refuse("xref stream entries do not match its data")
    pos = 0
    for first, count in zip(index[0::2], index[1::2], strict=True):
        for i in range(count):
            row = data[pos:pos + width]
            pos += width
            f = [int.from_bytes(row[a:b], "big") for a, b in
                 ((0, w[0]), (w[0], w[0] + w[1]), (w[0] + w[1], width))]
            kind = f[0] if w[0] else 1
            num = first + i
            if kind == 0:
                continue
            if kind == 1:
                if f[1] not in scan.objects.get((num, f[2]), ()):
                    raise _Refuse("xref stream entry does not land on its object")
            elif kind == 2:
                members = scan.objstms.get(f[1])
                if members is None or f[2] >= len(members) or members[f[2]] != num:
                    raise _Refuse("xref stream entry does not match its object stream member")
            else:
                raise _Refuse("xref stream entry of unknown type")


def _check_offsets(scan: _Scan) -> None:
    for num, off, gen in scan.xref_entries:
        if off not in scan.objects.get((num, gen), ()):
            raise _Refuse("xref entry does not land on its object")
    for dic, data in scan.xref_streams:
        _check_xref_stream(scan, dic, data)
    for off in scan.startxrefs:
        if off not in scan.xref_offsets:
            raise _Refuse("startxref does not land on a cross-reference section")
    for prev in scan.prevs:
        if not isinstance(prev, int) or isinstance(prev, bool) or prev not in scan.xref_offsets:
            raise _Refuse("/Prev does not land on a cross-reference section")


def _check_tail(scan: _Scan, data: bytes) -> None:
    """The last ``startxref`` found by raw search (as readers do) must be the last one parsed,
    point at a parsed cross-reference section, and be followed only by ``%%EOF`` and whitespace."""
    idx = data.rfind(b"startxref")
    m = _TAIL.match(data, idx) if idx >= 0 else None
    if m is None:
        raise _Refuse("no valid startxref at the end of the file")
    if not scan.startxref_pos or scan.startxref_pos[-1] != idx:
        raise _Refuse("the last startxref in the file was not parsed as structure")
    if int(m.group(1)) not in scan.xref_offsets:
        raise _Refuse("the last startxref does not land on a parsed cross-reference section")


class _Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.hit = False

    def emit(self, record: logging.LogRecord) -> None:
        self.hit = True


def _walk_refused(root, reader, seen_budget: list[int]) -> str | None:
    from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject, NameObject

    stack = [root]
    while stack:
        seen_budget[0] -= 1
        if seen_budget[0] < 0:
            raise _Refuse("too many objects to inspect")
        obj = stack.pop()
        if isinstance(obj, IndirectObject):
            continue  # resolved objects are walked from the cross-reference list
        if isinstance(obj, DictionaryObject):
            for k, v in obj.items():
                if str(k).lstrip("/") in REFUSED_PDF_NAMES:
                    return str(k).lstrip("/")
                stack.append(v)
        elif isinstance(obj, ArrayObject):
            stack.extend(obj)
        elif isinstance(obj, NameObject) and str(obj).lstrip("/") in REFUSED_PDF_NAMES:
            return str(obj).lstrip("/")
    return None


def _check_reader_view(data: bytes, scan: _Scan) -> None:
    """Open the bytes with pypdf and compare what it resolves with what the parser parsed."""
    from pypdf import PdfReader
    from pypdf.generic import IndirectObject

    cap, log = _Capture(), logging.getLogger("pypdf")
    log.addHandler(cap)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            reader = PdfReader(io.BytesIO(data), strict=True)
            if reader.is_encrypted:
                raise _Refuse("encrypted PDF")
            ids: list[tuple[int, int]] = []
            for gen, entries in reader.xref.items():
                for num, off in entries.items():
                    if off not in scan.objects.get((num, gen), ()):
                        raise _Refuse("the reader resolves an object the parser did not parse")
                    ids.append((num, gen))
            for num, (stm, idx) in reader.xref_objStm.items():
                members = scan.objstms.get(stm)
                if members is None or idx >= len(members) or members[idx] != num:
                    raise _Refuse("the reader resolves an object stream member the parser "
                                  "did not parse")
                ids.append((num, 0))
            budget = [MAX_WALK_OBJECTS]
            roots = [reader.trailer] + [IndirectObject(n, g, reader).get_object() for n, g in ids]
            for root in roots:
                hit = _walk_refused(root, reader, budget)
                if hit:
                    raise _Refuse(f"contains refused PDF name /{hit}")
    except _Refuse:
        raise
    except Exception as exc:
        raise _Refuse("the reader could not read it exactly") from exc
    finally:
        log.removeHandler(cap)
    if cap.hit:
        raise _Refuse("the reader reported a problem reading it")


def pdf_refusal(data: bytes) -> str | None:
    """Why ``data`` cannot be accepted as a document, or None when it passes."""
    if not data.startswith(b"%PDF-"):
        return "not a PDF file"
    scan = _Scan()
    scan.note_names(data)  # whole raw file, independent of the parser below
    try:
        _Parser(data, scan).document()
        hit = sorted(scan.names & REFUSED_PDF_NAMES)
        if hit:
            return f"contains refused PDF name /{hit[0]}"
        _check_offsets(scan)
        _check_tail(scan, data)
        _check_reader_view(data, scan)
    except _Refuse as exc:
        return str(exc)
    except (ValueError, IndexError, RecursionError, UnicodeError, zlib.error):
        return "cannot be parsed for inspection"
    return None
