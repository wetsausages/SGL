from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import time
from pathlib import Path

from aiohttp import web
from events_service.models import EventError, Forbidden, uid
from events_service.service import Actor


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class EventsWeb:
    def __init__(self, service, *, proxy_token=None):
        self.proxy_token = proxy_token if proxy_token is not None else os.environ.get('EVENTS_PROXY_TOKEN', '')
        self.service = service
        self.config = service.config
        self.db = service.repo.db
        self.runner = None
        self.http = None
        self.app = web.Application(middlewares=[self.errors, self.session], client_max_size=9 * 1024 * 1024)
        self.assets = Path(__file__).parent / 'webapp'
        self.uploads = self.db.path.parent / 'uploads'
        self.app.add_routes([
            web.get('/', self.index),
            web.get('/admin/', self.index),
            web.get('/api/session', self.identity),
            web.get('/api/directory/voice-channels', self.voice_channels),
            web.get('/api/directory/text-channels', self.text_channels),
            web.get('/api/directory/emojis', self.emojis),
            web.get('/api/directory/members', self.members),
            web.get('/api/settings', self.settings), web.post('/api/settings', self.settings),
            web.post('/api/uploads', self.upload),
            web.get('/api/events', self.events), web.post('/api/events', self.create),
            web.get('/api/events/{id}', self.event),
            web.post('/api/events/{id}/actions/{action}', self.command),
            web.get('/api/templates', self.templates), web.post('/api/templates', self.templates),
            web.post('/api/templates/{id}/{action}', self.templates),
            web.get('/api/admin/history/{id}', self.history), web.get('/api/admin/delivery', self.delivery), web.post('/api/admin/delivery/retry', self.retry),
            web.get('/api/admin/events', self.admin_events),
            web.get('/api/update-status', self.update_status),
        ])
        self.app.router.add_get('/assets/{filename}', self.asset)
        self.app.router.add_get('/uploads/{filename}', self.uploaded_file)

    async def asset(self, request):
        name = request.match_info['filename']
        if name not in ('app.js', 'admin.js', 'style.css'):
            raise web.HTTPNotFound()
        return web.FileResponse(self.assets / name)

    async def uploaded_file(self, request):
        name = request.match_info['filename']
        if not re.fullmatch(r'[a-zA-Z0-9_-]+\.(png|jpg|webp|gif)', name):
            raise web.HTTPNotFound()
        target = self.uploads / name
        if not target.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(target)

    async def upload(self, request):
        reader = await request.multipart()
        field = await reader.next()
        if field is None or field.name != 'file':
            raise EventError('Select an image file to upload')
        chunks, total = [], 0
        while True:
            chunk = await field.read_chunk(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > 8 * 1024 * 1024:
                raise EventError('Image must be under 8 MB')
            chunks.append(chunk)
        data = b''.join(chunks)
        ext = None
        if data.startswith(b'\x89PNG\r\n\x1a\n'):
            ext = 'png'
        elif data.startswith(b'\xff\xd8\xff'):
            ext = 'jpg'
        elif data[:6] in (b'GIF87a', b'GIF89a'):
            ext = 'gif'
        elif data[:4] == b'RIFF' and data[8:12] == b'WEBP':
            ext = 'webp'
        if not ext:
            raise EventError('Unsupported image format (use PNG, JPG, WebP, or GIF)')
        self.uploads.mkdir(parents=True, exist_ok=True)
        name = f'{uid()}.{ext}'
        (self.uploads / name).write_bytes(data)
        return web.json_response({'url': f'uploads/{name}'})

    async def index(self, request):
        return web.FileResponse(self.assets / ('admin.html' if request.path.startswith('/admin/') else 'index.html'))

    @web.middleware
    async def errors(self, request, handler):
        try:
            result = await handler(request)
            result.headers['Cache-Control'] = 'no-store'
            result.headers['X-Content-Type-Options'] = 'nosniff'
            return result
        except EventError as error:
            return web.json_response({'error': str(error)}, status=error.status)
        except (KeyError, TypeError, ValueError) as error:
            return web.json_response({'error': 'Invalid request fields'}, status=400)

    @web.middleware
    async def session(self, request, handler):
        if len(self.proxy_token) < 32 or not secrets.compare_digest(request.headers.get('X-SGL-Proxy-Token', ''), self.proxy_token):
            raise web.HTTPUnauthorized(text='Platform authentication required')
        user = request.headers.get('X-SGL-User', '')
        csrf = request.headers.get('X-SGL-CSRF', '')
        if not user or not csrf or request.headers.get('X-SGL-Origin') != self.config.origin:
            raise web.HTTPUnauthorized(text='Incomplete platform identity')
        raw_scopes = request.headers.get('X-SGL-Scopes')
        scopes = frozenset(s.strip() for s in raw_scopes.split(',') if s.strip()) if raw_scopes is not None else None
        actor = Actor(user, 'web', scopes=scopes)
        if not request.path.startswith(('/assets/', '/uploads/')):
            await self.authorize_path(actor, request.path)
        if request.method not in ('GET', 'HEAD', 'OPTIONS'):
            if request.headers.get('Origin') != self.config.origin or not secrets.compare_digest(request.headers.get('X-CSRF-Token', ''), csrf):
                raise Forbidden('Invalid CSRF token or origin')
        request['actor'], request['session'] = actor, {'csrf': csrf}
        return await handler(request)

    async def authorize_path(self, actor, path):
        level = 'admin' if path.startswith(('/admin/', '/api/admin/')) else 'access' if path in ('/', '/api/session') else 'event_staff'
        await self.service.authorize(actor, level)

    @staticmethod
    def team_event(event):
        # Explicit DTO: omit native reconciliation and other operational internals.
        return {key: event[key] for key in ('id', 'revision', 'config', 'current', 'members', 'skips', 'history', 'published', 'series_active')}

    async def admin_events(self, request):
        return web.json_response([{'id': e['id'], 'name': e['current']['config']['name']} for e in await self.service.repo.all()])

    async def update_status(self, request):
        rows = await self.db.fetch_all("SELECT event_id, MAX(CASE WHEN status IN ('failed','uncertain') THEN 2 WHEN status IN ('pending','sending') THEN 1 ELSE 0 END) AS severity FROM events_work GROUP BY event_id")
        return web.json_response({r['event_id']: ('up_to_date', 'pending', 'attention')[r['severity']] for r in rows})

    async def identity(self, request):
        actor = request['actor']
        roles = actor.scopes if actor.scopes is not None else await self.service.authority(actor.user, 'web')
        return web.json_response({'user': actor.user, 'csrf': request['session']['csrf'], 'roles': sorted(roles)})

    async def voice_channels(self, request):
        directory = getattr(self.service, 'directory', None)
        if directory is None:
            raise web.HTTPServiceUnavailable(text='Discord directory is not connected')
        return web.json_response(await directory.voice_channels())

    async def text_channels(self, request):
        directory = getattr(self.service, 'directory', None)
        if directory is None:
            return web.json_response({'main': [], 'staff': []})
        return web.json_response(await directory.text_channels())

    async def settings(self, request):
        if request.method == 'GET':
            return web.json_response(await self.service.get_settings(request['actor']))
        return web.json_response(await self.service.update_settings(request['actor'], await request.json()))

    async def emojis(self, request):
        directory = getattr(self.service, 'directory', None)
        if directory is None:
            return web.json_response([])
        return web.json_response(await directory.emojis())

    async def members(self, request):
        directory = getattr(self.service, 'directory', None)
        if directory is None:
            return web.json_response({})
        ids = [x.strip() for x in request.query.get('ids', '').split(',') if x.strip()]
        if not ids:
            return web.json_response({})
        return web.json_response(await directory.members(ids))

    async def events(self, request):
        return web.json_response([self.team_event(e) for e in await self.service.repo.all()])

    async def event(self, request):
        return web.json_response(self.team_event(await self.service.repo.get(request.match_info['id'])))

    async def create(self, request):
        result = await self.service.create(request['actor'], await request.json(), request.headers.get('Idempotency-Key'))
        return web.json_response(self.team_event(result), status=201)

    async def command(self, request):
        body = await request.json()
        return web.json_response(self.team_event(await self.service.command(request['actor'], request.match_info['id'], request.match_info['action'], body.get('payload', {}), body['revision'], request.headers.get('Idempotency-Key'))))

    async def templates(self, request):
        body = await request.json() if request.method == 'POST' else {}
        return web.json_response(await self.service.templates(request['actor'], request.match_info.get('action', 'create' if request.method == 'POST' else 'list'), body.get('data'), request.match_info.get('id'), body.get('revision')))

    async def history(self, request):
        rows = await self.db.fetch_all('SELECT id,at,actor,source,action,snapshot FROM events_audit WHERE event_id=? ORDER BY id', (request.match_info['id'],))
        return web.json_response([dict(r) | {'snapshot': json.loads(r['snapshot'])} for r in rows])

    async def delivery(self, request):
        rows = await self.db.fetch_all('SELECT key,event_id,kind,status,attempts,due,error FROM events_work ORDER BY due DESC LIMIT 200')
        return web.json_response([dict(r) for r in rows])

    async def retry(self, request):
        await self.service.authorize(request['actor'], 'admin')
        body = await request.json()
        async with self.db.transaction() as db:
            row = db.execute('SELECT * FROM events_work WHERE key=?', (body['key'],)).fetchone()
            if not row or row['status'] not in ('failed', 'uncertain'):
                raise EventError('Only failed or uncertain delivery can be retried')
            if row['status'] == 'uncertain' and body.get('confirmed_remote_review') is not True:
                raise EventError('Review remote resources for a successful send before retrying')
            db.execute("UPDATE events_work SET status='pending',attempts=0,due=?,error=NULL WHERE key=?", (time.time(), body['key']))
            db.execute('INSERT INTO events_audit(event_id,at,actor,source,action,snapshot) VALUES (?,?,?,?,?,?)', (row['event_id'], time.time(), request['actor'].user, 'web', 'delivery_retry', json.dumps({'key': body['key']})))
        return web.json_response({'queued': True})

    async def start(self):
        if self.runner:
            return
        if len(self.proxy_token) < 32:
            raise RuntimeError('EVENTS_PROXY_TOKEN is required; direct Events login is no longer supported')
        self.runner = web.AppRunner(self.app)
        try:
            await self.runner.setup()
            await web.TCPSite(self.runner, self.config.http_host, self.config.http_port).start()
        except BaseException:
            await self.close()
            raise

    async def close(self):
        if self.runner:
            await self.runner.cleanup()
            self.runner = None
        if self.http:
            await self.http.close()
            self.http = None
