import hashlib
import json
import threading
from datetime import datetime
from decimal import Decimal

import pytest

from api.audit import GENESIS_HASH, AuditLog, canonical_json


def _lines(path):
    return path.read_text(encoding="utf-8").splitlines()


def _write_lines(path, lines):
    path.write_text("".join(line + "\n" for line in lines), encoding="utf-8")


def _rehash(record):
    body = {k: v for k, v in record.items() if k != "hash"}
    record["hash"] = hashlib.sha256(canonical_json(body)).hexdigest()
    return record


def _seed(path, n=4):
    log = AuditLog(path)
    for i in range(n):
        log.append("auditor@state.gov", "case.view", f"case-{i}", {"i": i})
    return log


def test_chain_verifies(tmp_path):
    path = tmp_path / "audit.jsonl"
    log = AuditLog(path)
    first = log.append("a1", "case.create", "case-1", {"amount": Decimal("12.50")})
    second = log.append("a2", "case.update", "case-1", {"status": "open"})

    assert first["seq"] == 1 and second["seq"] == 2
    assert first["prev_hash"] == GENESIS_HASH == "0" * 64
    assert second["prev_hash"] == first["hash"]
    assert first["detail"] == {"amount": "12.50"}  # non-JSON-native -> str
    assert datetime.fromisoformat(first["ts"]).utcoffset().total_seconds() == 0
    assert set(first) == {"seq", "ts", "actor", "action", "target", "detail", "prev_hash", "hash"}

    body = {k: v for k, v in first.items() if k != "hash"}
    assert first["hash"] == hashlib.sha256(canonical_json(body)).hexdigest()
    assert json.loads(_lines(path)[0]) == first
    assert log.verify() == (True, None)


def test_empty_log_verifies(tmp_path):
    assert AuditLog(tmp_path / "audit.jsonl").verify() == (True, None)


def _edit_detail(lines):
    rec = json.loads(lines[1])
    rec["detail"]["i"] = 999
    lines[1] = json.dumps(rec)
    return lines, 2


def _delete_line_2(lines):
    del lines[1]
    return lines, 2


def _swap_2_and_3(lines):
    lines[1], lines[2] = lines[2], lines[1]
    return lines, 2


def _forged_insert(lines):
    # Forger recomputes the record's own hash but cannot know the right prev_hash.
    forged = _rehash({**json.loads(lines[1]), "prev_hash": "f" * 64})
    lines[1] = json.dumps(forged)
    return lines, 2


