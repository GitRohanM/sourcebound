"""Single-worker local server with a Psycopg-compatible loop on Windows."""

import asyncio
import os

import uvicorn

if __name__ == "__main__":
    config = uvicorn.Config(
        "apps.api.main:app",
        host="127.0.0.1",
        port=int(os.getenv("PORT", "8000")),
        workers=1,
        log_level="info",
    )
    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        runner.run(uvicorn.Server(config).serve())
