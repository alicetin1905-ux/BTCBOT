"""Entry point: `python -m dbpro.main` starts the API server with the live paper bot."""
from __future__ import annotations

import uvicorn

from .api.server import create_app
from .config import RuntimeSettings, load_strategy_config
from .logging_setup import setup_logging


def main() -> None:
    settings = RuntimeSettings()
    setup_logging(settings.log_level)
    app = create_app(load_strategy_config(), settings)
    # uvicorn installs SIGINT/SIGTERM handlers; FastAPI's lifespan then stops the bot gracefully.
    uvicorn.run(app, host=settings.api_host, port=settings.api_port, log_config=None, timeout_graceful_shutdown=15)


if __name__ == "__main__":
    main()
