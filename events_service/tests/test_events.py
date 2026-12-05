import asyncio
import copy
import logging
import tempfile
import unittest
from pathlib import Path
from events_service.database import Database
from events_service.config import EventsConfig
from events_service.repository import EventRepository
from events_service.service import EventService, Actor
from events_service.models import Conflict, EventError, Forbidden, effective, ready, local_instant


class EventsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.temp.name) / 'db', logging.getLogger('test'))
        await self.db.open()
        self.repo = EventRepository(self.db)
        await self.repo.migrate()
        self.now = local_instant('2027-01-01T12:00:00', 'America/New_York')
        async def authority(user, surface):
            return {'member', 'event_lead'} if user == 'lead' else {'member', 'event_staff'} if user == 'staff' else {'member'}
        self.service = EventService(self.repo, EventsConfig(), authority, lambda: self.now)
        self.lead, self.staff = Actor('lead', 'web'), Actor('staff', 'staff')
        self.raw = {'name': 'Friday matches', 'zone': 'America/New_York', 'local_start': '2027-01-01T14:00:00',
                    'duration': 3600, 'lists': [{'id': 'host', 'name': 'Host', 'audience': 'staff', 'minimum': 1},
                                              {'id': 'player', 'name': 'Interested', 'audience': 'public'}], 'native_list': 'player'}
        self.counter = 0

    async def asyncTearDown(self):
        await self.db.close()
        self.temp.cleanup()

    async def create(self, **kwargs):
        self.counter += 1
        return await self.service.create(self.lead, self.raw | kwargs, str(self.counter))

    async def command(self, event, action, payload=None, actor=None):
        self.counter += 1
        return await self.service.command(actor or self.lead, event['id'], action, payload or {}, event['revision'], str(self.counter))

    async def join_host(self, event, **kwargs):
        return await self.command(event, 'join', {'list': event['current']['config']['lists'][0]['id'], 'audience': 'staff', **kwargs}, self.staff)

    async def test_transaction_rollback_and_cancellation(self):
        for error in (ValueError, asyncio.CancelledError):
            with self.assertRaises(error):
                async with self.db.transaction() as db:
                    db.execute("INSERT INTO events_resources VALUES ('test','1','{}')")
                    raise error()
            self.assertIsNone(await self.db.fetch_one("SELECT * FROM events_resources WHERE key='test'"))

    async def test_publication_and_start(self):
        event = await self.create()
        self.assertFalse(event['published'])
        event = await self.join_host(event)
        self.assertTrue(event['published'])
        self.now = event['current']['start']
        await self.service.tick()
        event = await self.repo.get(event['id'])
        self.assertEqual(event['current']['state'], 'running')
        self.assertEqual(len(event['current']['roster'][event['config']['lists'][0]['id']]), 1)

    async def test_publish_is_not_readiness_override(self):
        event = await self.create()
        event = await self.command(event, 'publish')
        with self.assertRaises(Conflict):
            await self.command(event, 'start')
        self.now = event['current']['start']
        await self.service.tick()
        self.assertEqual((await self.repo.get(event['id']))['current']['state'], 'cancelled')

    async def test_unpublished_cancellation_archived_once(self):
        event = await self.create()
        self.now = event['current']['start']
        await self.service.tick()
        self.now = event['current']['end']
        await self.service.tick()
        await self.service.tick()
        event = await self.repo.get(event['id'])
        self.assertFalse(event['published'])
        self.assertEqual(len(event['history']), 1)
        rows = await self.db.fetch_all("SELECT * FROM events_work WHERE kind='archive'")
        self.assertEqual(len(rows), 1)

    async def test_recurring_members_and_skip(self):
        event = await self.create(recurrence='weekly')
        event = await self.join_host(event, persistent=True)
        lid = event['config']['lists'][0]['id']
        event = await self.command(event, 'skip', {'list': lid, 'audience': 'staff'}, self.staff)
        self.assertFalse(ready(event))
        event = await self.join_host(event)
        self.assertTrue(ready(event))
        self.assertEqual(effective(event)[lid], ['staff'])
        self.now = event['current']['start']
        await self.service.tick()
        self.now = event['current']['end']
        await self.service.tick()
        event = await self.repo.get(event['id'])
        self.assertEqual(event['current']['ordinal'], 2)
        self.assertTrue(ready(event))

    async def test_native_bot_precedence_and_no_rollover_unsubscribe(self):
        event = await self.create(recurrence='weekly')
        event = await self.join_host(event)
        occ = event['current']['id']
        await self.service.native_input(event['id'], occ, 'player1', True)
        event = await self.repo.get(event['id'])
        lid = event['config']['native_list']
        event = await self.command(event, 'withdraw', {'list': lid}, Actor('player1', 'main'))
        await self.service.native_input(event['id'], occ, 'player1', True)
        self.assertNotIn('player1', effective(await self.repo.get(event['id']))[lid])
        await self.service.native_input(event['id'], occ, 'player1', False)
        await self.service.native_input(event['id'], occ, 'player1', True)
        self.assertIn('player1', effective(await self.repo.get(event['id']))[lid])
        self.now = event['current']['end']
        await self.service.tick()
        await self.service.native_input(event['id'], occ, 'player1', False)
        self.assertIn('player1', effective(await self.repo.get(event['id']))[lid])

    async def test_delete_mapped_list(self):
        event = await self.create(recurrence='weekly')
        event = await self.command(event, 'edit', {'scope': 'future', 'changes': {'lists': event['config']['lists'][:1]}})
        self.assertIsNone(event['config'].get('native_list'))

    async def test_stale_and_authority(self):
        event = await self.create()
        await self.join_host(event)
        with self.assertRaises(Conflict):
            await self.command(event, 'publish')
        with self.assertRaises(Forbidden):
            await self.command(event, 'cancel', actor=self.staff)

    async def test_idempotent_create(self):
        one = await self.service.create(self.lead, self.raw, 'same')
        two = await self.service.create(self.lead, self.raw, 'same')
        self.assertEqual(one, two)
        self.assertEqual(len(await self.repo.all()), 1)

    async def test_templates_copy_and_no_schedule(self):
        template = await self.service.templates(self.lead, 'create', {'name': 'Standard', 'config': self.raw})
        cfg = template['data']['config']
        self.assertNotIn('local_start', cfg)
        self.assertNotEqual(cfg['lists'][0]['id'], 'host')
        self.assertEqual(cfg['native_list'], cfg['lists'][1]['id'])

    def test_dst(self):
        with self.assertRaises(EventError):
            local_instant('2027-03-14T02:30:00', 'America/New_York')
        with self.assertRaises(EventError):
            local_instant('2027-11-07T01:30:00', 'America/New_York')
        self.assertEqual(local_instant('2027-11-07T01:30:00', 'America/New_York', 1) - local_instant('2027-11-07T01:30:00', 'America/New_York', 0), 3600)

    async def test_post_cutoff_loss_rechecks_at_start(self):
        event = await self.create(cutoff_seconds=3600)
        event = await self.join_host(event)
        self.now = event['current']['start'] - 3600
        await self.service.tick()
        event = await self.repo.get(event['id'])
        event = await self.command(event, 'withdraw', {'list': event['config']['lists'][0]['id'], 'audience': 'staff'}, self.staff)
        self.assertEqual(event['current']['state'], 'waiting')
        self.now = event['current']['start']
        await self.service.tick()
        self.assertEqual((await self.repo.get(event['id']))['current']['state'], 'cancelled')

    async def test_whole_downtime_uses_historical_cutoff(self):
        event = await self.create(cutoff_seconds=3600)
        self.now = event['current']['end'] + 10
        await self.service.tick()
        event = await self.repo.get(event['id'])
        self.assertEqual(event['history'][0]['state'], 'cancelled')
        self.assertIsNone(event['history'][0]['actual_start'])

    async def test_whole_downtime_never_invents_play(self):
        event = await self.create()
        event = await self.join_host(event)
        self.now = event['current']['end'] + 10
        await self.service.tick()
        history = (await self.repo.get(event['id']))['history'][0]
        self.assertEqual(history['state'], 'elapsed_unobserved')
        self.assertIsNone(history['actual_start'])

    async def test_concurrent_mutations_only_one_revision_wins(self):
        event = await self.create()
        results = await asyncio.gather(self.command(event, 'publish'), self.command(event, 'cancel'), return_exceptions=True)
        self.assertEqual(sum(isinstance(r, Conflict) for r in results), 1)

    async def test_role_loss_deactivates_but_return_does_not_restore(self):
        event = await self.create(recurrence='weekly')
        event = await self.join_host(event, persistent=True)
        await self.service.lose_eligibility('staff', 'staff')
        event = await self.repo.get(event['id'])
        self.assertFalse(ready(event))
        self.assertEqual(len(event['members']), 1)
        self.assertFalse(event['members'][0]['active'])

    async def test_running_roster_frozen_after_future_withdrawal(self):
        event = await self.create(recurrence='weekly')
        event = await self.join_host(event, persistent=True)
        event = await self.command(event, 'start')
        roster = copy.deepcopy(event['current']['roster'])
        event = await self.command(event, 'withdraw', {'list': event['config']['lists'][0]['id'], 'audience': 'staff', 'persistent': True}, self.staff)
        self.assertEqual(event['current']['roster'], roster)
        self.assertFalse(ready(event))

    async def test_series_end_preserves_running_then_closes(self):
        event = await self.create(recurrence='weekly')
        event = await self.join_host(event)
        event = await self.command(event, 'start')
        event = await self.command(event, 'end_series')
        self.assertEqual(event['current']['state'], 'running')
        event = await self.command(event, 'end', actor=self.staff)
        self.assertTrue(event['current']['archived'])
        self.assertEqual(event['current']['ordinal'], 1)

    async def test_scoped_list_add_and_rename(self):
        event = await self.create(recurrence='weekly')
        event = await self.join_host(event, persistent=True)
        lists = copy.deepcopy(event['config']['lists'])
        lists[0]['name'] = 'Lobby host'
        lists.append({'name': 'Streamer', 'audience': 'staff'})
        event = await self.command(event, 'edit', {'changes': {'lists': lists}})
        self.assertTrue(ready(event))
        new = event['current']['config']['lists'][-1]
        self.assertTrue(new['occurrence_only'])
        with self.assertRaises(Conflict):
            await self.command(event, 'join', {'list': new['id'], 'audience': 'staff', 'persistent': True}, self.staff)

    async def test_native_conflict_preserves_existing_choice(self):
        event = await self.create(lists=[{'id': 'a', 'name': 'A', 'audience': 'public'}, {'id': 'b', 'name': 'B', 'audience': 'public'}], native_list='b')
        a, b = [x['id'] for x in event['config']['lists']]
        event = await self.command(event, 'join', {'list': a}, Actor('player', 'main'))
        await self.service.native_input(event['id'], event['current']['id'], 'player', True)
        event = await self.repo.get(event['id'])
        self.assertEqual(effective(event)[a], ['player'])
        self.assertEqual(effective(event)[b], [])

    async def test_idempotent_retry_after_scheduled_time(self):
        event = await self.service.create(self.lead, self.raw, 'retry')
        self.now = event['current']['end'] + 100
        retry = await self.service.create(self.lead, self.raw, 'retry')
        self.assertEqual(retry, event)

    async def test_http_platform_identity_and_csrf_enforcement(self):
        from aiohttp import web
        from aiohttp.test_utils import make_mocked_request
        from events_service.web import EventsWeb
        server = EventsWeb(self.service, proxy_token='p' * 32)
        headers = {'X-SGL-Proxy-Token':'p' * 32,'X-SGL-User':'lead','X-SGL-CSRF':'csrf-secret','X-SGL-Origin':''}
        async def handler(request):
            return web.json_response({'user':request['actor'].user})
        self.assertEqual((await server.session(make_mocked_request('GET','/api/events',headers=headers),handler)).status,200)
        with self.assertRaises(web.HTTPUnauthorized):
            await server.session(make_mocked_request('GET','/api/events',headers={'Cookie':'events_session=valid','X-SGL-User':'lead'}),handler)
        with self.assertRaises(Forbidden):
            await server.session(make_mocked_request('POST','/api/events',headers=headers|{'Origin':'https://evil.example'}),handler)
        self.assertEqual((await server.session(make_mocked_request('POST','/api/events',headers=headers|{'Origin':'','X-CSRF-Token':'csrf-secret'}),handler)).status,200)

    async def test_events_no_longer_registers_oauth_or_local_logout(self):
        from events_service.web import EventsWeb
        paths={route.resource.canonical for route in EventsWeb(self.service).app.router.routes()}
        self.assertNotIn('/auth/callback',paths)
        self.assertNotIn('/auth/login',paths)
        self.assertNotIn('/api/logout',paths)

    async def test_repository_restart_retains_history_and_pending_work(self):
        event = await self.create()
        event = await self.command(event, 'cancel')
        await self.db.close()
        await self.db.open()
        await self.repo.migrate()
        recovered = await self.repo.get(event['id'])
        self.assertEqual(recovered, event)
        self.now = recovered['current']['end']
        await self.service.tick()
        self.assertEqual((await self.repo.get(event['id']))['history'][0]['state'], 'cancelled')
        self.assertTrue(await self.db.fetch_all("SELECT * FROM events_work WHERE kind='archive'"))

    async def test_multi_to_single_requires_participant_resolution(self):
        event = await self.create(multiple_public=True, lists=[{'id': 'a', 'name': 'A', 'audience': 'public'}, {'id': 'b', 'name': 'B', 'audience': 'public'}], native_list='a')
        for item in event['config']['lists']:
            event = await self.command(event, 'join', {'list': item['id']}, Actor('player', 'main'))
        with self.assertRaises(Conflict):
            await self.command(event, 'edit', {'changes': {'multiple_public': False}})

    async def test_unknown_eligibility_does_not_cancel_or_erase(self):
        event = await self.create()
        event = await self.join_host(event)
        async def unavailable(user, surface):
            raise Forbidden('Lookup temporarily unavailable')
        self.service.authority = unavailable
        self.now = event['current']['start']
        await self.service.tick()
        current = await self.repo.get(event['id'])
        self.assertEqual(current['current']['state'], 'waiting')
        self.assertTrue(current['members'][0]['active'])

    async def test_split_process_rpc_commands_and_authentication(self):
        from aiohttp.test_utils import TestServer
        from events_service.transport import RPCServer, RPCClient
        from events_service.__main__ import handlers
        rpc = RPCServer(handlers(self.service), 'x' * 32, '127.0.0.1', 0)
        server = TestServer(rpc.app)
        await server.start_server()
        client = RPCClient(str(server.make_url('')).rstrip('/'), 'x' * 32)
        invalid = RPCClient(str(server.make_url('')).rstrip('/'), 'wrong')
        try:
            event = await self.create()
            fetched = await client.call('event', event_id=event['id'])
            self.assertEqual(fetched, event)
            updated = await client.call('command', user='lead', surface='main', event_id=event['id'], action='publish', payload={}, revision=event['revision'], key='rpc-publish')
            self.assertTrue(updated['published'])
            with self.assertRaises(Forbidden):
                await invalid.call('events')
            with self.assertRaises(Forbidden):
                await client.call('authorize', user='lead', surface='web')
        finally:
            await client.close()
            await invalid.close()
            await server.close()

    async def test_delivery_claim_exclusive_and_expired_lease_fenced(self):
        await self.create()
        first = await self.repo.claim_work(self.now)
        second = await self.repo.claim_work(self.now)
        self.assertNotEqual(first['key'], second['key'])
        with self.assertRaises(Conflict):
            await self.repo.finish_work(first['key'], 'wrong-lease', 'sent', self.now)
        await self.repo.claim_work(self.now + 301)
        with self.assertRaises(Conflict):
            await self.repo.finish_work(first['key'], first['lease'], 'sent', self.now + 301)
        row = await self.db.fetch_one('SELECT status FROM events_work WHERE key=?', (first['key'],))
        self.assertEqual(row['status'], 'uncertain')

    async def test_backend_role_verification_over_bot_http(self):
        from aiohttp.test_utils import TestServer
        from events_service.transport import RPCServer, RPCClient
        async def authority(user, surface):
            return ['member', 'event_lead'] if surface == 'main' else ['member', 'event_staff']
        rpc = RPCServer({'authority': authority}, 's' * 32, '127.0.0.1', 0)
        server = TestServer(rpc.app)
        await server.start_server()
        client = RPCClient(str(server.make_url('')).rstrip('/'), 's' * 32)
        async def lookup(user, surface):
            return set(await client.call('authority', user=user, surface=surface))
        self.service.authority = lookup
        try:
            await self.service.authorize(Actor('1', 'main'), 'event_lead')
            with self.assertRaises(Forbidden):
                await self.service.authorize(Actor('1', 'web'), 'event_lead')
            await server.close()
            with self.assertRaises(Forbidden):
                await self.service.authorize(Actor('1', 'main'), 'event_lead')
        finally:
            await client.close()
            await server.close()

    async def test_admin_http_boundary_and_role_revocation(self):
        import time
        from aiohttp.test_utils import TestServer, TestClient
        from events_service.web import EventsWeb, digest
        scopes_by_user = {'lead': 'event_lead', 'ops': 'admin', 'staff': 'event_staff'}
        event = await self.create()
        for user in scopes_by_user:
            await self.db.execute('INSERT INTO events_sessions VALUES (?,?,?,?)', (digest(user), user, 'csrf', time.time()+1000))
        client = TestClient(TestServer(EventsWeb(self.service, proxy_token='p' * 32).app))
        await client.start_server()
        try:
            for user in ('lead','staff'):
                headers={'X-SGL-Proxy-Token':'p' * 32,'X-SGL-User':user,'X-SGL-CSRF':'csrf','X-SGL-Origin':'','X-SGL-Scopes':scopes_by_user[user]}
                for path in ('/admin/', '/api/admin/events', '/api/admin/delivery', '/api/admin/history/'+event['id']):
                    response=await client.get(path, headers=headers)
                    self.assertEqual(response.status,403,(user,path))
                response=await client.post('/api/admin/delivery/retry',json={'key':'fake'},headers=headers|{'Origin':'','X-CSRF-Token':'csrf'})
                self.assertEqual(response.status,403)
                response=await client.get('/api/events',headers=headers)
                self.assertEqual(response.status,200)
                self.assertNotIn('native',(await response.json())[0])
                response=await client.get('/api/update-status',headers=headers)
                self.assertEqual(response.status,200)
                self.assertTrue(all(v in ('up_to_date','pending','attention') for v in (await response.json()).values()))
                for path in ('/api/delivery','/api/history/'+event['id']):
                    response=await client.get(path,headers=headers)
                    self.assertEqual(response.status,404)
            headers={'X-SGL-Proxy-Token':'p' * 32,'X-SGL-User':'ops','X-SGL-CSRF':'csrf','X-SGL-Origin':'','X-SGL-Scopes':'admin'}
            for path in ('/admin/','/api/admin/delivery','/api/admin/history/'+event['id'],'/api/session'):
                response=await client.get(path,headers=headers)
                self.assertEqual(response.status,200,path)
            response=await client.get('/api/events',headers=headers)
            self.assertEqual(response.status,403)  # Admin is not Event Staff.
            response=await client.post('/api/admin/delivery/retry',json={'key':'fake'},headers=headers)
            self.assertEqual(response.status,403)  # CSRF still enforced.
            headers['X-SGL-Scopes']=''
            response=await client.get('/api/admin/delivery',headers=headers)
            self.assertEqual(response.status,403)  # No stale privilege in session.
        finally:
            await client.close()

    async def test_admin_requires_explicit_role_not_lead(self):
        with self.assertRaises(Forbidden):
            await self.service.authorize(self.lead, 'admin')
        await self.service.authorize(Actor('1', 'web', scopes=frozenset({'admin'})), 'admin')
        with self.assertRaises(Forbidden):
            await self.service.authorize(Actor('1', 'web', scopes=frozenset({'event_lead'})), 'admin')
        with self.assertRaises(Forbidden):
            await self.service.authorize(Actor('1', 'web', scopes=frozenset({'admin'})), 'event_staff')
        event = await self.create()
        joined = await self.service.command(
            Actor('staff-web', 'web', scopes=frozenset({'event_staff'})),
            event['id'],
            'join',
            {'list': event['current']['config']['lists'][0]['id'], 'audience': 'staff', 'occurrence': event['current']['id']},
            event['revision'],
            'web-staff-join',
        )
        self.assertTrue(any(m['user'] == 'staff-web' and m['active'] for m in joined['members']))

    async def test_events_config_loads_without_role_ids(self):
        import json
        cfg_path = Path(self.temp.name) / 'events.json'
        cfg_path.write_text(json.dumps({
            'main_guild': 1,
            'staff_guild': 2,
            'origin': 'https://staff.sglifers.com',
        }), encoding='utf-8')
        cfg = EventsConfig.load(cfg_path)
        self.assertEqual((cfg.main_guild, cfg.staff_guild), (1, 2))

    async def test_image_upload_and_validation(self):
        from aiohttp import FormData
        from aiohttp.test_utils import TestServer, TestClient
        from events_service.web import EventsWeb
        client = TestClient(TestServer(EventsWeb(self.service, proxy_token='p' * 32).app))
        await client.start_server()
        try:
            headers = {'X-SGL-Proxy-Token': 'p' * 32, 'X-SGL-User': 'lead', 'X-SGL-CSRF': 'csrf', 'X-SGL-Origin': '', 'Origin': '', 'X-CSRF-Token': 'csrf', 'X-SGL-Scopes': 'event_lead'}
            form = FormData()
            form.add_field('file', b'\x89PNG\r\n\x1a\nfake-png', filename='banner.png', content_type='image/png')
            resp = await client.post('/api/uploads', data=form, headers=headers)
            self.assertEqual(resp.status, 200)
            url = (await resp.json())['url']
            self.assertTrue(url.startswith('uploads/') and url.endswith('.png'))
            fetched = await client.get('/' + url, headers=headers)
            self.assertEqual(fetched.status, 200)
            self.assertEqual(await fetched.read(), b'\x89PNG\r\n\x1a\nfake-png')
            created = await self.create(image=url)
            self.assertEqual(created['config']['image'], url)

            bad_form = FormData()
            bad_form.add_field('file', b'not-an-image', filename='bad.txt', content_type='text/plain')
            bad_resp = await client.post('/api/uploads', data=bad_form, headers=headers)
            self.assertEqual(bad_resp.status, 400)
            with self.assertRaises(EventError):
                await self.create(image='uploads/../secret.png')
        finally:
            await client.close()

    async def test_staged_event_lifecycle(self):
        created = await self.service.create(
            self.lead,
            {
                'name': 'Future Raid',
                'description': 'Idea in backlog',
                'zone': 'UTC',
                'duration': 5400,
                'staged': True,
                'lists': [{'id': 'host', 'name': 'Host', 'audience': 'staff', 'minimum': 1}],
            },
            'stage-1',
        )
        self.assertEqual(created['current']['state'], 'staged')
        self.assertIsNone(created['current']['start'])
        self.assertIsNone(created['current']['end'])
        self.assertEqual(created['current']['config']['duration'], 5400)
        self.assertEqual(await self.db.fetch_all('SELECT kind FROM events_work'), [])

        host_id = created['current']['config']['lists'][0]['id']

        await self.service.tick()
        fetched = await self.repo.get(created['id'])
        self.assertEqual(fetched['current']['state'], 'staged')

        for action, payload in [
            ('join', {'list': host_id, 'audience': 'staff'}),
            ('publish', {}),
            ('start', {}),
        ]:
            with self.assertRaises(Conflict):
                await self.service.command(
                    self.staff if action == 'join' else self.lead,
                    created['id'],
                    action,
                    payload,
                    fetched['revision'],
                    f'blocked-{action}',
                )

        edited = await self.service.command(
            self.lead,
            created['id'],
            'edit',
            {'changes': {'name': 'Refined Raid', 'duration': 7200}},
            fetched['revision'],
            'edit-staged',
        )
        self.assertEqual(edited['current']['state'], 'staged')
        self.assertEqual(edited['current']['config']['name'], 'Refined Raid')
        self.assertEqual(edited['current']['config']['duration'], 7200)
        self.assertEqual(await self.db.fetch_all('SELECT kind FROM events_work'), [])

        scheduled = await self.service.command(
            self.lead,
            created['id'],
            'schedule',
            {'changes': {'name': 'Launch Raid', 'local_start': '2030-01-10T18:00', 'zone': 'UTC'}},
            edited['revision'],
            'schedule-staged',
        )
        self.assertEqual(scheduled['id'], created['id'])
        self.assertEqual(scheduled['current']['state'], 'waiting')
        self.assertEqual(scheduled['current']['config']['name'], 'Launch Raid')
        self.assertIsNotNone(scheduled['current']['start'])
        self.assertEqual(scheduled['current']['end'] - scheduled['current']['start'], 7200)
        kinds = [r['kind'] for r in await self.db.fetch_all('SELECT kind FROM events_work ORDER BY rowid')]
        self.assertEqual(kinds, ['refresh'])

        signed = await self.service.command(
            self.staff,
            created['id'],
            'join',
            {'list': host_id, 'audience': 'staff'},
            scheduled['revision'],
            'join-after-schedule',
        )
        self.assertTrue(signed['published'])

    async def test_discard_staged_event_and_recurrence_presets(self):
        staged = await self.service.create(
            self.lead,
            {'name': 'Cancelled Idea', 'zone': 'UTC', 'duration': 3600, 'staged': True},
            'discard-stage',
        )
        discarded = await self.service.command(
            self.lead, staged['id'], 'cancel', {'reason': 'Not needed'}, staged['revision'], 'discard-do',
        )
        self.assertEqual(discarded['current']['state'], 'cancelled')
        self.assertTrue(discarded['current']['archived'])
        self.assertFalse(discarded['series_active'])
        self.assertEqual(len(discarded['history']), 1)
        self.assertEqual(await self.db.fetch_all('SELECT kind FROM events_work'), [])

        from events_service.models import next_start
        biweekly = await self.create(recurrence='biweekly', local_start='2027-01-05T19:00:00', zone='UTC')
        self.assertEqual(next_start(biweekly), local_instant('2027-01-19T19:00:00', 'UTC'))

        # 2026-03-31 is the 5th Tuesday of March; April has 4 Tuesdays (28th), June has 5 Tuesdays (30th).
        self.now = local_instant('2026-03-01T12:00:00', 'UTC')
        monthly = await self.create(recurrence='monthly', local_start='2026-03-31T19:00:00', zone='UTC')
        self.assertEqual(next_start(monthly), local_instant('2026-04-28T19:00:00', 'UTC'))
        monthly['current']['start'] = next_start(monthly)
        self.assertEqual(next_start(monthly), local_instant('2026-05-26T19:00:00', 'UTC'))
        monthly['current']['start'] = next_start(monthly)
        self.assertEqual(next_start(monthly), local_instant('2026-06-30T19:00:00', 'UTC'))

        bimonthly = await self.create(recurrence='bimonthly', local_start='2026-03-31T19:00:00', zone='UTC')
        self.assertEqual(next_start(bimonthly), local_instant('2026-05-26T19:00:00', 'UTC'))

    async def test_directory_members_lookup_and_cache(self):
        from events_service.directory import DiscordDirectory
        calls = []
        class FakeClient:
            async def call(self, method, **kwargs):
                calls.append((method, kwargs))
                return {u: {'id': u, 'name': f'User {u}', 'avatar': f'https://cdn.example/{u}.png'} for u in kwargs['users']}
        directory = DiscordDirectory(FakeClient(), EventsConfig(main_guild=1, staff_guild=2))
        first = await directory.members(['111', '222', 'bad-id', '111'])
        self.assertEqual(first['111']['name'], 'User 111')
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1]['users'], ['111', '222'])
        second = await directory.members(['111', '222'])
        self.assertEqual(second['222']['avatar'], 'https://cdn.example/222.png')
        self.assertEqual(len(calls), 1)

    async def test_list_button_emoji_validation(self):
        for valid in ('🎮', '⚔️', '1️⃣', '🇺🇸', '🧑‍🚀', '<:sgl:123456789012345678>', '<a:hype:123456789012345678>'):
            ev = await self.create(native_list=None, lists=[{'id': 'l1', 'name': 'Host', 'audience': 'staff', 'emoji': valid}])
            self.assertEqual(ev['current']['config']['lists'][0]['emoji'], valid)
        blank = await self.create(native_list=None, lists=[{'id': 'l1', 'name': 'Host', 'audience': 'staff', 'emoji': '   '}])
        self.assertNotIn('emoji', blank['current']['config']['lists'][0])
        for invalid in ('host', '12', '🎮🔥', '<:bad:notdigits>', 'hello world'):
            with self.assertRaises(EventError):
                await self.create(native_list=None, lists=[{'id': 'l1', 'name': 'Host', 'audience': 'staff', 'emoji': invalid}])

    async def test_directory_custom_emoji_restriction(self):
        from events_service.directory import DiscordDirectory
        calls = []
        class FakeClient:
            async def call(self, method, **kwargs):
                calls.append((method, kwargs))
                if kwargs['guild'] == 'main':
                    return [{'id': '111111111111111111', 'name': 'sgl', 'animated': False, 'tag': '<:sgl:111111111111111111>', 'url': 'https://cdn.example/sgl.png'}]
                return [{'id': '222222222222222222', 'name': 'staff', 'animated': False, 'tag': '<:staff:222222222222222222>', 'url': 'https://cdn.example/staff.png'}]
        directory = DiscordDirectory(FakeClient(), EventsConfig(main_guild=1, staff_guild=2))
        self.service.directory = directory
        first = await directory.emojis()
        self.assertEqual([e['id'] for e in first], ['111111111111111111', '222222222222222222'])
        self.assertEqual(len(calls), 2)
        await directory.emojis()
        self.assertEqual(len(calls), 2)

        ok_ev = await self.create(native_list=None, lists=[{'id': 'l1', 'name': 'Host', 'audience': 'staff', 'emoji': '<:staff:222222222222222222>'}])
        self.assertEqual(ok_ev['current']['config']['lists'][0]['emoji'], '<:staff:222222222222222222>')
        with self.assertRaises(EventError):
            await self.create(native_list=None, lists=[{'id': 'l1', 'name': 'Host', 'audience': 'staff', 'emoji': '<:outsider:999999999999999999>'}])

    async def test_event_lead_settings_management(self):
        import json
        from aiohttp.test_utils import TestServer, TestClient
        from events_service.web import EventsWeb

        cfg_path = Path(self.temp.name) / 'events.json'
        cfg_path.write_text(json.dumps({
            'main_guild': 1,
            'staff_guild': 2,
            'origin': 'https://staff.sglifers.com',
            'channels': {'main_board': 10, 'staff_board': 20, 'announcements': 11, 'archive': 21},
            'join_url': 'https://discord.gg/sglifers',
        }), encoding='utf-8')
        self.service.config = EventsConfig.load(cfg_path)
        self.service.config_path = cfg_path

        class FakeDirectory:
            async def text_channels(self):
                return {
                    'main': [{'id': '10', 'name': 'events'}, {'id': '11', 'name': 'announcements'}, {'id': '12', 'name': 'other-main'}],
                    'staff': [{'id': '20', 'name': 'staff-board'}, {'id': '21', 'name': 'archive'}, {'id': '22', 'name': 'other-staff'}],
                }
        self.service.directory = FakeDirectory()

        client = TestClient(TestServer(EventsWeb(self.service, proxy_token='p' * 32).app))
        await client.start_server()
        try:
            staff_h = {'X-SGL-Proxy-Token': 'p' * 32, 'X-SGL-User': 'staff', 'X-SGL-CSRF': 'c', 'X-SGL-Origin': 'https://staff.sglifers.com', 'Origin': 'https://staff.sglifers.com', 'X-CSRF-Token': 'c', 'X-SGL-Scopes': 'event_staff'}
            lead_h = {**staff_h, 'X-SGL-User': 'lead', 'X-SGL-Scopes': 'event_lead'}

            self.assertEqual((await client.get('/api/settings', headers=staff_h)).status, 403)
            got = await client.get('/api/settings', headers=lead_h)
            self.assertEqual(got.status, 200)
            self.assertEqual((await got.json())['channels']['main_board'], 10)

            bad = await client.post('/api/settings', json={
                'channels': {'main_board': '20', 'staff_board': '20', 'announcements': '11', 'archive': '21'},
                'join_url': 'https://discord.gg/new', 'warning_seconds': 3600, 'cutoff_seconds': 60,
            }, headers=lead_h)
            self.assertEqual(bad.status, 400)

            ok = await client.post('/api/settings', json={
                'channels': {'main_board': '12', 'staff_board': '22', 'announcements': '11', 'archive': '21'},
                'join_url': 'https://discord.gg/updated', 'warning_seconds': 7200, 'cutoff_seconds': 300,
            }, headers=lead_h)
            self.assertEqual(ok.status, 200)
            saved = json.loads(cfg_path.read_text(encoding='utf-8'))
            self.assertEqual(saved['channels']['main_board'], 12)
            self.assertEqual(saved['channels']['staff_board'], 22)
            self.assertEqual(saved['join_url'], 'https://discord.gg/updated')
            self.assertEqual(saved['main_guild'], 1)
            self.assertEqual(self.service.config.warning_seconds, 7200)
        finally:
            await client.close()

    async def test_directory_authority_scopes_staff_and_main(self):
        from events_service.directory import DiscordDirectory

        class FakeClient:
            async def call(self, method, **kwargs):
                if kwargs['guild'] == 'main':
                    return {'status': 'member', 'guild_id': '1', 'role_ids': ['999']}
                return {'status': 'member', 'guild_id': '2', 'role_ids': ['101']}

        directory = DiscordDirectory(FakeClient(), EventsConfig(main_guild=1, staff_guild=2), staff_roles={'event_staff': 101, 'event_lead': 102})
        self.assertEqual(await directory.authority('u1', 'main'), {'member'})
        self.assertEqual(await directory.authority('u1', 'staff'), {'member', 'event_staff'})

    async def test_single_selection_switches_without_confirmation(self):
        ev = await self.create(
            native_list=None,
            multiple_staff=False,
            lists=[
                {'id': 'a', 'name': 'Host', 'audience': 'staff'},
                {'id': 'b', 'name': 'Co-Host', 'audience': 'staff'},
            ],
        )
        a_id, b_id = [x['id'] for x in ev['current']['config']['lists']]
        first = await self.command(ev, 'join', {'list': a_id, 'audience': 'staff'}, self.staff)
        switched = await self.command(first, 'join', {'list': b_id, 'audience': 'staff'}, self.staff)
        roster = effective(switched)
        self.assertEqual(roster[a_id], [])
        self.assertEqual(roster[b_id], ['staff'])
