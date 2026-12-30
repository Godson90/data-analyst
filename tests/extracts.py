"""Test helper: record a data extract so cases can be seeded (every case needs one)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

from psycopg.types.json import Jsonb


def attested_dataset(data, out, *, seed: int | None = 7) -> None:
    """Write ``data`` to ``out`` with its generator manifest and a passing attestation, as
    ``python -m scripts.synth`` does; loaders refuse inputs without one."""
    from scripts.synth import attest_outputs, write_dataset

    write_dataset(data, out, seed=seed)
    attest_outputs(out)


def make_extract(pool, attestation_sha256: str | None = None) -> uuid.UUID:
    """Record a bare test extract; pass ``attestation_sha256`` to mark it as attested."""
    extract_id = uuid.uuid4()
    with pool.connection() as conn:
        conn.execute(
            "INSERT INTO data_extracts (extract_id, source, as_of, row_counts, control_totals,"
            " input_sha256, tie_out, loaded_by, loaded_at, attestation_sha256)"
            " VALUES (%s,'test',%s,%s,%s,%s,%s,'system:test',%s,%s)",
            (extract_id, date(2026, 1, 1), Jsonb({}), Jsonb({}), Jsonb({}), Jsonb({}),
             datetime.now(UTC), attestation_sha256))
    return extract_id
