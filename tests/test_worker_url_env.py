"""The worker image's CMD carries no --url: main() reads DATABASE_URL when it is omitted."""

import pytest

from agents import worker


def _stub_main(monkeypatch, seen):
    monkeypatch.setattr(worker, "check_worker_env", lambda: "dev")

    def fake_pool(url, **kwargs):
        seen.append(url)
        raise RuntimeError("stop after the pool is requested")

    monkeypatch.setattr(worker, "make_pool", fake_pool)
    monkeypatch.setattr(worker, "_configure_verify_event_log", lambda: None)
    monkeypatch.setenv("AGENT_TOOLS", "inprocess")
    monkeypatch.setenv("APP_ENV", "dev")


def test_worker_reads_database_url_when_url_omitted(monkeypatch):
    seen: list[str] = []
    _stub_main(monkeypatch, seen)
    monkeypatch.setattr("sys.argv", ["worker"])
    monkeypatch.setenv("DATABASE_URL", "postgresql://u@h/db")
    with pytest.raises(RuntimeError, match="stop after"):
        worker.main()
    assert seen == ["postgresql://u@h/db"]


def test_worker_url_flag_wins_over_database_url(monkeypatch):
    seen: list[str] = []
    _stub_main(monkeypatch, seen)
    monkeypatch.setattr("sys.argv", ["worker", "--url", "postgresql://flag@h/db"])
    monkeypatch.setenv("DATABASE_URL", "postgresql://env@h/db")
    with pytest.raises(RuntimeError, match="stop after"):
        worker.main()
    assert seen == ["postgresql://flag@h/db"]


def test_worker_without_url_or_database_url_exits(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr("sys.argv", ["worker"])
    with pytest.raises(SystemExit):
        worker.main()
