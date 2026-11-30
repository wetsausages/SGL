from __future__ import annotations
import hashlib
import secrets
import sqlite3
from pathlib import Path


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()

class SessionStore:
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True,exist_ok=True)
        self.db=sqlite3.connect(path)
        self.db.row_factory=sqlite3.Row
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY,user TEXT NOT NULL,csrf TEXT NOT NULL,expires REAL NOT NULL,touched REAL NOT NULL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS oauth (state TEXT PRIMARY KEY,return_to TEXT NOT NULL,expires REAL NOT NULL)')
        self.db.commit()

    def prune(self, now, idle):
        with self.db:
            self.db.execute('DELETE FROM oauth WHERE expires<=?',(now,))
            self.db.execute('DELETE FROM sessions WHERE expires<=? OR touched<=?',(now,now-idle))

    def begin(self, return_to, now):
        state=secrets.token_urlsafe(32)
        with self.db:
            if self.db.execute('SELECT count(*) FROM oauth').fetchone()[0]>=10000:
                raise RuntimeError('Too many pending login requests')
            self.db.execute('INSERT INTO oauth VALUES (?,?,?)',(digest(state),return_to,now+600))
        return state

    def consume(self, state, now):
        with self.db:
            row=self.db.execute('SELECT * FROM oauth WHERE state=? AND expires>?',(digest(state),now)).fetchone()
            self.db.execute('DELETE FROM oauth WHERE state=?',(digest(state),))
        return row['return_to'] if row else None

    def issue(self, user, now, lifetime, previous=''):
        token,csrf=secrets.token_urlsafe(32),secrets.token_urlsafe(32)
        with self.db:
            self.db.execute('DELETE FROM sessions WHERE token=?',(digest(previous),))
            self.db.execute('INSERT INTO sessions VALUES (?,?,?,?,?)',(digest(token),user,csrf,now+lifetime,now))
        return token

    def get(self, token, now, idle):
        with self.db:
            row=self.db.execute('SELECT * FROM sessions WHERE token=? AND expires>? AND touched>?',(digest(token),now,now-idle)).fetchone()
            if row:
                self.db.execute('UPDATE sessions SET touched=? WHERE token=?',(now,digest(token)))
        return dict(row) if row else None

    def revoke(self, token):
        with self.db:
            self.db.execute('DELETE FROM sessions WHERE token=?',(digest(token),))

    def close(self):
        self.db.close()
