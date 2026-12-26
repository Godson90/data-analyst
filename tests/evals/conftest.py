from __future__ import annotations

import psycopg
import pytest
from psycopg.rows import dict_row

from agents.pipeline import make_checkpointer
from evals.golden import build_golden, seed_world


@pytest.fixture
def truth_dir(clean_db, tmp_path):
    return seed_world(clean_db, tmp_path)


@pytest.fixture
def golden(clean_db, truth_dir):
    return build_golden(clean_db, truth_dir)


@pytest.fixture
def checkpointer(database_url):
    conn = psycopg.connect(
        database_url, autocommit=True, prepare_threshold=0, row_factory=dict_row
    )
    saver = make_checkpointer(conn)
    try:
        yield saver
    finally:
        conn.close()
