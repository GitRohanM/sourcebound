"""Single-worker local server with a Psycopg-compatible loop on Windows."""

import asyncio
import logging
import os

import uvicorn

if __name__ == "__main__":
    config = uvicorn.Config(
        "apps.api.main:app",
        host=os.getenv("SOURCEBOUND_BIND", "127.0.0.1"),
        port=int(os.getenv("PORT", "8000")),
        workers=1,
        log_level="info",
        access_log=False,
        forwarded_allow_ips=os.getenv("SOURCEBOUND_TRUSTED_PROXIES", ""),
    )
    # Keep per-request telemetry machine readable without Uvicorn's human prefix.
    telemetry = logging.getLogger("uvicorn.error.sourcebound")
    telemetry.handlers = [logging.StreamHandler()]
    telemetry.propagate = False
    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        runner.run(uvicorn.Server(config).serve())
