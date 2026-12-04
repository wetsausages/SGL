import tempfile
import unittest
from pathlib import Path
from aiohttp import FormData
from aiohttp.test_utils import TestClient, TestServer

from assets_service.config import AssetsConfig
from assets_service.database import AssetsDatabase
from assets_service.web import AssetsWeb


class AssetsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.config = AssetsConfig(
            origin='https://staff.sglifers.com',
            database=str(root / 'assets.sqlite3'),
            storage_dir=str(root / 'files'),
            max_bytes=8 * 1024 * 1024,
        )
        self.db = AssetsDatabase(Path(self.config.database))
        self.db.open()
        self.token = 'a' * 32
        self.web = AssetsWeb(self.db, self.config, proxy_token=self.token, clock=lambda: 1000.0)
        self.client = TestClient(TestServer(self.web.app))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        self.db.close()
        self.temp.cleanup()

    def _headers(self, user='staff-1', scopes='event_staff'):
        return {
            'X-SGL-Proxy-Token': self.token,
            'X-SGL-User': user,
            'X-SGL-CSRF': 'csrf-tok',
            'X-SGL-Origin': 'https://staff.sglifers.com',
            'X-CSRF-Token': 'csrf-tok',
            'X-SGL-Scopes': scopes,
        }

    async def test_dashboard_and_auth_enforcement(self):
        self.assertEqual((await self.client.get('/dashboard')).status, 401)
        self.assertEqual((await self.client.get('/dashboard', headers=self._headers(scopes='member'))).status, 403)
        dash = await self.client.get('/dashboard', headers=self._headers())
        self.assertEqual(dash.status, 200)
        self.assertIn('Asset Library', await dash.text())
        self.assertEqual((await self.client.get('/static/app.js', headers=self._headers())).status, 200)
        self.assertEqual((await self.client.get('/static/style.css', headers=self._headers())).status, 200)

    async def test_upload_list_edit_download_and_delete(self):
        bad = FormData()
        bad.add_field('file', b'not-an-image', filename='bad.txt', content_type='text/plain')
        self.assertEqual((await self.client.post('/api/assets', data=bad, headers=self._headers())).status, 400)

        form = FormData()
        form.add_field('file', b'\x89PNG\r\n\x1a\nfake-png', filename='splitgate.png', content_type='image/png')
        form.add_field('title', 'Splitgate Banner')
        form.add_field('category', 'banner')
        form.add_field('tags', 'Splitgate, Promo, promo')
        created = await self.client.post('/api/assets', data=form, headers=self._headers('staff-1', 'event_staff'))
        self.assertEqual(created.status, 201)
        asset = await created.json()
        self.assertEqual(asset['tags'], ['splitgate', 'promo'])
        self.assertTrue(asset['public_url'].startswith('https://staff.sglifers.com/assets/files/'))

        # Public file fetch works without proxy headers, and supports ?download=1
        raw = await self.client.get(f"/files/{asset['filename']}")
        self.assertEqual(raw.status, 200)
        self.assertEqual(await raw.read(), b'\x89PNG\r\n\x1a\nfake-png')
        dl = await self.client.get(f"/files/{asset['filename']}?download=1")
        self.assertEqual(dl.status, 200)
        self.assertIn('attachment; filename="Splitgate-Banner.png"', dl.headers.get('Content-Disposition', ''))

        # Search and category filter
        listed = await (await self.client.get('/api/assets?q=promo&category=banner', headers=self._headers())).json()
        self.assertEqual(len(listed), 1)
        self.assertEqual(len(await (await self.client.get('/api/assets?category=logo', headers=self._headers())).json()), 0)

        # Another staffer cannot edit/delete someone else's asset, but an Event Lead can
        self.assertEqual((await self.client.post(f"/api/assets/{asset['id']}/update", json={'title': 'Hijack'}, headers=self._headers('staff-2', 'event_staff'))).status, 403)
        upd = await self.client.post(f"/api/assets/{asset['id']}/update", json={'title': 'Updated Banner', 'category': 'logo', 'tags': 'brand'}, headers=self._headers('lead-1', 'event_lead'))
        self.assertEqual(upd.status, 200)
        self.assertEqual((await upd.json())['category'], 'logo')

        deleted = await self.client.post(f"/api/assets/{asset['id']}/delete", json={}, headers=self._headers('staff-1', 'event_staff'))
        self.assertEqual(deleted.status, 200)
        self.assertEqual((await self.client.get(f"/files/{asset['filename']}")).status, 404)

    async def test_admin_health_cleanup_and_audit(self):
        # Non-admins (including event_lead) are forbidden from admin endpoints
        self.assertEqual((await self.client.get('/api/admin/health', headers=self._headers('lead-1', 'event_lead'))).status, 403)
        self.assertEqual((await self.client.get('/api/admin/audit', headers=self._headers('lead-1', 'event_lead'))).status, 403)

        # Upload an asset, then delete its backing file on disk and add an untracked file
        form = FormData()
        form.add_field('file', b'\x89PNG\r\n\x1a\nfake-png', filename='a.png', content_type='image/png')
        form.add_field('title', 'Orphan Test')
        created = await (await self.client.post('/api/assets', data=form, headers=self._headers('staff-1', 'event_staff'))).json()
        (Path(self.config.storage_dir) / created['filename']).unlink()
        (Path(self.config.storage_dir) / 'stray.png').write_bytes(b'1234')

        admin_h = self._headers('admin-1', 'admin')
        health = await (await self.client.get('/api/admin/health', headers=admin_h)).json()
        self.assertEqual(health['total_assets'], 1)
        self.assertEqual(len(health['missing_files']), 1)
        self.assertEqual([x['filename'] for x in health['untracked_files']], ['stray.png'])

        cleaned = await (await self.client.post('/api/admin/cleanup', json={}, headers=admin_h)).json()
        self.assertEqual(cleaned['removed_rows'], 1)
        self.assertEqual(cleaned['removed_files'], 1)
        self.assertEqual(cleaned['health']['total_assets'], 0)
        self.assertFalse((Path(self.config.storage_dir) / 'stray.png').exists())

        audit = await (await self.client.get('/api/admin/audit', headers=admin_h)).json()
        self.assertEqual([r['action'] for r in audit], ['cleanup', 'upload'])
