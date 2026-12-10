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


def get_company(company_id: int | None = None,
                conn: sqlite3.Connection = Depends(get_conn)) -> sqlite3.Row:
    """Resolve the requested company, or the first one when none is given.

    ``company_id`` is an optional query parameter, so every endpoint that
    depends on this automatically supports ``?company_id=``.
    """
    if company_id is not None:
        row = conn.execute("SELECT * FROM companies WHERE id = ?", (company_id,)).fetchone()
    else:
        row = conn.execute("SELECT * FROM companies ORDER BY id LIMIT 1").fetchone()
    if row is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="company not found; add one first")
    return row
