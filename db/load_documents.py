"""Load invoice documents into Postgres.

Usage: ``python -m db.load_documents --url URL --dir out/docs``.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from db.documents import load_documents
from db.migrate import migrate
from db.pool import make_pool


def main() -> None:
    parser = argparse.ArgumentParser(description="Load invoice documents into Postgres.")
    parser.add_argument("--url", required=True)
    parser.add_argument("--dir", required=True, type=Path)
    args = parser.parse_args()
    pool = make_pool(args.url, min_size=1, max_size=2)
    try:
        migrate(pool)
        n = load_documents(pool, args.dir)
    finally:
        pool.close()
    print(f"loaded {n} documents from {args.dir}")


if __name__ == "__main__":
    main()
