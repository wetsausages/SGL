"""Authenticated process-to-process transport; never expose on the public proxy."""
from __future__ import annotations

import os
import secrets
import aiohttp
from aiohttp import web
from events_service.models import EventError, Conflict, Forbidden


def internal_token():
    token = os.environ.get('EVENTS_INTERNAL_TOKEN', '')
    if len(token) < 32:
        raise RuntimeError('EVENTS_INTERNAL_TOKEN must be a shared random secret of at least 32 characters')
    return token


class RPCClient:
    def __init__(self, url, token):
        self.url, self.token = url.rstrip('/'), token
        self.http = None

    async def call(self, method, **params):
        if self.http is None:
            self.http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30))
        try:
            async with self.http.post(self.url + '/rpc/' + method, json=params, headers={'Authorization': 'Bearer ' + self.token}) as response:
                result = await response.json()
                if response.status != 200:
                    error = {403: Forbidden, 409: Conflict}.get(response.status, EventError)
                    raise error(result.get('error', 'Internal service unavailable'))
                return result['result']
        except (aiohttp.ClientError, TimeoutError):
            raise Forbidden('Events process connection unavailable; try again') from None

    async def close(self):
        if self.http:
            await self.http.close()
            self.http = None


class RPCServer:
    def __init__(self, handlers, token, host, port):
        self.handlers, self.token = handlers, token
        self.host, self.port = host, port
        self.runner = None
        self.app = web.Application(client_max_size=1024 * 1024)
        self.app.router.add_post('/rpc/{method}', self.dispatch)

    async def dispatch(self, request):
        if not secrets.compare_digest(request.headers.get('Authorization', ''), 'Bearer ' + self.token):
            return web.json_response({'error': 'Unauthorized'}, status=403)
        handler = self.handlers.get(request.match_info['method'])
        if handler is None:
            return web.json_response({'error': 'Unknown operation'}, status=404)
        try:
            result = await handler(**await request.json())
            return web.json_response({'result': result})
        except EventError as error:
            return web.json_response({'error': str(error)}, status=error.status)
        except (ValueError, TypeError, KeyError):
            return web.json_response({'error': 'Invalid operation parameters'}, status=400)

    async def start(self):
        if self.runner:
            return
        self.runner = web.AppRunner(self.app)
        await self.runner.setup()
        try:
            await web.TCPSite(self.runner, self.host, self.port).start()
        except BaseException:
            await self.close()
            raise

    async def close(self):
        if self.runner:
            await self.runner.cleanup()
            self.runner = None
