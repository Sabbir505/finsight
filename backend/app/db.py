"""SQLite access layer for FinSight."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from . import config

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def connect(db_path: Path | str | None = None) -> sqlite3.Connection:
    path = Path(db_path) if db_path else config.DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    return conn


@contextmanager
def get_db() -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Path | str | None = None) -> sqlite3.Connection:
    """Create the schema (idempotent) and return a connection."""
    conn = connect(db_path)
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    conn.commit()
    return conn


def row_to_dict(row: sqlite3.Row) -> dict:
    return {key: row[key] for key in row.keys()}


def seed_company(conn: sqlite3.Connection, name: str, ticker: str, cik: str,
                 exchange: str = "NASDAQ", industry: str = "Semiconductors",
                 description: str = "") -> int:
    cur = conn.execute(
        "SELECT id FROM companies WHERE ticker = ?", (ticker,)
    )
    row = cur.fetchone()
    if row:
        conn.execute(
            "UPDATE companies SET name=?, cik=? WHERE id=?", (name, cik, row["id"])
        )
        return int(row["id"])
    cur = conn.execute(
        "INSERT INTO companies(name, ticker, exchange, industry, description, cik) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (name, ticker, exchange, industry, description, cik),
    )
    return int(cur.lastrowid)


def list_companies(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT c.*,
               (SELECT COUNT(*) FROM documents d WHERE d.company_id = c.id) AS document_count,
               (SELECT COUNT(*) FROM financial_metrics m WHERE m.company_id = c.id) AS metric_count,
               (SELECT COUNT(*) FROM financial_events e WHERE e.company_id = c.id) AS event_count,
               (SELECT MIN(fiscal_year) FROM documents d WHERE d.company_id = c.id) AS first_year,
               (SELECT MAX(fiscal_year) FROM documents d WHERE d.company_id = c.id) AS last_year
        FROM companies c ORDER BY c.id
        """
    ).fetchall()
