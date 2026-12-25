"""Drop and recreate the public schema, then migrate. Dev only.

Usage: ``APP_ENV=dev python -m db.reset --url URL``. Creates the database if absent.
"""

from __future__ import annotations

import argparse
import os

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from db.migrate import migrate
from db.pool import make_pool


def _ensure_database(url: str) -> None:
    name = conninfo_to_dict(url).get("dbname")
    with psycopg.connect(make_conninfo(url, dbname="audit"), autocommit=True) as conn:
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))


def reset(url: str) -> list[str]:
    if os.environ.get("APP_ENV") != "dev":
        raise RuntimeError("db.reset runs only with APP_ENV=dev")
    _ensure_database(url)
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
    pool = make_pool(url, min_size=1, max_size=1)
    try:
        return migrate(pool)
    finally:
        pool.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Reset the dev database (APP_ENV=dev only).")
    parser.add_argument("--url", required=True)
    args = parser.parse_args()
    print("applied: " + ", ".join(reset(args.url)))


if __name__ == "__main__":
    main()
