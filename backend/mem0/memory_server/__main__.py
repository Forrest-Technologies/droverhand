import asyncio
import logging
import os
import sys

import uvicorn

from memory_server.app import Service
from memory_server.engine import Engine
from memory_server.models import Models
from memory_server.settings import SettingError, Settings
from memory_server.store import Store


async def serve(settings: Settings) -> None:
    async with Store.open(
        host=settings.host,
        port=settings.port,
        database=settings.database,
        user=settings.user,
        password=settings.password,
    ) as store:
        engine = Engine(store, Models(settings.models_url, settings.models_key))
        await uvicorn.Server(
            uvicorn.Config(
                Service(store, engine, settings.api_key).app(),
                host=settings.bind,
                port=settings.listen,
                http="h11",
                ws="none",
                proxy_headers=False,
                access_log=False,
                server_header=False,
                log_config=None,
                limit_concurrency=100,
                timeout_graceful_shutdown=5,
            )
        ).serve()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stderr)
    try:
        settings = Settings.load(os.environ)
    except SettingError as error:
        sys.stderr.write(f"{error}\n")
        return 1
    try:
        asyncio.run(serve(settings))
    except Exception as error:  # noqa: BLE001 - its text could hold the address or the password.
        sys.stderr.write(f"The memory server stopped ({type(error).__name__}).\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
