"""Shared FastAPI dependencies."""

from __future__ import annotations

import sqlite3

from fastapi import Depends

from .. import db


def get_conn():
    conn = db.connect()
    try:
        yield conn
    finally:
        conn.close()


def get_company(conn: sqlite3.Connection = Depends(get_conn)) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM companies ORDER BY id LIMIT 1").fetchone()
    if row is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="no company configured; run init-db")
    return row
