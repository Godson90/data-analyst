import hashlib
import json

import pytest

from api.cases import CaseState
from api.text import validate_reason

pytestmark = pytest.mark.usefixtures("independent")  # see conftest

BAD = [
    "", "   ", "\u200b\u200b", "\u202eabc", "\u202e", "a\x00b", "a\x07b", "\x85",
    "a\u2066b", "a\u2060b", "a\ufeffb", "a\x7fb", "x" * 2001,
    "\ud800", "a\udfffb",
    "\u200e", "\u200f", "\u061c", "\u00ad", "\u3164", "\u2800", "\u2061", "\u180e",
    "\u115f", "\u1160", "\uffa0", "\u200e \u2800",
]
GOOD = ["line1\nline2\tx", "x" * 2000, "naïve café", "مرحبا بالعالم", "你好，世界", "  padded  ",
        "\u200fمرحبا", "שלום\u200e"]


@pytest.mark.parametrize("value", BAD)
def test_validate_reason_rejects(value):
    with pytest.raises(ValueError) as e:
        validate_reason(value)
    assert value.strip() == "" or value not in str(e.value)


@pytest.mark.parametrize("value", GOOD)
def test_validate_reason_accepts_unchanged(value):
    assert validate_reason(value) == value


def test_max_len_is_configurable():
    assert validate_reason("abc", max_len=3) == "abc"
    with pytest.raises(ValueError):
        validate_reason("abcd", max_len=3)


@pytest.mark.parametrize("value", BAD)
def test_disposition_rejects_bad_reason_422(client, auth, case_ids, store, value):
    r = _post(client, f"/cases/{case_ids['a1']}/disposition", auth("auditor-1", "auditor"),
              {"state": "confirmed", "reason": value})
    assert r.status_code == 422
    assert store.get(case_ids["a1"]).state is CaseState.open


@pytest.mark.parametrize("value", BAD)
def test_note_rejects_bad_text_422(client, auth, case_ids, store, audit, value):
    r = _post(client, f"/cases/{case_ids['a1']}/notes", auth("auditor-1", "auditor"),
              {"text": value})
    assert r.status_code == 422
    assert store.get(case_ids["a1"]).notes == []
    assert not _ok_records(audit, "add_note")


@pytest.mark.parametrize("value", GOOD)
def test_disposition_stores_reason_byte_for_byte(client, auth, case_ids, store, value):
    r = client.post(f"/cases/{case_ids['a1']}/disposition", headers=auth("auditor-1", "auditor"),
                    json={"state": "confirmed", "reason": value})
    assert r.status_code == 200
    assert store.get(case_ids["a1"]).history[-1]["reason"] == value


@pytest.mark.parametrize("value", GOOD)
def test_note_stored_byte_for_byte(client, auth, case_ids, store, value):
    r = client.post(f"/cases/{case_ids['a1']}/notes", headers=auth("auditor-1", "auditor"),
                    json={"text": value})
    assert r.status_code == 200
    assert store.get(case_ids["a1"]).notes[-1]["text"] == value


def _post(client, url, headers, payload):
    """POST JSON with ASCII escapes so lone surrogates reach the server as \\ud800."""
    return client.post(url, headers={**headers, "Content-Type": "application/json"},
                       content=json.dumps(payload, ensure_ascii=True).encode("ascii"))


def _ok_records(audit, action):
    return [x for x in audit.read(limit=200)
            if x["action"] == action and x["detail"].get("outcome") == 200]


def _confirmed(client, auth, case_ids):
    client.post(f"/cases/{case_ids['a1']}/disposition", headers=auth("auditor-1", "auditor"),
                json={"state": "confirmed", "reason": "ok"})


def test_referral_requires_reason_422(client, auth, case_ids, store, audit):
    _confirmed(client, auth, case_ids)
    h = auth("sup-1", "supervisor")
    before = store.get(case_ids["a1"])
    assert client.post(f"/cases/{case_ids['a1']}/referral", headers=h).status_code == 422
    for bad in BAD:
        r = _post(client, f"/cases/{case_ids['a1']}/referral", h, {"reason": bad})
        assert r.status_code == 422
    after = store.get(case_ids["a1"])
    assert after.state is CaseState.confirmed and after.history == before.history
    assert not _ok_records(audit, "referral")


def test_referral_reason_recorded_with_hash(client, auth, case_ids, store, audit):
    _confirmed(client, auth, case_ids)
    reason = "Approved: naïve café\nline2"
    r = client.post(f"/cases/{case_ids['a1']}/referral", headers=auth("sup-1", "supervisor"),
                    json={"reason": reason})
    assert r.status_code == 200
    assert store.get(case_ids["a1"]).history[-1]["reason"] == reason
    rec = next(x for x in audit.read(limit=200) if x["action"] == "referral")
    assert rec["detail"]["reason_sha256"] == hashlib.sha256(reason.encode()).hexdigest()
