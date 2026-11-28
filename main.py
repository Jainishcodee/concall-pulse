"""One-command entrypoint to launch the real-time concall watcher, UI, and WebSocket feed."""

import logging

import uvicorn

from src.config import settings


def main() -> None:
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
    )
    uvicorn.run(
        "src.serve.app:app",
        host=settings.host,
        port=settings.port,
        reload=False,
    )


if __name__ == "__main__":
    main()
