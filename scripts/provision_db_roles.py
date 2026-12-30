"""Create or update a LOGIN role and make it a member of a least-privilege group role.

    python -m scripts.provision_db_roles --url URL --login NAME --member-of mcp_reader \
        [--password-env VAR | --entra-principal OBJECT_ID]

The password is read from an environment variable and never printed.
"""

from __future__ import annotations

import argparse
import os

from psycopg import sql

from db.pool import connect

GROUPS = ("mcp_reader", "app_runtime")


def provision(
    url: str,
    *,
    login: str,
    member_of: str,
    password: str | None = None,
    entra_principal: str | None = None,
) -> None:
    if member_of not in GROUPS:
        raise ValueError(f"group must be one of {GROUPS}")
    if (password is None) == (entra_principal is None):
        raise ValueError("give exactly one of password or entra_principal")
    ident, group = sql.Identifier(login), sql.Identifier(member_of)
    with connect(url, autocommit=True) as conn:
        exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (login,)).fetchone()
        if entra_principal is not None:
            # Entra-managed principals are created by the Azure AD extension, not here.
            if not exists:
                conn.execute(
                    "SELECT * FROM pgaadauth_create_principal_with_oid(%s, %s, 'service', false, false)",
                    (login, entra_principal),
                )
        else:
            verb = "ALTER" if exists else "CREATE"
            conn.execute(
                sql.SQL(verb + " ROLE {} LOGIN PASSWORD {}").format(ident, sql.Literal(password))
            )
        conn.execute(sql.SQL("GRANT {} TO {}").format(group, ident))
        if member_of == "mcp_reader":
            # Role settings do not inherit from group roles.
            conn.execute(
                sql.SQL("ALTER ROLE {} SET default_transaction_read_only = on").format(ident)
            )


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--url", default=os.environ.get("DATABASE_URL"))
    p.add_argument("--login", required=True)
    p.add_argument("--member-of", required=True, choices=GROUPS)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--password-env")
    g.add_argument("--entra-principal")
    a = p.parse_args()
    if not a.url:
        raise SystemExit("--url or DATABASE_URL is required")
    password = None
    if a.password_env:
        password = os.environ.get(a.password_env)
        if not password:
            raise SystemExit(f"{a.password_env} is not set")
    provision(
        a.url,
        login=a.login,
        member_of=a.member_of,
        password=password,
        entra_principal=a.entra_principal,
    )
    print(f"provisioned {a.login} in {a.member_of}")


if __name__ == "__main__":
    main()
