from __future__ import annotations

import json

import pytest

from api.users import UserDirectory, UserInfo

RAW = json.dumps({
    "auditor-2": {"display_name": "Eli K.", "roles": ["auditor"]},
    "auditor-1": {"display_name": "Dana R.", "roles": ["auditor", "supervisor"]},
    "sup-1": {"display_name": "Sam S.", "roles": ["supervisor"]},
})


def test_from_json_and_lookup():
    d = UserDirectory.from_json(RAW)
    assert d.display_name("auditor-1") == "Dana R."
    assert [u.user_id for u in d.all()] == ["auditor-1", "auditor-2", "sup-1"]
    assert d.all()[0] == UserInfo("auditor-1", "Dana R.", frozenset({"auditor", "supervisor"}))


def test_display_name_falls_back_to_id():
    assert UserDirectory.from_json(RAW).display_name("ghost") == "ghost"
    assert UserDirectory({}).display_name("ghost") == "ghost"


def test_auditors_sorted_and_filtered():
    assert UserDirectory.from_json(RAW).auditors() == ["auditor-1", "auditor-2"]


@pytest.mark.parametrize("raw", [
    '{"a": {"display_name": "A", "roles": "auditor"}}',
    '{"a": {"roles": ["auditor"]}}',
    '{"a": {"display_name": "A", "roles": [1]}}',
    '{"a": "x"}',
    '[]',
    'not json',
])
def test_from_json_rejects_bad_shape(raw):
    with pytest.raises(ValueError):
        UserDirectory.from_json(raw)
