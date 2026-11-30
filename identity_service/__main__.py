import os
from pathlib import Path
from aiohttp import web
from identity_service.config import IdentityConfig
from identity_service.server import IdentityServer

def _load_dotenv():
    path = Path(__file__).resolve().parent / '.env'
    if not path.exists():
        return
    for raw in path.read_text(encoding='utf-8').splitlines():
        line = raw.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        k, v = line.split('=', 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

def _resolve_config():
    explicit = os.environ.get('SSO_CONFIG')
    if explicit:
        return explicit
    return str(Path(__file__).resolve().parent / 'config.json')

def main():
    _load_dotenv()
    config=IdentityConfig.load(_resolve_config())
    for key in ('SSO_DISCORD_CLIENT_ID','SSO_DISCORD_CLIENT_SECRET'):
        if not os.environ.get(key): raise RuntimeError(f'{key} is required')
    server=IdentityServer(config)
    # Access logs would include OAuth callback codes and state: disable them.
    web.run_app(server.app,host=config.host,port=config.port,access_log=None)

if __name__=='__main__': main()
