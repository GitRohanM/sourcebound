"""Run with python -m apps.api. No network access at import time."""

import asyncio
import hashlib
import re
import secrets
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.util import find_spec
from time import monotonic
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.sse import EventSourceResponse
from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout

from retrieval.indexes import INDEXES

from .contracts import Allowance, Documents, Event, Feedback, Health, Query
from .database import Scope, Store
from .providers import Fixture, Live, Settings
from .starters import PUBLIC
from .workflow import Workflow

MAX_BYTES = 16384
bearer = HTTPBearer(auto_error=False)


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
    pilot = config.gemini_free_verified
    if config.beta and (
        not pilot
        or config.pilot_token
        or config.groq_free_verified
        or config.corrective
        or config.daily_calls > 12
        or config.daily_tokens > 150_000
    ):
        raise ValueError(
            "Beta requires individual codes, Gemini only, no second search and the pilot budget"
        )
    if config.grade_retry and not config.beta:
        raise ValueError("A second grade needs the calls that only the beta sets aside")
    if pilot:
        token = config.pilot_token.get_secret_value() if config.pilot_token else ""
        if not config.beta and not (
            32 <= len(token) <= 256 and token.isascii() and token.isprintable() and " " not in token
        ):
            raise ValueError("Live questions require a private 32–256 character pilot token")
        if not (
            config.origins and config.gemini_key and config.daily_calls and config.daily_tokens
        ):
            raise ValueError("Configure the pilot origins, Gemini key and positive daily budgets")
        if config.groq_free_verified and not config.groq_key:
            raise ValueError("Opting into fallback requires a Groq key")
        if config.pilot_token and config.pilot_token in (config.gemini_key, config.groq_key):
            raise ValueError("The invitation code must be independent of provider keys")
        if (
            not find_spec("google")
            or not find_spec("google.genai")
            or (config.groq_free_verified and not find_spec("groq"))
        ):
            raise ValueError("Install the live provider dependencies for a pilot")
    elif config.pilot_token or config.groq_free_verified:
        raise ValueError("Confirm Gemini eligibility before enabling a pilot")

    @asynccontextmanager
    async def lifespan(app):
        database = store
        if database is None and config.database_url:
            database = Store(
                config.database_url.get_secret_value(),
                revision=INDEXES[config.live_encoder] if pilot else None,
            )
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
        allow_headers=["Content-Type", "Authorization"],
        expose_headers=["X-Request-ID", "X-Sourcebound-Access", "X-Sourcebound-Feedback"],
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
                docs, encoder = await api.state.store.catalog()
                if pilot and (encoder != config.live_encoder or docs.revision != INDEXES[encoder]):
                    raise HTTPException(503, "Pilot index unavailable")
                return docs, encoder
        except (TimeoutError, DatabaseError, PoolTimeout, RuntimeError, ValueError):
            raise HTTPException(503, "Corpus unavailable") from None

    @api.get("/ready", responses={503: {"model": Health}})
    async def ready(response: Response) -> Health:
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Sourcebound-Access"] = "pilot" if pilot else "fixture"
        try:
            docs, _ = await catalog()
            if pilot:
                response.headers["X-Sourcebound-Pinned-Revision"] = docs.revision
            if config.beta:
                # Fail readiness on a missing beta migration before accepting traffic.
                await api.state.store.tester("")
                await api.state.store.check_holds()
                response.headers["X-Sourcebound-Feedback"] = "enabled"
        except (HTTPException, DatabaseError, PoolTimeout, TimeoutError):
            response.status_code = 503
            return Health(status="unavailable")
        return Health(status="ready")

    @api.get("/api/v1/documents")
    async def documents() -> Documents:
        docs, _ = await catalog()
        return docs

    async def authorize(
        request: Request,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ):
        origin = request.headers.get("origin")
        if (pilot or config.public or origin is not None) and origin not in config.origins:
            raise HTTPException(403, "Origin not allowed")
        if not pilot:
            return None
        code = credentials.credentials if credentials else ""
        if config.beta:
            if re.fullmatch(r"[A-Za-z0-9_-]{43}", code):
                if api.state.store is None:
                    raise HTTPException(503, "Invitations unavailable")
                try:
                    tester = await api.state.store.tester(hashlib.sha256(code.encode()).hexdigest())
                except (DatabaseError, PoolTimeout, TimeoutError):
                    raise HTTPException(503, "Invitations unavailable") from None
                if tester is not None:
                    return tester
        elif secrets.compare_digest(code.encode(), token.encode()):
            return None
        raise HTTPException(401, "Pilot access required", headers={"WWW-Authenticate": "Bearer"})

    @api.get(
        "/api/v1/allowance", description="Current invitation only. Never reserves a model call."
    )
    async def allowance(
        response: Response, tester: Annotated[UUID | None, Depends(authorize)]
    ) -> Allowance:
        if not config.beta or tester is None:
            raise HTTPException(404, "Allowance unavailable")
        try:
            row = await api.state.store.allowance(tester, config.daily_calls, config.daily_tokens)
        except (DatabaseError, PoolTimeout, TimeoutError):
            raise HTTPException(503, "Allowance unavailable") from None
        if row is None:
            raise HTTPException(401, "Active invitation required")
        response.headers["Cache-Control"] = "private, no-store"
        return Allowance.model_validate(row)

    @api.post(
        "/api/v1/feedback",
        status_code=204,
        description="Save or replace the current tester’s rating on a completed beta response.",
        responses={
            401: {"description": "Active invitation required"},
            403: {"description": "Origin not allowed"},
            404: {"description": "Feedback unavailable for this response"},
            503: {"description": "Feedback service unavailable"},
        },
    )
    async def feedback(vote: Feedback, tester: Annotated[UUID | None, Depends(authorize)]):
        if not config.beta or tester is None:
            raise HTTPException(404, "Feedback unavailable")
        try:
            saved = await api.state.store.feedback(tester, vote)
        except (DatabaseError, PoolTimeout, TimeoutError):
            raise HTTPException(503, "Feedback unavailable") from None
        if not saved:
            raise HTTPException(404, "Feedback unavailable")
        return Response(status_code=204, headers={"Cache-Control": "no-store"})

    async def resolve(
        query: Query,
        request: Request,
        response: Response,
        tester: Annotated[UUID | None, Depends(authorize)],
    ):
        if config.public and (
            query.question not in PUBLIC
            or any(turn.question not in PUBLIC for turn in query.history)
        ):
            raise HTTPException(403, "Public demo accepts only starter questions")
        now = monotonic()
        # Single worker. Keep at most 60 short-lived process-local keys, never raw addresses.
        visitor = (
            tester if tester is not None else hash(request.client.host if request.client else "")
        )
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
            yield query, scope, request_id, tester

    @api.post(
        "/api/v1/query/stream",
        response_class=EventSourceResponse,
        description="Private pilots require a bearer code. Fixture mode accepts no provider calls.",
        openapi_extra={"security": [{}]} if not pilot else None,
        responses={
            401: {"description": "Pilot access required"},
            403: {"description": "Origin or question not allowed"},
            409: {"description": "Stale revision"},
            429: {"description": "Request limit"},
        },
    )
    async def stream(
        resolved: Annotated[tuple, Depends(resolve)],
        timeout_evidence: bool = False,
        examples: bool = False,
    ) -> AsyncIterator[Event]:
        database = api.state.store
        query, scope, request_id, tester = resolved
        if model_factory:
            model = model_factory()
        elif config.gemini_free_verified:
            model = Live(config, database, tester=tester, request_id=request_id)
        else:
            model = Fixture()
        workflow = Workflow(database, model, corrective=config.corrective, timeout=config.timeout)
        async for item in workflow.events(
            query,
            scope,
            request_id,
            tester=tester,
            timeout_evidence=timeout_evidence,
            examples=examples,
        ):
            yield item

    return api


app = create_app()
