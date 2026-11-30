from __future__ import annotations

import json
from events_service.models import Conflict


class EventRepository:
    def __init__(self, database):
        self.db = database

    async def migrate(self):
        async with self.db.transaction() as db:
            for sql in (
                'CREATE TABLE IF NOT EXISTS events_schema (version INTEGER PRIMARY KEY)',
                'CREATE TABLE IF NOT EXISTS events_records (id TEXT PRIMARY KEY, revision INTEGER NOT NULL, data TEXT NOT NULL)',
                'CREATE TABLE IF NOT EXISTS events_audit (id INTEGER PRIMARY KEY, event_id TEXT, at REAL NOT NULL, actor TEXT NOT NULL, source TEXT NOT NULL, action TEXT NOT NULL, snapshot TEXT NOT NULL)',
                'CREATE TABLE IF NOT EXISTS events_requests (key TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, result TEXT NOT NULL)',
                "CREATE TABLE IF NOT EXISTS events_work (key TEXT PRIMARY KEY, event_id TEXT NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0, due REAL NOT NULL, error TEXT)",
                'CREATE TABLE IF NOT EXISTS events_resources (key TEXT PRIMARY KEY, remote_id TEXT NOT NULL, data TEXT NOT NULL)',
                'CREATE TABLE IF NOT EXISTS events_templates (id TEXT PRIMARY KEY, revision INTEGER NOT NULL, data TEXT NOT NULL)',
                'CREATE TABLE IF NOT EXISTS events_sessions (token TEXT PRIMARY KEY, user_id TEXT NOT NULL, csrf TEXT NOT NULL, expires REAL NOT NULL)',
                'CREATE TABLE IF NOT EXISTS events_oauth (state TEXT PRIMARY KEY, expires REAL NOT NULL)',
                'CREATE INDEX IF NOT EXISTS events_work_due ON events_work(status,due)',
                'CREATE INDEX IF NOT EXISTS events_audit_event ON events_audit(event_id,id)',
            ):
                db.execute(sql)
            db.execute('INSERT OR IGNORE INTO events_schema VALUES (1)')
            columns = {row[1] for row in db.execute('PRAGMA table_info(events_work)')}
            for column, kind in (('lease', 'TEXT'), ('lease_until', 'REAL')):
                if column not in columns:
                    db.execute(f'ALTER TABLE events_work ADD COLUMN {column} {kind}')
            db.execute("UPDATE events_work SET status='uncertain',error='Legacy interrupted operation' WHERE status='sending' AND lease IS NULL")
            db.execute('INSERT OR IGNORE INTO events_schema VALUES (2)')

    async def get(self, event_id):
        row = await self.db.fetch_one('SELECT data FROM events_records WHERE id=?', (event_id,))
        if row is None:
            raise Conflict('Event no longer exists')
        return json.loads(row['data'])

    async def all(self):
        return [json.loads(r['data']) for r in await self.db.fetch_all('SELECT data FROM events_records')]

    @staticmethod
    def save(db, event, actor, action, now):
        event['revision'] += 1
        data = json.dumps(event)
        db.execute('INSERT INTO events_records VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,data=excluded.data', (event['id'], event['revision'], data))
        db.execute('INSERT INTO events_audit(event_id,at,actor,source,action,snapshot) VALUES (?,?,?,?,?,?)', (event['id'], now, str(actor.user), actor.surface, action, data))

    @staticmethod
    def enqueue(db, event, kind, now, *, unique=None, payload=None):
        key = unique or f"{event['current']['id']}:{kind}:{event['revision']}"
        db.execute('INSERT OR IGNORE INTO events_work(key,event_id,kind,payload,due) VALUES (?,?,?,?,?)',
                   (key, event['id'], kind, json.dumps(payload or {'occurrence': event['current'], 'queued_at': now}), now))

    async def resource(self, key):
        row = await self.db.fetch_one('SELECT * FROM events_resources WHERE key=?', (key,))
        return dict(row) if row else None

    async def remember(self, key, remote, data):
        await self.db.execute('INSERT INTO events_resources VALUES (?,?,?) ON CONFLICT(key) DO UPDATE SET remote_id=excluded.remote_id,data=excluded.data', (key, str(remote), json.dumps(data)))

    async def native_resource(self, remote):
        row = await self.db.fetch_one("SELECT data FROM events_resources WHERE remote_id=? AND key LIKE '%:native'", (str(remote),))
        return json.loads(row['data']) if row else None

    async def pending_notices(self, event_id, occurrence):
        row = await self.db.fetch_one("SELECT key FROM events_work WHERE event_id=? AND kind IN ('starting','cancelled','reminder','shortage') AND status IN ('pending','sending') AND payload LIKE ? LIMIT 1", (event_id, '%' + occurrence + '%'))
        return bool(row)

    async def explicit_actors(self, event_id, since):
        rows = await self.db.fetch_all("SELECT DISTINCT actor FROM events_audit WHERE event_id=? AND at>=? AND action IN ('join','withdraw','skip')", (event_id, since))
        return [dict(row) for row in rows]

    async def claim_work(self, now):
        import uuid
        async with self.db.transaction() as db:
            # Expired claims are ambiguous, never automatically redeliver them.
            db.execute("UPDATE events_work SET status='uncertain',error='Delivery lease expired; inspect Discord before retry' WHERE status='sending' AND lease_until<?", (now,))
            row = db.execute("SELECT * FROM events_work WHERE status='pending' AND due<=? ORDER BY due,key LIMIT 1", (now,)).fetchone()
            if not row:
                return None
            token = uuid.uuid4().hex
            db.execute("UPDATE events_work SET status='sending',attempts=attempts+1,lease=?,lease_until=? WHERE key=?", (token, now + 300, row['key']))
            return dict(row) | {'lease': token}

    async def renew_work(self, key, lease, now):
        async with self.db.transaction() as db:
            cursor = db.execute("UPDATE events_work SET lease_until=? WHERE key=? AND lease=? AND status='sending' AND lease_until>=?", (now + 300, key, lease, now))
            if cursor.rowcount != 1:
                raise Conflict('Delivery lease expired or was replaced')

    async def finish_work(self, key, lease, status, due, error=None):
        if status not in ('sent', 'pending', 'uncertain', 'failed'):
            raise Conflict('Invalid delivery result')
        async with self.db.transaction() as db:
            cursor = db.execute("UPDATE events_work SET status=?,due=?,error=?,lease=NULL,lease_until=NULL WHERE key=? AND lease=? AND status='sending'", (status, due, error, key, lease))
            if cursor.rowcount != 1:
                raise Conflict('Delivery lease expired or was replaced')
