from __future__ import annotations

import os

import uvicorn

from app.core.config import get_settings


def main() -> None:
    settings = get_settings()
    port = int(os.getenv("PORT", settings.port))
    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=port,
        reload=not settings.is_production,
        log_level=settings.log_level.lower(),
        access_log=False,
    )


if __name__ == "__main__":
    main()