def _garbled_line_3(lines):
    lines[2] = lines[2][: len(lines[2]) // 2]
    return lines, 3


def _seq_gap(lines):
    rec = _rehash({**json.loads(lines[2]), "seq": 7})
    lines[2] = json.dumps(rec)
    return lines, 3


def _truncate_tail(lines):
    # _seed writes 4 records; drop the last one. The same instance knows its head is seq 4.
    return lines[:3], 4


@pytest.mark.parametrize(
    "tamper",
    [
        _edit_detail,
        _delete_line_2,
        _swap_2_and_3,
        _forged_insert,
        _garbled_line_3,
        _seq_gap,
        _truncate_tail,
    ],
    ids=["edit", "delete", "reorder", "forged-insert", "garbled", "seq-gap", "truncate-tail"],
)
def test_verify_detects_edit_delete_reorder(tmp_path, tamper):
    path = tmp_path / "audit.jsonl"
    log = _seed(path)
    assert log.verify() == (True, None)

    lines, expected_bad = tamper(_lines(path))
    _write_lines(path, lines)

    assert log.verify() == (False, expected_bad)


def test_concurrent_appends_keep_chain(tmp_path):
    path = tmp_path / "audit.jsonl"
    log = AuditLog(path)

    def worker(n):
        for i in range(50):
            log.append(f"actor-{n}", "case.view", f"case-{n}-{i}", {"i": i})

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    records = [json.loads(line) for line in _lines(path)]
    assert len(records) == 400
    assert [r["seq"] for r in records] == list(range(1, 401))
    assert log.verify() == (True, None)


def test_restart_resumes_chain(tmp_path):
    path = tmp_path / "audit.jsonl"
    last = _seed(path, n=3).append("a", "case.close", "case-9", {})
    reopened = AuditLog(path)
    nxt = reopened.append("a", "case.view", "case-9", {})
    assert nxt["seq"] == last["seq"] + 1
    assert nxt["prev_hash"] == last["hash"]
    assert reopened.verify() == (True, None)


def test_reopen_tampered_log_does_not_heal(tmp_path):
    path = tmp_path / "audit.jsonl"
    _seed(path)
    lines, bad = _edit_detail(_lines(path))
    _write_lines(path, lines)

    reopened = AuditLog(path)
    reopened.append("a", "case.view", "case-1", {})
    assert reopened.verify() == (False, bad)


def test_head_tracks_last_record(tmp_path):
    log = AuditLog(tmp_path / "audit.jsonl")
    assert log.head() == (0, GENESIS_HASH)
    rec = log.append("a", "case.view", "case-1", {})
    assert log.head() == (1, rec["hash"])
    assert AuditLog(tmp_path / "audit.jsonl").head() == (1, rec["hash"])
    assert log.verify(expected_head=(1, rec["hash"])) == (True, None)


def test_fresh_instance_truncation_detected_with_expected_head(tmp_path):
    path = tmp_path / "audit.jsonl"
    log = _seed(path, n=5)
    anchor = log.head()  # published to WORM storage in production
    assert anchor[0] == 5
    _write_lines(path, _lines(path)[:3])

    fresh = AuditLog(path)
    assert fresh.verify(expected_head=anchor) == (False, 5)

    # After a restart and new appends, the shortened chain must not become canonical.
    fresh.append("a", "case.view", "case-x", {})
    fresh.append("a", "case.view", "case-y", {})
    assert fresh.verify(expected_head=anchor) == (False, 5)


def test_fresh_instance_without_anchor_cannot_detect_truncation(tmp_path):
    # Documents the limit: tail truncation before this instance existed is only
    # detectable against an external anchor.
    path = tmp_path / "audit.jsonl"
    _seed(path, n=5)
    _write_lines(path, _lines(path)[:3])
    assert AuditLog(path).verify() == (True, None)


def test_partial_last_line_does_not_swallow_next_record(tmp_path):
    path = tmp_path / "audit.jsonl"
    _seed(path, n=3)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write('{"seq":4,"ts":"2026-')  # crash mid-write: no trailing newline

    reopened = AuditLog(path)
    rec = reopened.append("a", "case.view", "case-1", {"after": "crash"})

    lines = _lines(path)
    assert len(lines) == 5
    assert lines[3] == '{"seq":4,"ts":"2026-'
    stored = json.loads(lines[4])
    assert stored == rec
    body = {k: v for k, v in stored.items() if k != "hash"}
    assert stored["hash"] == hashlib.sha256(canonical_json(body)).hexdigest()
    assert reopened.verify() == (False, 4)


def test_unicode_line_separator_in_detail_verifies(tmp_path):
    log = AuditLog(tmp_path / "audit.jsonl")
    log.append("a", "case.note", "case-1", {"note": "line\u2028sep\u2029para é"})
    log.append("a", "case.note", "case-1", {"note": "ok"})
    assert log.verify() == (True, None)


@pytest.mark.parametrize("key", ["token", "Authorization", "PASSWORD", "Secret"])
def test_append_rejects_secret_detail_keys(tmp_path, key):
    path = tmp_path / "audit.jsonl"
    log = AuditLog(path)
    with pytest.raises(ValueError):
        log.append("a", "auth.login", "user-1", {key: "x"})
    assert not path.exists() or path.read_text() == ""


def test_read_newest_first_with_before_and_limit(tmp_path):
    log = AuditLog(tmp_path / "a.jsonl")
    for i in range(5):
        log.append("u", "act", f"t{i}", {})
    assert [r["seq"] for r in log.read()] == [5, 4, 3, 2, 1]
    assert [r["seq"] for r in log.read(limit=2)] == [5, 4]
    assert [r["seq"] for r in log.read(limit=2, before=4)] == [3, 2]
    assert log.read(before=1) == []


def test_read_limit_bounds(tmp_path):
    log = AuditLog(tmp_path / "a.jsonl")
    with pytest.raises(ValueError):
        log.read(limit=0)
    with pytest.raises(ValueError):
        log.read(limit=201)
