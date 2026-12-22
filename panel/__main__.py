from __future__ import annotations

import logging
import sys

from aiohttp import web

from .app import create_app
from .settings import Settings


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="[panel] %(levelname)s %(message)s", stream=sys.stdout)
    try:
        settings = Settings.from_env()
        app = create_app(settings)
    except ValueError as exc:
        sys.exit(f"Invalid configuration: {exc}")
    except PermissionError as exc:
        sys.exit(
            f"Cannot write to {exc.filename}. The container runs as uid 1000, so a bind-mounted "
            "folder must belong to it: sudo chown -R 1000:1000 <folder>"
        )
    logging.info("Admin panel listening on port %d", settings.listen_port)
    # aiohttp stops the application, and with it the game, on SIGTERM and SIGINT.
    web.run_app(app, host=settings.listen_host, port=settings.listen_port, print=None, access_log=None,
                shutdown_timeout=5)


if __name__ == "__main__":
    main()
