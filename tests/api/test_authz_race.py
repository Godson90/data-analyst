"""Authorization is re-checked on the row-locked case, not only on a pre-lock snapshot."""

from __future__ import annotations

import pytest

from api.cases import CaseState, NotPermitted


@pytest.fixture
def stale_get(store, case_ids, monkeypatch):
    """Make the handler's pre-check see the case as it was before a concurrent reassignment.

    Returns a function that takes the snapshot, reassigns the case to auditor-2 in the
    database, and makes ``store.get`` keep returning the snapshot (the race, deterministically).
    """

    def arm(case_id: str) -> None:
        snapshot = store.get(case_id)
        store.reassign(case_id, "auditor-2", "sup-1")  # the DB row moves on
        monkeypatch.setattr(store, "get", lambda _cid: snapshot)

    return arm


def _assert_denied_untouched(store, audit, case_id, action, outcome):
    with store._pool.connection() as conn:  # store.get is patched to a stale snapshot here
        case = store._load(conn, case_id)[0]
    assert case.state is CaseState.open and case.confirmed_by is None
    assert [h.get("event") for h in case.history] == ["assignment"]  # only the reassignment
    assert case.notes == []
    assert audit.read(kind="changes") == []
    denied = [r for r in audit.read(kind="denied") if r["action"] == action]
    assert [r["detail"]["outcome"] for r in denied] == [outcome]
    assert denied[0]["target"] == case_id
    assert audit.verify(force=True) == (True, None)


def test_disposition_after_reassignment_race_is_denied(
    client, auth, store, audit, case_ids, stale_get
):
    stale_get(case_ids["a1"])
    r = client.post(f"/cases/{case_ids['a1']}/disposition", headers=auth("auditor-1", "auditor"),
                    json={"state": "confirmed", "reason": "x"})
    assert r.status_code == 404 and r.json() == {"detail": "Case not found"}
    _assert_denied_untouched(store, audit, case_ids["a1"], "disposition", 404)


def test_disposition_race_can_read_but_not_disposition_is_403(
    client, auth, store, audit, case_ids, stale_get
):
    stale_get(case_ids["a1"])  # auditor-1 keeps read access through oversight
    r = client.post(f"/cases/{case_ids['a1']}/disposition",
                    headers=auth("auditor-1", "auditor", "oversight"),
                    json={"state": "confirmed", "reason": "x"})
    assert r.status_code == 403 and r.json() == {"detail": "Forbidden"}
    _assert_denied_untouched(store, audit, case_ids["a1"], "disposition", 403)


def test_add_note_after_reassignment_race_is_denied(
    client, auth, store, audit, case_ids, stale_get
):
    stale_get(case_ids["a1"])
    r = client.post(f"/cases/{case_ids['a1']}/notes", headers=auth("auditor-1", "auditor"),
                    json={"text": "late note"})
    assert r.status_code == 404 and r.json() == {"detail": "Case not found"}
    _assert_denied_untouched(store, audit, case_ids["a1"], "add_note", 404)


def test_add_note_race_can_read_but_not_disposition_is_403(
    client, auth, store, audit, case_ids, stale_get
):
    stale_get(case_ids["a1"])
    r = client.post(f"/cases/{case_ids['a1']}/notes",
                    headers=auth("auditor-1", "auditor", "oversight"), json={"text": "late"})
    assert r.status_code == 403 and r.json() == {"detail": "Forbidden"}
    _assert_denied_untouched(store, audit, case_ids["a1"], "add_note", 403)


@pytest.mark.parametrize("status", [404, 403])
def test_store_authorize_runs_on_locked_case_before_validate_and_audit(store, case_ids, status):
    seen = []

    def authorize(case):
        seen.append(set(case.assignees))
        raise NotPermitted(status)

    def audit_hook(case):
        raise AssertionError("audit must not run when authorize denies")

    store.reassign(case_ids["a1"], "auditor-2", "sup-1")
    # an invalid transition would raise InvalidTransition if validate ran first
    with pytest.raises(NotPermitted) as exc:
        store.disposition(case_ids["a1"], CaseState.referral_approved, "auditor-1", "x",
                          audit=audit_hook, authorize=authorize)
    assert exc.value.status == status
    assert seen == [{"auditor-2"}]  # saw the locked, current assignees
    with pytest.raises(NotPermitted):
        store.add_note(case_ids["a1"], "auditor-1", "n", audit=audit_hook, authorize=authorize)
    assert store.get(case_ids["a1"]).notes == []
