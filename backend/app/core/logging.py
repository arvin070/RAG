import json
import logging
from contextvars import ContextVar
from datetime import datetime, timezone

request_id_context: ContextVar[str | None] = ContextVar("request_id", default=None)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        # Deliberately omit arbitrary messages, exception text, and request bodies:
        # provider/SQL exceptions can contain credentials or private document text.
        payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "event": getattr(record, "event", "library_event"),
            "request_id": request_id_context.get(),
        }
        for key in ("method", "status_code", "duration_ms", "error_type", "cache_candidate_accepted", "cache_candidate_reason"):
            if hasattr(record, key):
                payload[key] = getattr(record, key)
        return json.dumps(payload)


def configure_logging(level: str) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=level, handlers=[handler], force=True)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "celery", "LiteLLM"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
