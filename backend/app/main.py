import logging
from contextlib import AsyncExitStack, asynccontextmanager
from time import perf_counter
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from qdrant_client import AsyncQdrantClient
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.routes import router
from app.core.config import get_settings
from app.core.errors import register_error_handlers
from app.core.upload_limits import UploadSizeLimitMiddleware
from app.core.logging import configure_logging, request_id_context
from app.services.embeddings import EmbeddingService
from app.services.llm import LLMService

settings = get_settings()
configure_logging(settings.log_level)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with AsyncExitStack() as stack:
        engine = create_async_engine(settings.database_url.get_secret_value(), pool_pre_ping=True)
        stack.push_async_callback(engine.dispose)
        app.state.session_factory = async_sessionmaker(engine, expire_on_commit=False)
        app.state.redis = Redis.from_url(settings.redis_url.get_secret_value(),
                                        decode_responses=True, socket_timeout=5, socket_connect_timeout=5)
        stack.push_async_callback(app.state.redis.aclose)
        app.state.qdrant = AsyncQdrantClient(
            url=settings.qdrant_url, api_key=settings.qdrant_api_key.get_secret_value() or None,
            timeout=10, check_compatibility=False,
        )
        stack.push_async_callback(app.state.qdrant.close)
        app.state.embeddings = EmbeddingService(settings)
        app.state.llm = LLMService(settings)
        logger.info("application_started", extra={"event": "application_started"})
        yield
        logger.info("application_stopping", extra={"event": "application_stopping"})


app = FastAPI(title=settings.app_name, version="0.10.0", lifespan=lifespan)
register_error_handlers(app)
app.add_middleware(UploadSizeLimitMiddleware, max_bytes=settings.upload_max_bytes)


@app.middleware("http")
async def request_context(request: Request, call_next):
    request.state.request_id = uuid4().hex
    token = request_id_context.set(request.state.request_id)
    started = perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers["X-Request-ID"] = request.state.request_id
        if request.url.path.startswith(("/api/v1/auth", "/api/v1/workspaces")):
            response.headers["Cache-Control"] = "no-store"
        return response
    finally:
        tracker = getattr(request.state, "usage_tracker", None)
        if tracker is not None and not tracker.completed:
            try:
                await tracker.reconcile(tracker.accrued_cost, tracker.accrued_source, f"http_{status}")
                await tracker.finish(error_status=f"http_{status}")
            except Exception:
                logger.exception("usage_accounting_finalize_failed", extra={"event": "usage_accounting_finalize_failed"})
        logger.info("request_completed", extra={
            "event": "request_completed", "method": request.method,
            "status_code": status, "duration_ms": round((perf_counter() - started) * 1000, 2),
        })
        request_id_context.reset(token)


app.include_router(router)
# Wrap the whole app so CORS headers also accompany unexpected error responses.
app = CORSMiddleware(app, allow_origins=settings.cors_origins,
                     allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
                     allow_headers=["Content-Type", "Authorization"], expose_headers=["X-Request-ID"])
