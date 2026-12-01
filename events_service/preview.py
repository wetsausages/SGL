"""Explicit loopback-only UI sandbox. Never imported by the production entry point."""
from __future__ import annotations
import argparse
from contextlib import suppress
import asyncio
import logging
import secrets
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from aiohttp import web
from events_service.config import EventsConfig
from events_service.database import Database
from events_service.repository import EventRepository
from events_service.service import EventService, Actor
from events_service.web import EventsWeb


class PreviewWeb(EventsWeb):
    def __init__(self, service):
        self.preview_csrf = secrets.token_urlsafe(32)
        super().__init__(service)
        self.app.router.add_post('/auth/logout', self.logout)
        self.app.router.add_get('/auth/login', self.login)

    @web.middleware
    async def session(self, request, handler):
        if request.host != self.config.origin.removeprefix('http://'):
            raise web.HTTPForbidden(text='Preview only accepts its loopback hostname')
        if request.method != 'GET' and (request.headers.get('Origin') != self.config.origin or not secrets.compare_digest(request.headers.get('X-CSRF-Token', ''), self.preview_csrf)):
            raise web.HTTPForbidden(text='Preview origin/CSRF check failed')
        request['actor'] = Actor('preview-lead', 'web')
        request['session'] = {'csrf': self.preview_csrf}
        if request.path.startswith(('/api/', '/admin/')):
            await self.authorize_path(request['actor'], request.path)
        return await handler(request)

    async def identity(self, request):
        return web.json_response({'user':'preview-lead','csrf':self.preview_csrf,'roles':['member','staff','lead','admin'],'preview':True})

    async def login(self, request):
        return web.HTTPFound('/')

    async def logout(self, request):
        return web.json_response({'logged_out':True})


async def build_preview(port):
    temp = tempfile.TemporaryDirectory(prefix='sgl-events-preview-')
    db = Database(Path(temp.name)/'preview.sqlite3',logging.getLogger('preview'))
    await db.open()
    repo = EventRepository(db)
    await repo.migrate()
    async def authority(user, surface):
        return {'member', 'event_staff', 'event_lead', 'admin'}
    config = EventsConfig(origin=f'http://127.0.0.1:{port}')
    service = EventService(repo, config, authority)
    actor=Actor('preview-lead','web')
    def settings(name, days=2, minimum=0, recurrence='none'):
        return {'name':name,'description':'Community Splitgate matches, hosted by the SGL team. Everyone is welcome.','zone':'UTC','local_start':(datetime.now()+timedelta(days=days)).strftime('%Y-%m-%dT19:00'),'duration':7200,'recurrence':recurrence,'lists':[{'id':'host','name':'Lobby hosts','audience':'staff','minimum':minimum},{'id':'players','name':'Interested','audience':'public'}],'native_list':'players','reminders':[3600],'voice_channel':'123456789012345678'}
    await service.create(actor,settings('Friday Night Splitgate',2,2,'weekly'),'seed-weekly')
    await service.create(actor,settings('Community custom games',4),'seed-custom')
    live=await service.create(actor,settings('Open lobby warmup',1),'seed-live')
    await service.command(actor,live['id'],'start',{},live['revision'],'seed-start')
    archived=await service.create(actor,settings('Arena practice night',1),'seed-old')
    archived=await service.command(actor,archived['id'],'start',{},archived['revision'],'seed-old-start')
    await service.command(actor,archived['id'],'end',{},archived['revision'],'seed-old-end')
    await service.templates(actor,'create',{'name':'Weekly hosted session','description':'Two hosts, open player interest, weekly schedule.','config':settings('Weekly community session',2,2,'weekly')})
    await db.execute("UPDATE events_work SET status='uncertain',error='Preview example: response lost after sending' WHERE key=(SELECT key FROM events_work LIMIT 1)")
    server=PreviewWeb(service)
    task = None
    async def start(app):
        nonlocal task
        async def scheduler():
            while True:
                await asyncio.sleep(5)
                await service.tick()
        task = asyncio.create_task(scheduler(), name='preview-scheduler')
    async def cleanup(app):
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        await db.close()
        temp.cleanup()
    server.app.on_startup.append(start)
    server.app.on_cleanup.append(cleanup)
    return server.app


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port',type=int,default=8090)
    args=parser.parse_args()
    web.run_app(build_preview(args.port),host='127.0.0.1',port=args.port)

if __name__=='__main__':
    main()
