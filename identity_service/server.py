from __future__ import annotations
import os
import secrets
import time
from urllib.parse import urlencode, urlsplit, unquote
import aiohttp
from aiohttp import web
from identity_service.store import SessionStore

COOKIE='__Host-sgl-session'
STATE='__Host-sgl-oauth'

class IdentityServer:
    def __init__(self, config, *, exchange=None, resolve_roles=None, clock=time.time):
        config.validate()
        self.config,self.clock=config,clock
        self.store=SessionStore(config.database)
        self.exchange=exchange or self.discord_identity
        self.resolve_roles=resolve_roles or self.discord_roles
        self.bot_token=os.environ.get(config.bot_token_env,'')
        has_roles=any(any(m.values()) for m in config.roles.values())
        if resolve_roles is None and has_roles and len(self.bot_token)<32:
            self.store.close()
            raise ValueError(f"Configure {config.bot_token_env} with at least 32 random characters")
        self.http=None
        self.tokens={}
        for name,app in config.apps.items():
            token=os.environ.get(app['token_env'],'')
            if len(token)<32:
                self.store.close()
                raise ValueError(f"Configure {app['token_env']} with at least 32 random characters")
            self.tokens[name]=token
        self.app=web.Application(middlewares=[self.guard],client_max_size=9*1024*1024)
        self.app.add_routes([web.get('/auth/login',self.login),web.get('/auth/callback',self.callback),web.post('/auth/logout',self.logout),web.get('/_identity/session',self.identity),web.route('*','/{path:.*}',self.proxy)])
        self.app.on_startup.append(self.start)
        self.app.on_cleanup.append(self.close)

    async def start(self, app):
        self.http=aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30),auto_decompress=False)

    async def close(self, app):
        if self.http: await self.http.close()
        self.store.close()

    @web.middleware
    async def guard(self, request, handler):
        if request.host != urlsplit(self.config.origin).netloc:
            raise web.HTTPForbidden(text='Unexpected host')
        if '%' in request.path or '\\' in request.path or any(p in ('.','..') for p in request.path.split('/')):
            raise web.HTTPBadRequest(text='Invalid path')
        now=self.clock()
        self.store.prune(now,self.config.idle_seconds)
        request['session']=self.store.get(request.cookies.get(COOKIE,''),now,self.config.idle_seconds)
        if request.path not in ('/auth/login','/auth/callback'):
            if request.method in ('GET','HEAD') and any(request.path+'/'==app['path'] for app in self.config.apps.values()):
                target=request.path+'/'+(('?'+request.query_string) if request.query_string else '')
                raise web.HTTPFound(target)
            is_public=self._is_public(request)
            if not request['session'] and not is_public:
                if request.method not in ('GET','HEAD') or '/api/' in request.path or request.path.startswith('/_identity/'):
                    return web.json_response({'error':'Sign in required','login':'/auth/login'},status=401,headers={'Cache-Control':'no-store'})
                raise web.HTTPFound('/auth/login?'+urlencode({'return_to':str(request.rel_url)}))
            if request.method not in ('GET','HEAD','OPTIONS'):
                if request.headers.get('Origin')!=self.config.origin or not secrets.compare_digest(request.headers.get('X-CSRF-Token',''),request['session']['csrf']):
                    raise web.HTTPForbidden(text='Invalid origin or CSRF token')
        try:
            result=await handler(request)
        except web.HTTPException as response:
            result=response
        result.headers['Cache-Control']='no-store'
        result.headers['X-Content-Type-Options']='nosniff'
        result.headers['Referrer-Policy']='same-origin'
        result.headers['Content-Security-Policy']="frame-ancestors 'none'; base-uri 'self'"
        return result

    def destination(self, value):
        parsed=urlsplit(value)
        decoded=unquote(value)
        if parsed.scheme or parsed.netloc or not value.startswith('/') or decoded.startswith('//') or '\\' in decoded or any(ord(c)<32 for c in decoded) or parsed.path.startswith(('/auth/','/_identity/')):
            raise web.HTTPBadRequest(text='Invalid return destination')
        if any(parsed.path+'/'==app['path'] for app in self.config.apps.values()):
            return parsed.path+'/'+(('?'+parsed.query) if parsed.query else '')
        if not any(parsed.path.startswith(app['path']) for app in self.config.apps.values()):
            raise web.HTTPBadRequest(text='Return destination is not a registered app')
        return value

    async def login(self, request):
        default_path=next(iter(self.config.apps.values()))['path']
        destination=self.destination(request.query.get('return_to',default_path))
        if request['session']: return web.HTTPFound(destination)
        try: state=self.store.begin(destination,self.clock())
        except RuntimeError: raise web.HTTPTooManyRequests(text='Login capacity reached; try again later')
        response=web.HTTPFound('https://discord.com/oauth2/authorize?'+urlencode({'client_id':os.environ['SSO_DISCORD_CLIENT_ID'],'redirect_uri':self.config.origin+'/auth/callback','response_type':'code','scope':'identify','state':state}))
        response.set_cookie(STATE,state,secure=True,httponly=True,samesite='Lax',path='/',max_age=600)
        return response

    async def discord_identity(self, code):
        # A separate decompressing client avoids interpreting compressed provider JSON as text.
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as client:
            async with client.post('https://discord.com/api/oauth2/token',data={'client_id':os.environ['SSO_DISCORD_CLIENT_ID'],'client_secret':os.environ['SSO_DISCORD_CLIENT_SECRET'],'grant_type':'authorization_code','code':code,'redirect_uri':self.config.origin+'/auth/callback'}) as response:
                if response.status!=200: raise web.HTTPUnauthorized(text='Discord login failed')
                token=(await response.json())['access_token']
            async with client.get('https://discord.com/api/v10/users/@me',headers={'Authorization':'Bearer '+token}) as response:
                if response.status!=200: raise web.HTTPUnauthorized(text='Discord identity unavailable')
                return str((await response.json())['id'])

    async def callback(self, request):
        state=request.query.get('state','')
        if not state or not secrets.compare_digest(state,request.cookies.get(STATE,'')):
            raise web.HTTPForbidden(text='OAuth browser binding failed')
        destination=self.store.consume(state,self.clock())
        if destination is None: raise web.HTTPForbidden(text='OAuth state expired or used')
        if not request.query.get('code'): raise web.HTTPBadRequest(text='Login was not completed')
        try: user=await self.exchange(request.query['code'])
        except (aiohttp.ClientError,TimeoutError,KeyError,ValueError):
            raise web.HTTPServiceUnavailable(text='Discord login temporarily unavailable') from None
        if not user.isdigit(): raise web.HTTPUnauthorized(text='Invalid Discord identity')
        token=self.store.issue(user,self.clock(),self.config.session_seconds,request.cookies.get(COOKIE,''))
        response=web.HTTPFound(self.destination(destination))
        response.set_cookie(COOKIE,token,secure=True,httponly=True,samesite='Lax',path='/',max_age=self.config.session_seconds)
        response.del_cookie(STATE,path='/',secure=True,httponly=True,samesite='Lax')
        return response

    async def logout(self, request):
        self.store.revoke(request.cookies.get(COOKIE,''))
        response=web.json_response({'logged_out':True})
        response.del_cookie(COOKIE,path='/',secure=True,httponly=True,samesite='Lax')
        return response

    async def discord_roles(self, user):
        active=[(alias,m) for alias,m in self.config.roles.items() if any(m.values())]
        if not active:
            return set()
        if len(self.bot_token)<32:
            raise web.HTTPServiceUnavailable(text='Discord role verification is not configured')
        url=self.config.bot_url.rstrip('/')+'/rpc/membership'
        granted=set()
        for guild_alias,mapping in active:
            try:
                async with self.http.post(url,json={'guild':guild_alias,'user':user},headers={'Authorization':'Bearer '+self.bot_token}) as response:
                    if response.status!=200:
                        raise web.HTTPServiceUnavailable(text='Discord role verification unavailable')
                    fact=(await response.json())['result']
            except (aiohttp.ClientError,TimeoutError,KeyError,TypeError,ValueError):
                raise web.HTTPServiceUnavailable(text='Discord role verification unavailable') from None
            if fact.get('status')=='unknown':
                raise web.HTTPServiceUnavailable(text='Discord membership cannot be verified')
            if fact.get('status')=='member':
                role_ids={int(r) for r in fact.get('role_ids',())}
                granted.update(scope for scope,role_id in mapping.items() if role_id and role_id in role_ids)
        return granted

    async def identity(self, request):
        s=request['session']
        scopes=sorted(await self.resolve_roles(s['user']))
        return web.json_response({'user':s['user'],'csrf':s['csrf'],'expires':s['expires'],'scopes':scopes})

    def _match_app(self, req_path):
        matches=[(name,app) for name,app in self.config.apps.items() if req_path.startswith(app['path'])]
        if not matches: return None,None,None
        name,app=max(matches,key=lambda item:len(item[1]['path']))
        return name,app,'/'+req_path[len(app['path']):]

    def _is_public(self, request):
        if request.method not in ('GET','HEAD'): return False
        _,app,subpath=self._match_app(request.path)
        if not app: return False
        return any(subpath.startswith(prefix) for prefix in app.get('public_prefixes',()))

    async def proxy(self, request):
        if request.path.startswith(('/auth/','/_identity/')): raise web.HTTPNotFound()
        for app in self.config.apps.values():
            if request.path+'/'==app['path']:
                raise web.HTTPFound(app['path'])
        name,app,path=self._match_app(request.path)
        if not app: raise web.HTTPNotFound()
        is_public=self._is_public(request)
        if is_public or (path.startswith('/assets/') and not app.get('required_scopes')):
            scopes=[]
        else:
            scopes=sorted(await self.resolve_roles(request['session']['user']))
            required=app.get('required_scopes')
            if required and not (set(scopes)&set(required)):
                raise web.HTTPForbidden(text='Insufficient permissions for this application')
        from yarl import URL
        url=URL(app['upstream']).with_path(path).with_query(request.query)
        # Allowlist, never forward user credentials, cookies or asserted identity.
        allowed={'accept','accept-language','content-type','x-csrf-token','idempotency-key','if-none-match'}
        headers={k:v for k,v in request.headers.items() if k.lower() in allowed}
        headers.update({'X-SGL-Proxy-Token':self.tokens[name],'X-SGL-Origin':self.config.origin,'X-SGL-Scopes':','.join(scopes),'Origin':self.config.origin})
        if request.get('session'):
            headers.update({'X-SGL-User':request['session']['user'],'X-SGL-CSRF':request['session']['csrf']})
        try:
            async with self.http.request(request.method,url,headers=headers,data=await request.read(),allow_redirects=False) as upstream:
                chunks=[]; size=0
                async for chunk in upstream.content.iter_chunked(65536):
                    size+=len(chunk)
                    if size>16*1024*1024: raise web.HTTPBadGateway(text='Upstream response too large')
                    chunks.append(chunk)
                data=b''.join(chunks)
                response_headers={k:v for k,v in upstream.headers.items() if k.lower() in ('content-type','content-encoding','etag','last-modified','content-disposition')}
                location=upstream.headers.get('Location')
                if location:
                    # Apps redirect only within their own registered mount.
                    target=urlsplit(location)
                    if target.scheme or target.netloc or not location.startswith('/') or location.startswith('//'):
                        raise web.HTTPBadGateway(text='Invalid upstream redirect')
                    response_headers['Location']=app['path'].rstrip('/')+location
                return web.Response(status=upstream.status,body=data,headers=response_headers)
        except (aiohttp.ClientError,TimeoutError):
            raise web.HTTPServiceUnavailable(text='Application temporarily unavailable') from None
