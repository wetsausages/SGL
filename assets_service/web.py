from __future__ import annotations

import json
import os
import re
import secrets
import time
import uuid
from pathlib import Path
from aiohttp import web

WEBAPP = Path(__file__).resolve().parent / 'webapp'
CATEGORIES = ('banner', 'logo', 'game_art', 'other')
MIME_BY_EXT = {
    'png': 'image/png',
    'jpg': 'image/jpeg',
    'webp': 'image/webp',
    'gif': 'image/gif',
}


def detect_image_ext(data: bytes) -> str | None:
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'png'
    if data.startswith(b'\xff\xd8\xff'):
        return 'jpg'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'webp'
    if data[:6] in (b'GIF87a', b'GIF89a'):
        return 'gif'
    return None


def clean_tags(raw: str) -> list[str]:
    seen = []
    for part in str(raw or '').split(','):
        tag = re.sub(r'\s+', ' ', part).strip().lower()[:32]
        if tag and tag not in seen:
            seen.append(tag)
        if len(seen) >= 12:
            break
    return seen


def safe_download_name(title: str, ext: str) -> str:
    slug = re.sub(r'[^A-Za-z0-9._-]+', '-', title.strip()).strip('-.')[:60] or 'asset'
    return f'{slug}.{ext}'


class AssetsWeb:
    def __init__(self, db, config, *, proxy_token=None, clock=time.time):
        self.db = db
        self.config = config
        self.clock = clock
        self.proxy_token = proxy_token if proxy_token is not None else os.environ.get('ASSETS_PROXY_TOKEN', '')
        self.storage_dir = Path(config.storage_dir)
        self.app = web.Application(middlewares=[self.errors, self.auth], client_max_size=config.max_bytes + 1024 * 1024)
        self.app.router.add_routes([
            web.get('/', self.index),
            web.get('/dashboard', self.index),
            web.get('/static/{name}', self.static_file),
            web.get('/files/{name}', self.serve_file),
            web.get('/api/session', self.session_info),
            web.get('/api/assets', self.list_assets),
            web.post('/api/assets', self.upload_asset),
            web.post('/api/assets/{id}/update', self.update_asset),
            web.post('/api/assets/{id}/delete', self.delete_asset),
            web.get('/api/admin/health', self.admin_health),
            web.post('/api/admin/cleanup', self.admin_cleanup),
            web.get('/api/admin/audit', self.admin_audit),
        ])

    def _serialize(self, row: dict) -> dict:
        origin = self.config.origin.rstrip('/')
        rel = f"/assets/files/{row['filename']}"
        return {
            'id': row['id'],
            'filename': row['filename'],
            'title': row['title'],
            'category': row['category'],
            'tags': json.loads(row['tags']),
            'mime': row['mime'],
            'size': row['size'],
            'uploaded_by': row['uploaded_by'],
            'created_at': row['created_at'],
            'url': rel,
            'public_url': f'{origin}{rel}' if origin else rel,
        }

    @web.middleware
    async def errors(self, request, handler):
        try:
            return await handler(request)
        except web.HTTPException:
            raise
        except ValueError as err:
            return web.json_response({'error': str(err)}, status=400)

    @web.middleware
    async def auth(self, request, handler):
        if request.path.startswith('/files/') and request.method in ('GET', 'HEAD'):
            return await handler(request)
        if not self.proxy_token or not secrets.compare_digest(request.headers.get('X-SGL-Proxy-Token', ''), self.proxy_token):
            raise web.HTTPUnauthorized(text='Proxy authentication required')
        user = request.headers.get('X-SGL-User', '').strip()
        csrf = request.headers.get('X-SGL-CSRF', '').strip()
        scopes = {s.strip() for s in request.headers.get('X-SGL-Scopes', '').split(',') if s.strip()}
        if not user or not csrf:
            raise web.HTTPUnauthorized(text='Sign in required')
        if not (scopes & {'event_staff', 'event_lead', 'admin'}):
            raise web.HTTPForbidden(text='Staff access required')
        if request.method not in ('GET', 'HEAD', 'OPTIONS'):
            if self.config.origin and request.headers.get('X-SGL-Origin') != self.config.origin:
                raise web.HTTPForbidden(text='Invalid origin')
            if not secrets.compare_digest(request.headers.get('X-CSRF-Token', ''), csrf):
                raise web.HTTPForbidden(text='Invalid CSRF token')
        request['user'] = user
        request['scopes'] = scopes
        return await handler(request)

    async def index(self, request):
        return web.FileResponse(WEBAPP / 'index.html')

    async def static_file(self, request):
        name = request.match_info['name']
        if name not in ('app.js', 'style.css'):
            raise web.HTTPNotFound()
        return web.FileResponse(WEBAPP / name)

    async def serve_file(self, request):
        name = request.match_info['name']
        if not re.fullmatch(r'[0-9a-f]{32}\.(png|jpg|webp|gif)', name):
            raise web.HTTPNotFound()
        path = self.storage_dir / name
        if not path.is_file():
            raise web.HTTPNotFound()
        ext = name.rsplit('.', 1)[1]
        headers = {'Content-Type': MIME_BY_EXT[ext]}
        if request.query.get('download') == '1':
            asset_id = name.rsplit('.', 1)[0]
            row = self.db.get_asset(asset_id)
            dl_name = safe_download_name(row['title'] if row else asset_id, ext)
            headers['Content-Disposition'] = f'attachment; filename="{dl_name}"'
        return web.Response(body=path.read_bytes(), headers=headers)

    async def session_info(self, request):
        return web.json_response({
            'user': request['user'],
            'roles': sorted(request['scopes']),
            'origin': self.config.origin,
        })

    async def list_assets(self, request):
        q = request.query.get('q', '').strip().lower()
        cat = request.query.get('category', '').strip().lower()
        items = [self._serialize(r) for r in self.db.list_assets()]
        if cat and cat != 'all':
            items = [x for x in items if x['category'] == cat]
        if q:
            items = [x for x in items if q in x['title'].lower() or any(q in t for t in x['tags'])]
        return web.json_response(items)

    async def upload_asset(self, request):
        reader = await request.multipart()
        file_bytes = None
        orig_name = ''
        fields = {}
        while (part := await reader.next()) is not None:
            if part.name == 'file':
                orig_name = part.filename or ''
                buf = bytearray()
                while chunk := await part.read_chunk(65536):
                    buf.extend(chunk)
                    if len(buf) > self.config.max_bytes:
                        raise ValueError('Image must be 8 MB or smaller')
                file_bytes = bytes(buf)
            elif part.name in ('title', 'category', 'tags'):
                fields[part.name] = (await part.text()).strip()
        if not file_bytes:
            raise ValueError('Select an image file to upload')
        ext = detect_image_ext(file_bytes)
        if ext is None:
            raise ValueError('Upload must be a PNG, JPG, WebP, or GIF image')
        title = (fields.get('title') or Path(orig_name).stem or 'Untitled asset').strip()[:100]
        if not title:
            title = 'Untitled asset'
        category = fields.get('category', 'banner').lower()
        if category not in CATEGORIES:
            raise ValueError('Unsupported asset category')
        tags = clean_tags(fields.get('tags', ''))
        asset_id = uuid.uuid4().hex
        filename = f'{asset_id}.{ext}'
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        (self.storage_dir / filename).write_bytes(file_bytes)
        row = {
            'id': asset_id,
            'filename': filename,
            'title': title,
            'category': category,
            'tags': json.dumps(tags),
            'mime': MIME_BY_EXT[ext],
            'size': len(file_bytes),
            'uploaded_by': request['user'],
            'created_at': self.clock(),
        }
        self.db.insert_asset(row)
        self.db.log_audit(row['created_at'], request['user'], 'upload', asset_id, json.dumps({'title': title, 'category': category, 'size': len(file_bytes)}))
        return web.json_response(self._serialize(row), status=201)

    def _can_manage(self, request, row: dict) -> bool:
        return bool(request['scopes'] & {'event_lead', 'admin'}) or row['uploaded_by'] == request['user']

    async def update_asset(self, request):
        asset_id = request.match_info['id']
        row = self.db.get_asset(asset_id)
        if not row:
            return web.json_response({'error': 'Asset not found'}, status=404)
        if not self._can_manage(request, row):
            raise web.HTTPForbidden(text='Only Event Leads, Admins, or the uploader can edit this asset')
        body = await request.json()
        title = str(body.get('title', '')).strip()[:100]
        if not title:
            raise ValueError('Title is required')
        category = str(body.get('category', row['category'])).lower()
        if category not in CATEGORIES:
            raise ValueError('Unsupported asset category')
        tags = clean_tags(','.join(body['tags']) if isinstance(body.get('tags'), list) else body.get('tags', ''))
        self.db.update_asset(asset_id, title, category, json.dumps(tags))
        self.db.log_audit(self.clock(), request['user'], 'update', asset_id, json.dumps({'title': title, 'category': category, 'tags': tags}))
        return web.json_response(self._serialize(self.db.get_asset(asset_id)))

    async def delete_asset(self, request):
        asset_id = request.match_info['id']
        row = self.db.get_asset(asset_id)
        if not row:
            return web.json_response({'error': 'Asset not found'}, status=404)
        if not self._can_manage(request, row):
            raise web.HTTPForbidden(text='Only Event Leads, Admins, or the uploader can delete this asset')
        path = self.storage_dir / row['filename']
        if path.is_file():
            path.unlink()
        self.db.delete_asset(asset_id)
        self.db.log_audit(self.clock(), request['user'], 'delete', asset_id, json.dumps({'title': row['title'], 'filename': row['filename']}))
        return web.json_response({'deleted': True, 'id': asset_id})

    @staticmethod
    def _require_admin(request):
        if 'admin' not in request['scopes']:
            raise web.HTTPForbidden(text='Administrator access required')

    def _scan_storage(self):
        rows = self.db.list_assets()
        known_files = {r['filename'] for r in rows}
        disk_files = {}
        if self.storage_dir.is_dir():
            for p in self.storage_dir.iterdir():
                if p.is_file():
                    disk_files[p.name] = p.stat().st_size
        by_category = {c: {'count': 0, 'bytes': 0} for c in CATEGORIES}
        missing = []
        for r in rows:
            cat = by_category.setdefault(r['category'], {'count': 0, 'bytes': 0})
            cat['count'] += 1
            cat['bytes'] += r['size']
            if r['filename'] not in disk_files:
                missing.append({'id': r['id'], 'filename': r['filename'], 'title': r['title']})
        untracked = [{'filename': name, 'size': size} for name, size in sorted(disk_files.items()) if name not in known_files]
        return {
            'total_assets': len(rows),
            'total_bytes': sum(r['size'] for r in rows),
            'disk_bytes': sum(disk_files.values()),
            'max_bytes': self.config.max_bytes,
            'by_category': by_category,
            'missing_files': missing,
            'untracked_files': untracked,
        }

    async def admin_health(self, request):
        self._require_admin(request)
        return web.json_response(self._scan_storage())

    async def admin_cleanup(self, request):
        self._require_admin(request)
        scan = self._scan_storage()
        for item in scan['missing_files']:
            self.db.delete_asset(item['id'])
        for item in scan['untracked_files']:
            p = self.storage_dir / item['filename']
            if p.is_file():
                p.unlink()
        removed_rows = len(scan['missing_files'])
        removed_files = len(scan['untracked_files'])
        if removed_rows or removed_files:
            self.db.log_audit(self.clock(), request['user'], 'cleanup', 'storage', json.dumps({'removed_rows': removed_rows, 'removed_files': removed_files}))
        return web.json_response({'removed_rows': removed_rows, 'removed_files': removed_files, 'health': self._scan_storage()})

    async def admin_audit(self, request):
        self._require_admin(request)
        rows = self.db.list_audit(limit=100)
        for r in rows:
            try:
                r['detail'] = json.loads(r['detail'])
            except Exception:
                pass
        return web.json_response(rows)

    async def start(self):
        if len(self.proxy_token) < 32:
            raise RuntimeError('ASSETS_PROXY_TOKEN is required')
        self.runner = web.AppRunner(self.app, access_log=None)
        await self.runner.setup()
        await web.TCPSite(self.runner, self.config.host, self.config.port).start()

    async def close(self):
        if getattr(self, 'runner', None):
            await self.runner.cleanup()
