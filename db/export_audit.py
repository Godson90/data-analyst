"""Export the audit chain as JSON Lines (one canonical record per line, ascending seq).

Usage: ``python -m db.export_audit --url URL --out FILE``. The output is what gets
shipped to immutable (WORM) storage; each line re-hashes with ``api.audit``.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from psycopg.rows import dict_row

from api.audit import canonical_json
from db.pool import connect

_COLUMNS = "seq, ts, actor, action, target, detail, prev_hash, hash"


def export_audit(url: str, out: Path) -> int:
    """Write every record to ``out``; return the number of records written."""
    count = 0
    with (
        connect(url, row_factory=dict_row) as conn,
        open(out, "w", encoding="utf-8", newline="") as fh,
        conn.cursor(name="audit_export") as cur,
    ):
        cur.execute(f"SELECT {_COLUMNS} FROM audit_log ORDER BY seq")
        for record in cur:
            fh.write(canonical_json(record).decode("utf-8") + "\n")
            count += 1
    return count


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True, help="Postgres connection URL")
    parser.add_argument("--out", required=True, type=Path, help="output JSON Lines file")
    args = parser.parse_args()
    print(f"exported {export_audit(args.url, args.out)} records to {args.out}")


if __name__ == "__main__":
    main()
