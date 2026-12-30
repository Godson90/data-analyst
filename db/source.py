"""Source CSV inputs stored in Postgres as raw strings (``src_*`` tables).

Values are stored exactly as the CSV reader produced them (text, NULL for empty cells)
and re-validated with ``validate_frame`` on the way out, so a frame read back hashes to
the same value as one loaded from the files.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
from psycopg import sql
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from api.audit import AuditLog
from api.evidence import InputMismatch, verify_inputs
from common.attestation import verify_attestation
from db.tx import bound
from detection.run import _INPUTS, load_inputs
from detection.schemas import EXCLUSION_COLS, validate_frame

_OPTIONAL = {"exclusions": ("excluded_on",)}
_KEYS = {name: key for name, _, key in _INPUTS}


def _columns(name: str, cols: tuple[str, ...]) -> tuple[str, ...]:
    return cols + _OPTIONAL.get(name, ())


def _expected_totals(input_dir: Path) -> dict:
    path = input_dir / "control_totals.json"
    if not path.is_file():
        raise InputMismatch("control totals do not tie out: control_totals.json is missing")
    return json.loads(path.read_text())


def _loaded_totals(conn) -> dict:
    out: dict[str, dict] = {}
    for name, _, _ in _INPUTS:
        table = sql.Identifier(f"src_{name}")
        n = conn.execute(sql.SQL("SELECT count(*) AS n FROM {}").format(table)).fetchone()["n"]
        total = None
        if name == "payments":
            s = conn.execute("SELECT sum(amount::numeric) AS s FROM src_payments").fetchone()["s"]
            total = f"{Decimal(s or 0):.2f}"
        out[name] = {"rows": int(n), "amount_total": total}
    return out


def _tie_out(expected: dict, loaded: dict) -> dict:
    """Per table comparison; raises ``InputMismatch`` listing every difference."""
    result: dict[str, dict] = {}
    bad: list[str] = []
    for name, got in loaded.items():
        want = expected.get(name)
        ok = want is not None and want.get("rows") == got["rows"] \
            and want.get("amount_total") == got["amount_total"]
        result[name] = {"expected": want, "loaded": got, "ok": ok}
        if not ok:
            bad.append(f"{name} (expected {want}, loaded {got})")
    if bad:
        raise InputMismatch("control totals do not tie out: " + "; ".join(bad))
    return result


def load_inputs_to_db(pool: ConnectionPool, input_dir: Path, manifest: dict, *,
                      source: str, as_of: date, loaded_by: str) -> uuid.UUID:
    """Verify the CSVs against the manifest, replace all ``src_*`` rows atomically, tie the
    loaded rows and sums out to ``control_totals.json``, record the extract and audit it.

    Raises ``InputMismatch`` (and changes nothing) when the hashes or control totals differ, and
    ``AttestationError`` unless a passing synthetic-data ``attestation.json`` sits beside the
    inputs and matches them. Its SHA-256 is stored on the extract. The pilot load path for real
    data belongs to Plan C and is deliberately not offered here.
    """
    input_dir = Path(input_dir)
    verify_inputs(load_inputs(input_dir), manifest)  # raises InputMismatch
    expected = _expected_totals(input_dir)
    extract_id = uuid.uuid4()
    with pool.connection() as conn, bound(conn):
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
        loaded = _loaded_totals(conn)
        tie = _tie_out(expected, loaded)  # raises; the transaction rolls back
        attestation_sha = verify_attestation(input_dir)  # raises AttestationError; same
        hashes = dict(manifest.get("input_sha256", {}))
        row_counts = {k: v["rows"] for k, v in loaded.items()}
        conn.execute(
            "INSERT INTO data_extracts (extract_id, source, as_of, row_counts, control_totals,"
            " input_sha256, tie_out, loaded_by, loaded_at, attestation_sha256)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (extract_id, source, as_of, Jsonb(row_counts), Jsonb(loaded), Jsonb(hashes),
             Jsonb(tie), loaded_by, datetime.now(UTC), attestation_sha),
        )
        AuditLog(pool).append(
            loaded_by, "data_extract_loaded", f"extract:{extract_id}",
            {"outcome": 200, "extract_id": str(extract_id), "source": source,
             "as_of": as_of.isoformat(), "row_counts": row_counts, "input_sha256": hashes,
             "attestation_sha256": attestation_sha})
    return extract_id


def read_extract(pool: ConnectionPool, extract_id) -> dict | None:
    with pool.connection() as conn:
        r = conn.execute(
            "SELECT extract_id, source, as_of, input_sha256, row_counts, control_totals, tie_out,"
            " attestation_sha256, loaded_by, loaded_at FROM data_extracts WHERE extract_id = %s", (extract_id,)).fetchone()
    if r is None:
        return None
    return {"id": str(r["extract_id"]), "source": r["source"], "as_of": r["as_of"].isoformat(),
            "input_sha256": r["input_sha256"], "row_counts": r["row_counts"],
            "control_totals": r["control_totals"], "tie_out": r["tie_out"],
            "attestation_sha256": r["attestation_sha256"], "loaded_by": r["loaded_by"], "loaded_at": r["loaded_at"].isoformat()}


def latest_extract_id(pool: ConnectionPool) -> uuid.UUID | None:
    with pool.connection() as conn:
        row = conn.execute(
            "SELECT extract_id FROM data_extracts ORDER BY loaded_at DESC LIMIT 1").fetchone()
    return None if row is None else row["extract_id"]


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
