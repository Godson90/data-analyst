"""Start-up self-check: a service refuses to run under a database role that is too powerful
(or the wrong group), e.g. a mis-mapped Entra identity with superuser or owner rights."""

from __future__ import annotations

GROUPS = ("app_runtime", "mcp_reader")


def assert_runtime_role(pool, group: str) -> None:
    """Raise ``RuntimeError`` unless ``current_user`` is an ordinary member of ``group``."""
    if group not in GROUPS:
        raise ValueError(f"group must be one of {GROUPS}")
    with pool.connection() as conn:
        me = conn.execute(
            "SELECT current_user AS name, rolsuper, rolcreaterole, rolcreatedb,"
            " pg_has_role(current_user, %s, 'MEMBER') AS member"
            " FROM pg_roles WHERE rolname = current_user",
            (group,),
        ).fetchone()
        owned = [
            r["tablename"]
            for r in conn.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
                " AND tableowner = current_user ORDER BY tablename"
            )
        ]
        # The login's own role setting (set by provisioning), not the session value: the
        # service's DSN also forces the session value, which would make a session check vacuous.
        read_only = conn.execute(
            "SELECT coalesce(rolconfig @> ARRAY['default_transaction_read_only=on'], false) AS v"
            " FROM pg_roles WHERE rolname = current_user").fetchone()["v"]
        conn.rollback()
    name = me["name"]
    problems: list[str] = []
    if me["rolsuper"]:
        problems.append("is a superuser")
    if me["rolcreaterole"]:
        problems.append("can create roles")
    if me["rolcreatedb"]:
        problems.append("can create databases")
    if owned:
        problems.append(f"owns tables in schema public ({', '.join(owned[:3])})")
    if not me["member"]:
        problems.append(f"is not a member of {group}")
    if group == "mcp_reader" and not read_only:
        problems.append("is not configured to default to read only transactions")
    if problems:
        raise RuntimeError(f"database role {name!r} is not fit to run this service: "
                           + "; ".join(problems))
