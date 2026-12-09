import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import config, db  # noqa: E402


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    """Fresh SQLite database with the full schema and the NVIDIA company row."""
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    connection = db.init_db()
    db.seed_company(connection, name="NVIDIA Corporation", ticker="NVDA",
                    cik="0001045810", exchange="NASDAQ", industry="Semiconductors")
    connection.commit()
    yield connection
    connection.close()


@pytest.fixture()
def client(conn, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app)
