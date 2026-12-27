"""Run with python -m apps.api. No network access at import time."""

import asyncio
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from time import monotonic
from typing import Annotated
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.sse import EventSourceResponse
from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout

from .contracts import Documents, Event, Health, Query
from .database import Scope, Store
from .providers import Fixture, Live, Settings
from .starters import PUBLIC
from .workflow import Workflow

MAX_BYTES = 16384


class RequestLimit:
    """Reject large requests before JSON decoding, including chunked bodies."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST":
            return await self.app(scope, receive, send)
        body = bytearray()
        while True:
            part = await receive()
            if part["type"] == "http.disconnect":
                return
            body.extend(part["body"])
            if len(body) > MAX_BYTES:
                return await JSONResponse({"detail": "Request too large"}, status_code=413)(
                    scope, receive, send
                )
            if not part.get("more_body"):
                break
        consumed = False

        async def limited():
            nonlocal consumed
            if consumed:
                return await receive()
            consumed = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        await self.app(scope, limited, send)


def create_app(settings=None, *, store=None, model_factory=None):
    config = settings or Settings()
    if config.public and (config.gemini_free_verified or config.groq_free_verified):
        raise ValueError("Public hosting currently permits the starter fixture only")

    @asynccontextmanager
    async def lifespan(app):
        database = store
        if database is None and config.database_url:
            database = Store(config.database_url.get_secret_value())
            await database.pool.open()
        app.state.store = database
        try:
            yield
        finally:
            if database is not None and store is None:
                await database.pool.close()

    api = FastAPI(title="Sourcebound", version="1.0.0", lifespan=lifespan)
    api.add_middleware(RequestLimit)
    api.add_middleware(
        CORSMiddleware,
        allow_origins=config.origins,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
        expose_headers=["X-Request-ID"],
    )
    slots = asyncio.Semaphore(3)
    started = deque()

    @api.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return JSONResponse(status_code=422, content={"detail": "Invalid request"})

    @api.get("/health")
    async def health() -> Health:
        return Health(status="ok")

    async def catalog():
        if api.state.store is None:
            raise HTTPException(503, "Corpus unavailable")
        try:
            async with asyncio.timeout(3):
                return await api.state.store.catalog()
        except (TimeoutError, DatabaseError, PoolTimeout, RuntimeError, ValueError):
            raise HTTPException(503, "Corpus unavailable") from None

    @api.get("/ready", responses={503: {"model": Health}})
    async def ready(response: Response) -> Health:
        try:
            await catalog()
        except HTTPException:
            response.status_code = 503
            return Health(status="unavailable")
        return Health(status="ready")

    @api.get("/api/v1/documents")
    async def documents() -> Documents:
        docs, _ = await catalog()
        return docs

    async def resolve(query: Query, request: Request, response: Response):
        origin = request.headers.get("origin")
        if (config.public or origin is not None) and origin not in config.origins:
            raise HTTPException(403, "Origin not allowed")
        if config.public and (
            query.question not in PUBLIC
            or any(turn.question not in PUBLIC for turn in query.history)
        ):
            raise HTTPException(403, "Public demo accepts only starter questions")
        now = monotonic()
        # Single worker. Keep at most 60 short-lived process-local keys, never raw addresses.
        visitor = hash(request.client.host if request.client else "")
        while started and started[0][0] <= now - 60:
            started.popleft()
        if (
            slots.locked()
            or len(started) >= 60
            or sum(owner == visitor for _, owner in started) >= config.visitor_requests
        ):
            raise HTTPException(429, "Request limit reached")
        started.append((now, visitor))
        async with slots:
            docs, encoder = await catalog()
            if query.expected_revision != docs.revision:
                raise HTTPException(409, "Revision changed. Refresh the document list.")
            available = {d.id for d in docs.documents}
            pages = available if query.document_ids is None else set(query.document_ids)
            if not pages <= available:
                raise HTTPException(422, "Unknown document ID")
            scope = Scope(docs.revision, tuple(sorted(pages)), encoder)
            request_id = uuid4().hex
            response.headers["X-Request-ID"] = request_id
            yield query, scope, request_id

    @api.post(
        "/api/v1/query/stream",
        response_class=EventSourceResponse,
        responses={409: {"description": "Stale revision"}, 429: {"description": "Request limit"}},
    )
    async def stream(resolved: Annotated[tuple, Depends(resolve)]) -> AsyncIterator[Event]:
        database = api.state.store
        if model_factory:
            model = model_factory()
        elif config.gemini_free_verified:
            model = Live(config, database)
        else:
            model = Fixture()
        workflow = Workflow(database, model, corrective=config.corrective, timeout=config.timeout)
        async for item in workflow.events(*resolved):
            yield item

    return api


app = create_app()
