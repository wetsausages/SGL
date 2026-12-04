from __future__ import annotations
import json
import os
import secrets
import time
from pathlib import Path
import discord
from aiohttp import web


def load_config(path=None):
    if path is not None:
        resolved=Path(path)
    elif os.environ.get('DISCORD_INTEGRATION_CONFIG'):
        resolved=Path(os.environ['DISCORD_INTEGRATION_CONFIG'])
    elif Path('config/discord_integration.json').exists():
        resolved=Path('config/discord_integration.json')
    else:
        resolved=Path(__file__).resolve().parents[2]/'config'/'discord_integration.json'
    cfg=json.loads(resolved.read_text(encoding='utf-8-sig')) if resolved.exists() else {}
    ids=cfg.get('guilds',{})
    if not ids.get('main') or not ids.get('staff') or ids['main']==ids['staff']:
        raise ValueError('Configure distinct main and staff guild IDs')
    if any(type(v) is not int or v <= 0 for v in ids.values()):
        raise ValueError('Guild IDs must be positive integers')
    return cfg

class IntegrationAPI:
    def __init__(self, bot, config):
        self.bot,self.config=bot,config
        self.credentials={}
        for name,client in config['clients'].items():
            if client['token_env'] == 'DISCORD_TOKEN':
                raise ValueError('DISCORD_TOKEN is only for the Discord connection, not integration API access')
            token=os.environ.get(client['token_env'],'')
            if len(token)<32: raise ValueError(f"Configure {client['token_env']} with a random service credential")
            if token == os.environ.get('DISCORD_TOKEN'):
                raise ValueError('Integration API credentials must not reuse the Discord bot token')
            if token in self.credentials: raise ValueError('Each service needs its own credential')
            if not set(client['guilds']) <= set(config['guilds']): raise ValueError('Unknown client guild scope')
            self.credentials[token]=client
        self.app=web.Application(client_max_size=8192)
        self.app.router.add_post('/rpc/{method}',self.dispatch)

    async def dispatch(self, request):
        auth=request.headers.get('Authorization','')
        client=next((v for k,v in self.credentials.items() if secrets.compare_digest(auth,'Bearer '+k)),None)
        if client is None: return web.json_response({'error':'Unauthorized'},status=403)
        try:
            data=await request.json()
            method=request.match_info['method']
            if method=='health':
                return web.json_response({'result':{'connected':self.bot.is_ready(),'guilds':{alias:self.bot.get_guild(self.config['guilds'][alias]) is not None for alias in client['guilds']}}})
            alias=data['guild']
            if alias not in client['guilds']: raise web.HTTPForbidden(text='Guild not authorized for this service')
            guild=self.bot.get_guild(self.config['guilds'][alias])
            if method=='membership':
                user=str(data['user'])
                if not user.isdigit(): raise ValueError('Invalid user ID')
                result=await self.membership(guild,user)
            elif method=='members':
                if guild is None or getattr(guild, 'unavailable', False) or not self.bot.is_ready():
                    raise web.HTTPServiceUnavailable(text='Guild unavailable')
                users=data['users']
                if not isinstance(users,list) or len(users)>100: raise ValueError('Invalid users list')
                result=await self.members(guild,[str(u) for u in users])
            elif method=='emojis':
                if guild is None or getattr(guild, 'unavailable', False) or not self.bot.is_ready():
                    raise web.HTTPServiceUnavailable(text='Guild unavailable')
                result=[{'id':str(e.id),'name':e.name,'animated':bool(e.animated),'tag':f'<{"a" if e.animated else ""}:{e.name}:{e.id}>','url':str(e.url)} for e in getattr(guild,'emojis',()) if getattr(e,'available',True)]
            elif method in ('voice_channels', 'text_channels'):
                if guild is None or getattr(guild, 'unavailable', False) or not self.bot.is_ready():
                    raise web.HTTPServiceUnavailable(text='Guild unavailable')
                want_voice = method == 'voice_channels'
                attr = 'voice_channels' if want_voice else 'text_channels'
                kind = discord.VoiceChannel if want_voice else discord.TextChannel
                cached = getattr(guild, attr, None)
                if isinstance(cached, list) and cached:
                    categories = {c.id: c.name for c in getattr(guild, 'categories', ())}
                    items = cached
                else:
                    try:
                        channels = await guild.fetch_channels()
                        categories = {c.id: c.name for c in channels if isinstance(c, discord.CategoryChannel)}
                        items = [c for c in channels if isinstance(c, kind)]
                    except discord.InvalidData:
                        categories = {c.id: c.name for c in getattr(guild, 'categories', ())}
                        items = list(getattr(guild, attr, ()))
                result = [{'id': str(c.id), 'name': c.name, 'category_id': str(c.category_id) if c.category_id else None, 'category': categories.get(c.category_id), 'position': c.position} for c in items if guild.me and c.permissions_for(guild.me).view_channel]
            else: raise web.HTTPNotFound(text='Unknown integration operation')
            return web.json_response({'result':result})
        except web.HTTPException as error:
            return web.json_response({'error':error.text},status=error.status)
        except (KeyError,ValueError,TypeError):
            return web.json_response({'error':'Invalid parameters'},status=400)
        except discord.HTTPException:
            return web.json_response({'error':'Discord lookup unavailable'},status=503)

    async def membership(self, guild, user):
        result={'user':user,'guild_id':str(guild.id) if guild else None,'status':'unknown','role_ids':[],'checked_at':time.time()}
        if guild is None or getattr(guild, 'unavailable', False) or not self.bot.is_ready(): return result
        member = guild.get_member(int(user)) if getattr(getattr(self.bot, 'intents', None), 'members', False) and hasattr(guild, 'get_member') else None
        if member is None:
            try: member=await guild.fetch_member(int(user))
            except discord.NotFound:
                result['status']='absent'
                return result
            except discord.HTTPException:
                return result
        result.update(status='member',role_ids=[str(role.id) for role in member.roles])
        return result

    async def members(self, guild, users):
        out={}
        for user in dict.fromkeys(users):
            if not user.isdigit(): raise ValueError('Invalid user ID')
            uid_int=int(user)
            person=guild.get_member(uid_int) if getattr(getattr(self.bot,'intents',None),'members',False) and hasattr(guild,'get_member') else None
            if person is None:
                try: person=await guild.fetch_member(uid_int)
                except (discord.NotFound,discord.HTTPException): person=None
            if person is None and hasattr(self.bot,'get_user'):
                person=self.bot.get_user(uid_int)
            if person is None and hasattr(self.bot,'fetch_user'):
                try: person=await self.bot.fetch_user(uid_int)
                except (discord.NotFound,discord.HTTPException): person=None
            if person is not None:
                avatar=getattr(getattr(person,'display_avatar',None),'url',None)
                out[user]={'id':user,'name':getattr(person,'display_name',None) or getattr(person,'name',None) or user,'avatar':str(avatar) if avatar else None}
        return out

class IntegrationModule:
    name='integration'
    def __init__(self): self.runner=None

    async def start(self, bot, config):
        if self.runner is not None:
            return
        runner = web.AppRunner(IntegrationAPI(bot, config).app)
        await runner.setup()
        try:
            await web.TCPSite(runner, config.get('host', '127.0.0.1'), config.get('port', 8083)).start()
        except BaseException:
            await runner.cleanup()
            raise
        self.runner = runner

    async def stop(self):
        if self.runner is not None:
            await self.runner.cleanup()
            self.runner = None

    def register(self, context):
        config=load_config()
        IntegrationAPI(context.bot,config)  # Validate credentials before connecting.
        async def ready(ctx):
            await self.start(context.bot, config)
            for alias, guild_id in config['guilds'].items():
                guild = context.bot.get_guild(guild_id)
                if guild is None or guild.unavailable:
                    ctx.logger.warning('%s guild (%s) is unavailable; check invitation and configuration', alias, guild_id)
                else:
                    ctx.logger.info('%s guild connected: %s (%s)', alias, guild.name, guild_id)
        async def shutdown(ctx):
            await self.stop()
        context.modules.add_ready_hook(self.name,ready)
        context.modules.add_shutdown_hook(self.name,shutdown)
