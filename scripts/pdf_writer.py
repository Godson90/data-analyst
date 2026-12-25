"""Minimal dependency-free text PDF writer (PDF 1.4, Helvetica, WinAnsi, no compression).

No /CreationDate and no /ID are written, so output is byte-deterministic.
"""

from __future__ import annotations

Run = tuple[float, float, float, tuple[float, float, float], str]


def _esc(text: str) -> bytes:
    raw = text.encode("cp1252")
    return raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


class TextPdf:
    def __init__(self, width: int = 612, height: int = 792) -> None:
        self.width, self.height = width, height
        self._pages: list[list[Run]] = []

    def add_page(self) -> None:
        self._pages.append([])

    def text(self, x: float, y: float, size: float, rgb: tuple[float, float, float],
             text: str) -> None:
        """Add a text run to the current page; rgb components are 0..1, y is from the bottom."""
        self._pages[-1].append((x, y, size, rgb, text))

    def to_bytes(self) -> bytes:
        n = len(self._pages)
        # Objects: 1 catalog, 2 pages, 3 font, then (page, content) pairs.
        kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(n))
        objs: list[bytes] = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode(),
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        ]
        for i, runs in enumerate(self._pages):
            parts = []
            for x, y, size, (r, g, b), text in runs:
                parts.append(
                    f"BT /F1 {size:g} Tf {r:.4f} {g:.4f} {b:.4f} rg {x:g} {y:g} Td (".encode()
                    + _esc(text) + b") Tj ET"
                )
            stream = b"\n".join(parts)
            objs.append(
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {self.width} {self.height}] "
                f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R >>".encode()
            )
            objs.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream
                        + b"\nendstream")
        out = bytearray(b"%PDF-1.4\n")
        offsets = []
        for num, body in enumerate(objs, start=1):
            offsets.append(len(out))
            out += f"{num} 0 obj\n".encode() + body + b"\nendobj\n"
        xref = len(out)
        out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
        for off in offsets:
            out += f"{off:010d} 00000 n \n".encode()
        out += (f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\n"
                f"startxref\n{xref}\n%%EOF\n").encode()
        return bytes(out)
