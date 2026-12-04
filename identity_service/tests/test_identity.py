import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from unittest.mock import patch
from aiohttp import web
from aiohttp.test_utils import TestServer, TestClient
from identity_service.config import IdentityConfig
from identity_service.server import IdentityServer, COOKIE, STATE

class IdentityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.env=patch.dict('os.environ',{'EVENTS_PROXY_TOKEN':'x'*32,'TOOLS_PROXY_TOKEN':'y'*32,'SSO_DISCORD_CLIENT_ID':'123'})
        self.env.start()
        self.now=1000
        self.calls=[]
        async def app_handler(request):
            self.calls.append(dict(request.headers))
            return web.json_response({'user':request.headers.get('X-SGL-User'),'path':request.path})
        app=web.Application();app.router.add_route('*','/{path:.*}',app_handler)
        self.upstream=TestServer(app);await self.upstream.start_server()
        self.config=IdentityConfig(origin='https://staff.example',database=str(Path(self.temp.name)/'identity.db'),idle_seconds=60,session_seconds=300,apps={'events':{'path':'/','upstream':str(self.upstream.make_url('')).rstrip('/'),'token_env':'EVENTS_PROXY_TOKEN'},'tools':{'path':'/tools/','upstream':str(self.upstream.make_url('')).rstrip('/'),'token_env':'TOOLS_PROXY_TOKEN'}})
        self.exchanges=0
        async def exchange(code):
            self.exchanges+=1
            return '123456'
        self.server=IdentityServer(self.config,exchange=exchange,clock=lambda:self.now)
        self.client=TestClient(TestServer(self.server.app));await self.client.start_server()
        self.headers={'Host':'staff.example'}

    async def asyncTearDown(self):
        await self.client.close();await self.upstream.close()
        self.env.stop();self.temp.cleanup()

    async def login(self, destination='/'):
        response=await self.client.get('/auth/login',params={'return_to':destination},headers=self.headers,allow_redirects=False)
        self.assertEqual(response.status,302)
        state=parse_qs(urlsplit(response.headers['Location']).query)['state'][0]
        response=await self.client.get('/auth/callback',params={'state':state,'code':'test'},headers=self.headers|{'Cookie':f'{STATE}={state}'},allow_redirects=False)
        self.assertEqual(response.status,302)
        cookie=response.cookies[COOKIE]
        self.assertTrue(cookie['secure']);self.assertTrue(cookie['httponly']);self.assertEqual(cookie['path'],'/')
        self.assertEqual(response.headers['Location'],destination)
        return cookie.value,state

    async def test_shared_session_two_apps_forgery_and_logout(self):
        token,_=await self.login('/tools/example')
        headers=self.headers|{'Cookie':f'{COOKIE}={token}','X-SGL-User':'attacker','X-SGL-Proxy-Token':'forged'}
        for path in ('/api/events','/tools/example'):
            response=await self.client.get(path,headers=headers)
            self.assertEqual(response.status,200)
            self.assertEqual((await response.json())['user'],'123456')
        self.assertEqual(self.exchanges,1)
        self.assertEqual(self.calls[0]['X-SGL-Proxy-Token'],'x'*32)
        self.assertEqual(self.calls[1]['X-SGL-Proxy-Token'],'y'*32)
        self.assertNotIn('Cookie',self.calls[0])
        response=await self.client.get('/_identity/session',headers=headers)
        csrf=(await response.json())['csrf']
        response=await self.client.post('/auth/logout',headers=headers)
        self.assertEqual(response.status,403)
        response=await self.client.post('/auth/logout',headers=headers|{'Origin':self.config.origin,'X-CSRF-Token':csrf})
        self.assertEqual(response.status,200)
        response=await self.client.get('/api/events',headers=headers)
        self.assertEqual(response.status,401)
        response=await self.client.get('/tools/example',headers=headers,allow_redirects=False)
        self.assertEqual(response.status,302)

    async def test_state_binding_replay_and_redirect_validation(self):
        for destination in ('https://evil.example','//evil.example','/%2fevil.example','/auth/login','/x\\evil'):
            response=await self.client.get('/auth/login',params={'return_to':destination},headers=self.headers,allow_redirects=False)
            self.assertEqual(response.status,400,destination)
        response=await self.client.get('/auth/callback?state=forged&code=x',headers=self.headers)
        self.assertEqual(response.status,403)
        _,state=await self.login()
        response=await self.client.get('/auth/callback',params={'state':state,'code':'test'},headers=self.headers|{'Cookie':f'{STATE}={state}'})
        self.assertEqual(response.status,403)

    async def test_idle_and_absolute_expiry_and_new_login_rotation(self):
        token,_=await self.login()
        self.now+=61
        response=await self.client.get('/_identity/session',headers=self.headers|{'Cookie':f'{COOKIE}={token}'})
        self.assertEqual(response.status,401)
        token,_=await self.login()
        for _ in range(5):
            self.now+=50
            response=await self.client.get('/_identity/session',headers=self.headers|{'Cookie':f'{COOKIE}={token}'})
            self.assertEqual(response.status,200)
        self.now+=51
        response=await self.client.get('/_identity/session',headers=self.headers|{'Cookie':f'{COOKIE}={token}'})
        self.assertEqual(response.status,401)

    async def test_api_unauthenticated_and_host_validation(self):
        response=await self.client.get('/api/events',headers=self.headers)
        self.assertEqual(response.status,401)
        self.assertIn('login',await response.json())
        response=await self.client.get('/auth/login',headers={'Host':'evil.example'})
        self.assertEqual(response.status,403)

    async def test_authenticated_mutation_requires_origin_and_csrf(self):
        token,_=await self.login()
        headers=self.headers|{'Cookie':f'{COOKIE}={token}'}
        response=await self.client.get('/_identity/session',headers=headers)
        csrf=(await response.json())['csrf']
        for extras in ({},{'Origin':'https://evil.example','X-CSRF-Token':csrf}):
            response=await self.client.post('/api/events',headers=headers|extras,json={})
            self.assertEqual(response.status,403)
        response=await self.client.post('/api/events',headers=headers|{'Origin':self.config.origin,'X-CSRF-Token':csrf},json={})
        self.assertEqual(response.status,200)

    async def test_centralized_rbac_scopes_anti_spoofing_and_fail_closed(self):
        membership_state={'main':{'status':'member','role_ids':['50']},'staff':{'status':'member','role_ids':['20']}}
        bot_calls=[]
        async def bot_rpc(request):
            if request.headers.get('Authorization')!='Bearer '+'b'*32:
                return web.json_response({'error':'Unauthorized'},status=403)
            payload=await request.json()
            bot_calls.append(payload)
            return web.json_response({'result':membership_state[payload['guild']]})
        bot_app=web.Application();bot_app.router.add_post('/rpc/membership',bot_rpc)
        bot_server=TestServer(bot_app);await bot_server.start_server()
        try:
            with patch.dict('os.environ',{'IDENTITY_DISCORD_API_KEY':'b'*32}):
                cfg=IdentityConfig(
                    origin='https://staff.example',
                    database=str(Path(self.temp.name)/'rbac.db'),
                    bot_url=str(bot_server.make_url('')).rstrip('/'),
                    roles={'main':{'creator':50},'staff':{'admin':10,'event_lead':20,'event_staff':30}},
                    apps={
                        'events':{'path':'/','upstream':str(self.upstream.make_url('')).rstrip('/'),'token_env':'EVENTS_PROXY_TOKEN'},
                        'mod':{'path':'/mod/','upstream':str(self.upstream.make_url('')).rstrip('/'),'token_env':'TOOLS_PROXY_TOKEN','required_scopes':['admin']},
                    },
                )
                rbac_server=IdentityServer(cfg,exchange=self.server.exchange,clock=lambda:self.now)
                rbac_client=TestClient(TestServer(rbac_server.app));await rbac_client.start_server()
                try:
                    # Login via rbac_client
                    r=await rbac_client.get('/auth/login?return_to=/',headers=self.headers,allow_redirects=False)
                    state=parse_qs(urlsplit(r.headers['Location']).query)['state'][0]
                    r=await rbac_client.get(f'/auth/callback?code=ok&state={state}',headers=self.headers|{'Cookie':f'{STATE}={state}'},allow_redirects=False)
                    token=r.cookies[COOKIE].value
                    # Client tries to spoof X-SGL-Scopes: admin,event_staff
                    headers=self.headers|{'Cookie':f'{COOKIE}={token}','X-SGL-Scopes':'admin,event_staff'}
                    response=await rbac_client.get('/api/events',headers=headers)
                    self.assertEqual(response.status,200)
                    # Resolves both main ('creator') and staff ('event_lead'), ignoring spoofed scopes
                    self.assertEqual(self.calls[-1]['X-SGL-Scopes'],'creator,event_lead')
                    self.assertEqual(bot_calls[-2:], [{'guild':'main','user':'123456'},{'guild':'staff','user':'123456'}])
                    # Coarse gate blocks /mod/ when user lacks 'admin'
                    response=await rbac_client.get('/mod/',headers=headers)
                    self.assertEqual(response.status,403)
                    # Live role revocation
                    membership_state={'main':{'status':'member','role_ids':[]},'staff':{'status':'member','role_ids':[]}}
                    response=await rbac_client.get('/api/events',headers=headers)
                    self.assertEqual(response.status,200)
                    self.assertEqual(self.calls[-1]['X-SGL-Scopes'],'')
                    # Unknown membership fails closed (503)
                    membership_state['staff']={'status':'unknown','role_ids':[]}
                    response=await rbac_client.get('/api/events',headers=headers)
                    self.assertEqual(response.status,503)
                finally:
                    await rbac_client.close()
        finally:
            await bot_server.close()

    async def test_session_store_survives_restart_and_rotates(self):
        from identity_service.store import SessionStore
        path=Path(self.temp.name)/'restart.db'
        store=SessionStore(path)
        first=store.issue('123',1000,300)
        store.close()
        store=SessionStore(path)
        try:
            self.assertEqual(store.get(first,1010,60)['user'],'123')
            second=store.issue('123',1010,300,previous=first)
            self.assertIsNone(store.get(first,1011,60))
            self.assertIsNotNone(store.get(second,1011,60))
        finally: store.close()

    async def test_public_prefixes_allows_unauthenticated_files(self):
        async def upstream(request):
            return web.Response(text=f"{request.path}|{request.headers.get('X-SGL-User', '')}")
        app=web.Application()
        app.router.add_route('*','/{tail:.*}',upstream)
        up_server=TestServer(app)
        await up_server.start_server()
        cfg=IdentityConfig(
            origin=self.config.origin,
            database=str(Path(self.temp.name)/'pub.db'),
            apps={'assets':{'path':'/assets/','upstream':f'http://127.0.0.1:{up_server.port}','token_env':'ASSETS_PROXY_TOKEN','required_scopes':['event_staff'],'public_prefixes':['/files/']}},
        )
        import os
        os.environ['ASSETS_PROXY_TOKEN']='a'*32
        async def _roles(u): return {'event_staff'}
        srv=IdentityServer(cfg,resolve_roles=_roles)
        cli=TestClient(TestServer(srv.app))
        await cli.start_server()
        try:
            host={'Host':urlsplit(cfg.origin).netloc}
            pub=await cli.get('/assets/files/abc.png',headers=host)
            self.assertEqual(pub.status,200)
            self.assertEqual(await pub.text(),'/files/abc.png|')
            priv=await cli.get('/assets/api/assets',headers=host)
            self.assertEqual(priv.status,401)
        finally:
            await cli.close()
            await up_server.close()
