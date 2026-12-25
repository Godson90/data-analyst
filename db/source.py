"""Source CSV inputs stored in Postgres as raw strings (``src_*`` tables).

Values are stored exactly as the CSV reader produced them (text, NULL for empty cells)
and re-validated with ``validate_frame`` on the way out, so a frame read back hashes to
the same value as one loaded from the files.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from psycopg import sql
from psycopg_pool import ConnectionPool

from api.evidence import verify_inputs
from detection.run import _INPUTS, load_inputs
from detection.schemas import EXCLUSION_COLS, validate_frame

_OPTIONAL = {"exclusions": ("excluded_on",)}
_KEYS = {name: key for name, _, key in _INPUTS}


def _columns(name: str, cols: tuple[str, ...]) -> tuple[str, ...]:
    return cols + _OPTIONAL.get(name, ())


def load_inputs_to_db(pool: ConnectionPool, input_dir: Path, manifest: dict) -> None:
    """Verify the CSVs against the manifest, then replace all ``src_*`` rows atomically."""
    input_dir = Path(input_dir)
    verify_inputs(load_inputs(input_dir), manifest)  # raises InputMismatch
    with pool.connection() as conn:
        for name, cols, _ in _INPUTS:
            raw = pd.read_csv(input_dir / f"{name}.csv", dtype=str, keep_default_na=True)
            use = [c for c in _columns(name, cols) if c in raw.columns]
            table = sql.Identifier(f"src_{name}")
            conn.execute(sql.SQL("DELETE FROM {}").format(table))
            query = sql.SQL("INSERT INTO {} (row_no, {}) VALUES ({})").format(
                table,
                sql.SQL(", ").join(sql.Identifier(c) for c in use),
                sql.SQL(", ").join(sql.Placeholder() for _ in range(len(use) + 1)),
            )
            rows = [
                (i, *[None if pd.isna(v) else v for v in rec])
                for i, rec in enumerate(raw[use].itertuples(index=False, name=None))
            ]
            with conn.cursor() as cur:
                cur.executemany(query, rows)
        conn.execute("DELETE FROM src_manifest")
        conn.execute(
            "INSERT INTO src_manifest (id, manifest) VALUES (1, %s::jsonb)",
            (json.dumps(manifest),),
        )


def read_manifest(pool: ConnectionPool) -> dict | None:
    with pool.connection() as conn:
        row = conn.execute("SELECT manifest FROM src_manifest WHERE id = 1").fetchone()
    return None if row is None else row["manifest"]


def read_inputs(pool: ConnectionPool) -> dict[str, pd.DataFrame]:
    """The four input frames, in row order, validated exactly as ``load_inputs`` does."""
    out: dict[str, pd.DataFrame] = {}
    with pool.connection() as conn:
        for name, cols, key in _INPUTS:
            table = sql.Identifier(f"src_{name}")
            use = list(cols)
            if name == "exclusions":
                has = conn.execute(
                    "SELECT count(*) AS n FROM src_exclusions WHERE excluded_on IS NOT NULL"
                ).fetchone()["n"]
                if has:
                    use.append("excluded_on")
            query = sql.SQL("SELECT {} FROM {} ORDER BY row_no").format(
                sql.SQL(", ").join(sql.Identifier(c) for c in use), table
            )
            rows = conn.execute(query).fetchall()
            df = pd.DataFrame(rows, columns=use, dtype=object)
            df = df.where(df.notna(), np.nan)  # NULL -> NaN, as the CSV reader gives
            out[name] = validate_frame(df, EXCLUSION_COLS if name == "exclusions" else cols,
                                       _KEYS[name])
    return out
