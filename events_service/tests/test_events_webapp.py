import unittest
from aiohttp.test_utils import TestServer, TestClient, unused_port
from events_service.preview import build_preview


class WebappTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.port = unused_port()
        self.origin = f'http://127.0.0.1:{self.port}'
        app = await build_preview(self.port)
        self.client = TestClient(TestServer(app, host='127.0.0.1', port=self.port))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()

    async def test_static_shell_and_preview_identity(self):
        response = await self.client.get('/')
        self.assertEqual(response.status, 200)
        self.assertIn('Event operations', await response.text())
        for asset in ('app.js', 'style.css'):
            response = await self.client.get('/assets/' + asset)
            self.assertEqual(response.status, 200)
        response = await self.client.get('/api/session')
        identity = await response.json()
        self.assertTrue(identity['preview'])
        self.assertIn('lead', identity['roles'])

    async def test_preview_edits_real_backend_and_blocks_cross_origin(self):
        response = await self.client.get('/api/session')
        session = await response.json()
        response = await self.client.get('/api/events')
        events = await response.json()
        event = next(e for e in events if e['current']['state'] == 'waiting')
        path = f"/api/events/{event['id']}/actions/edit"
        body = {'revision': event['revision'], 'payload': {'changes': {'name':'Updated from the console'}}}
        response = await self.client.post(path, json=body)
        self.assertEqual(response.status, 403)
        headers = {'Origin':self.origin, 'X-CSRF-Token':session['csrf'], 'Idempotency-Key':'web-edit'}
        response = await self.client.post(path, json=body, headers=headers)
        self.assertEqual(response.status, 200)
        self.assertEqual((await response.json())['current']['config']['name'], 'Updated from the console')
        headers['Idempotency-Key'] = 'stale-edit'
        response = await self.client.post(path, json=body, headers=headers)
        self.assertEqual(response.status, 409)

    async def test_preview_rejects_rebinding_host(self):
        response = await self.client.get('/api/session', headers={'Host':'external.example'})
        self.assertEqual(response.status, 403)
