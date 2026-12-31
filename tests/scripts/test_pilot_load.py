import json

import pytest

from scripts import pilot_load

USERS = {
    "oid-a": {"display_name": "Auditor A", "roles": ["auditor"]},
    "oid-b": {"display_name": "Auditor B", "roles": ["auditor"]},
    "oid-s": {"display_name": "Supervisor", "roles": ["supervisor"]},
}


def _args(url, tmp_path, *extra):
    return ["--url", url, "--users-json", "PILOT_USERS", "--workdir", str(tmp_path / "w"),
            "--payments", "600", *extra]


@pytest.fixture
def pilot_env(monkeypatch):
    monkeypatch.setenv("APP_ENV", "pilot")
    monkeypatch.setenv("PILOT_USERS", json.dumps(USERS))


def test_pilot_load_seeds_cases_for_directory_auditors(clean_db, database_url, tmp_path,
                                                       pilot_env, capsys):
    pilot_load.main(_args(database_url, tmp_path))
    out = capsys.readouterr().out
    assert "oid-a" not in out and "Auditor A" not in out  # directory never printed
    with clean_db.connection() as conn:
        cases = conn.execute("SELECT count(*) AS n FROM cases").fetchone()["n"]
        assigned = {r["user_id"] for r in conn.execute("SELECT * FROM case_assignees")}
        docs = conn.execute("SELECT count(*) AS n FROM documents").fetchone()["n"]
        unassigned = conn.execute(
            "SELECT count(*) AS n FROM cases c WHERE NOT EXISTS"
            " (SELECT 1 FROM case_assignees a WHERE a.case_id = c.case_id)").fetchone()["n"]
    from db.source import latest_extract_id
    assert cases > 0 and docs > 0 and unassigned == 0
    assert assigned <= {"oid-a", "oid-b"} and assigned
    assert latest_extract_id(clean_db) is not None


def test_pilot_load_refuses_when_data_present(clean_db, database_url, tmp_path, pilot_env):
    pilot_load.main(_args(database_url, tmp_path))
    with pytest.raises(SystemExit, match="already loaded"):
        pilot_load.main(_args(database_url, tmp_path / "second"))


def test_pilot_jobs_refuse_dev(monkeypatch, database_url, tmp_path):
    monkeypatch.setenv("PILOT_USERS", json.dumps(USERS))
    for env in ("dev", None, "bogus"):
        if env is None:
            monkeypatch.delenv("APP_ENV", raising=False)
        else:
            monkeypatch.setenv("APP_ENV", env)
        with pytest.raises(SystemExit, match="APP_ENV"):
            pilot_load.main(_args(database_url, tmp_path))


def test_pilot_load_needs_an_auditor(clean_db, database_url, tmp_path, monkeypatch):
    monkeypatch.setenv("APP_ENV", "pilot")
    monkeypatch.setenv("PILOT_USERS", json.dumps({"s": {"display_name": "S", "roles": ["supervisor"]}}))
    with pytest.raises(SystemExit, match="auditor"):
        pilot_load.main(_args(database_url, tmp_path))


def test_replace_refused_when_cases_exist(clean_db, database_url, tmp_path, pilot_env):
    pilot_load.main(_args(database_url, tmp_path))
    with clean_db.connection() as conn:
        before = conn.execute("SELECT extract_id FROM data_extracts").fetchall()
    with pytest.raises(SystemExit, match="cases exist"):
        pilot_load.main(_args(database_url, tmp_path / "again", "--replace"))
    with clean_db.connection() as conn:
        assert conn.execute("SELECT extract_id FROM data_extracts").fetchall() == before


def test_replace_reloads_when_no_cases(clean_db, database_url, tmp_path, pilot_env):
    pilot_load.main(_args(database_url, tmp_path))
    with clean_db.connection() as conn:
        conn.execute("DELETE FROM cases")
    pilot_load.main(_args(database_url, tmp_path / "again", "--replace"))
    with clean_db.connection() as conn:
        assert conn.execute("SELECT count(*) AS n FROM cases").fetchone()["n"] > 0
        assert conn.execute("SELECT count(*) AS n FROM data_extracts").fetchone()["n"] == 2


def test_workdir_contents_survive(clean_db, database_url, tmp_path, pilot_env):
    w = tmp_path / "w"
    w.mkdir()
    (w / "keep.txt").write_text("x")
    pilot_load.main(_args(database_url, tmp_path))
    assert (w / "keep.txt").read_text() == "x"
    assert any(p.name.startswith("pilot-load-") for p in w.iterdir())


def test_refuses_when_migrations_pending(clean_db, database_url, tmp_path, pilot_env):
    with clean_db.connection() as conn:
        row = conn.execute("SELECT version FROM schema_migrations ORDER BY version DESC LIMIT 1"
                           ).fetchone()
        conn.execute("DELETE FROM schema_migrations WHERE version = %s", (row["version"],))
    try:
        with pytest.raises(SystemExit, match="bootstrap"):
            pilot_load.main(_args(database_url, tmp_path))
    finally:
        with clean_db.connection() as conn:
            conn.execute("INSERT INTO schema_migrations (version) VALUES (%s)",
                         (row["version"],))


def test_pilot_load_if_empty_is_a_no_op_when_data_exists(clean_db, database_url, tmp_path,
                                                          pilot_env, capsys):
    pilot_load.main(_args(database_url, tmp_path))
    capsys.readouterr()
    with clean_db.connection() as conn:
        before = conn.execute("SELECT count(*) AS n FROM cases").fetchone()["n"]
    pilot_load.main(_args(database_url, tmp_path / "again", "--if-empty"))  # exits 0
    assert "already loaded" in capsys.readouterr().out
    with clean_db.connection() as conn:
        assert conn.execute("SELECT count(*) AS n FROM cases").fetchone()["n"] == before
    assert not (tmp_path / "again").exists()  # nothing generated


def test_pilot_load_if_empty_loads_when_empty(clean_db, database_url, tmp_path, pilot_env):
    pilot_load.main(_args(database_url, tmp_path, "--if-empty"))
    with clean_db.connection() as conn:
        assert conn.execute("SELECT count(*) AS n FROM cases").fetchone()["n"] > 0


def test_pilot_load_if_empty_and_replace_conflict(clean_db, database_url, tmp_path, pilot_env):
    with pytest.raises(SystemExit):
        pilot_load.main(_args(database_url, tmp_path, "--if-empty", "--replace"))
