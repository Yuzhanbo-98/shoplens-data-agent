import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from data.generate import build  # noqa: E402


@pytest.fixture(scope="session")
def db_path(tmp_path_factory):
    p = tmp_path_factory.mktemp("db") / "shop.duckdb"
    build(p)
    return str(p)


@pytest.fixture()
def db(db_path):
    from agent.db import Database
    return Database(db_path)
