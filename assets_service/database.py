from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS assets (
    id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    title TEXT NOT NULL,
    category TEXT NOT NULL,
    tags TEXT NOT NULL,
    mime TEXT NOT NULL,
    size INTEGER NOT NULL,
    uploaded_by TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_assets_created ON assets(created_at DESC);
CREATE TABLE IF NOT EXISTS assets_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at REAL NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    asset_id TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_assets_audit_at ON assets_audit(at DESC, id DESC);
"""


class AssetsDatabase:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.conn: sqlite3.Connection | None = None

    def open(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self):
        if self.conn is not None:
            self.conn.close()
            self.conn = None

    def list_assets(self):
        rows = self.conn.execute('SELECT * FROM assets ORDER BY created_at DESC').fetchall()
        return [dict(r) for r in rows]

    def get_asset(self, asset_id: str):
        row = self.conn.execute('SELECT * FROM assets WHERE id=?', (asset_id,)).fetchone()
        return dict(row) if row else None

    def insert_asset(self, row: dict):
        self.conn.execute(
            'INSERT INTO assets(id, filename, title, category, tags, mime, size, uploaded_by, created_at) VALUES (?,?,?,?,?,?,?,?,?)',
            (row['id'], row['filename'], row['title'], row['category'], row['tags'], row['mime'], row['size'], row['uploaded_by'], row['created_at']),
        )
        self.conn.commit()

    def update_asset(self, asset_id: str, title: str, category: str, tags: str):
        self.conn.execute('UPDATE assets SET title=?, category=?, tags=? WHERE id=?', (title, category, tags, asset_id))
        self.conn.commit()

    def delete_asset(self, asset_id: str):
        self.conn.execute('DELETE FROM assets WHERE id=?', (asset_id,))
        self.conn.commit()

    def log_audit(self, at: float, actor: str, action: str, asset_id: str, detail: str):
        self.conn.execute(
            'INSERT INTO assets_audit(at, actor, action, asset_id, detail) VALUES (?,?,?,?,?)',
            (at, actor, action, asset_id, detail),
        )
        self.conn.commit()

    def list_audit(self, limit: int = 100):
        rows = self.conn.execute('SELECT * FROM assets_audit ORDER BY id DESC LIMIT ?', (limit,)).fetchall()
        return [dict(r) for r in rows]
