from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

from assets_service.config import AssetsConfig, resolve_config_path
from assets_service.database import AssetsDatabase
from assets_service.web import AssetsWeb


def _load_dotenv():
    path = Path(__file__).resolve().parent / '.env'
    if not path.exists():
        return
    for raw in path.read_text(encoding='utf-8-sig').splitlines():
        line = raw.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        k, v = line.split('=', 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


async def run():
    _load_dotenv()
    logging.basicConfig(level=logging.INFO)
    config = AssetsConfig.load(resolve_config_path('ASSETS_CONFIG'))
    db = AssetsDatabase(Path(config.database))
    db.open()
    server = AssetsWeb(db, config)
    try:
        await server.start()
        logging.info('Assets service listening on http://%s:%s', config.host, config.port)
        while True:
            await asyncio.sleep(3600)
    finally:
        await server.close()
        db.close()


if __name__ == '__main__':
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
