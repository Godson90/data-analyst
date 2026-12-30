"""Load the source CSVs behind a detection run into Postgres.

Usage: ``python -m db.load_inputs --url URL --input DIR --run RUN_DIR``.
"""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

from db.migrate import migrate
from db.pool import make_pool
from db.source import load_inputs_to_db


def main() -> None:
    parser = argparse.ArgumentParser(description="Load detection inputs into Postgres.")
    parser.add_argument("--url", required=True)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--run", required=True, type=Path)
    parser.add_argument("--source", default="synthetic dev")
    parser.add_argument("--as-of", type=date.fromisoformat, default=date.today())
    parser.add_argument("--loaded-by", default="system:dev-loader")
    args = parser.parse_args()
    manifest = json.loads((args.run / "manifest.json").read_text())
    pool = make_pool(args.url, min_size=1, max_size=2)
    try:
        migrate(pool)
        load_inputs_to_db(pool, args.input, manifest, source=args.source,
                          as_of=args.as_of, loaded_by=args.loaded_by)
    finally:
        pool.close()
    print(f"loaded inputs from {args.input} (run {manifest.get('run_id', '?')})")


if __name__ == "__main__":
    main()
