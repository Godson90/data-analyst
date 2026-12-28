import pytest

from common.settings import SettingMissing, audit_verify_seconds


@pytest.mark.parametrize("value", [None, "", "0", "-5", "abc"])
def test_audit_verify_seconds_missing(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("AUDIT_FULL_VERIFY_SECONDS", raising=False)
    else:
        monkeypatch.setenv("AUDIT_FULL_VERIFY_SECONDS", value)
    with pytest.raises(SettingMissing):
        audit_verify_seconds()


def test_audit_verify_seconds(monkeypatch):
    monkeypatch.setenv("AUDIT_FULL_VERIFY_SECONDS", "120")
    assert audit_verify_seconds() == 120.0
