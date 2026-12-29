"""Test helper: record a data extract so cases can be seeded (every case needs one)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

from psycopg.types.json import Jsonb


def make_extract(pool) -> uuid.UUID:
    extract_id = uuid.uuid4()
    with pool.connection() as conn:
        conn.execute(
            "INSERT INTO data_extracts (extract_id, source, as_of, row_counts, control_totals,"
            " input_sha256, tie_out, loaded_by, loaded_at) VALUES (%s,'test',%s,%s,%s,%s,%s,"
            "'system:test',%s)",
            (extract_id, date(2026, 1, 1), Jsonb({}), Jsonb({}), Jsonb({}), Jsonb({}),
             datetime.now(UTC)))
    return extract_id
