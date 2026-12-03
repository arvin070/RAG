import asyncio
import json
import logging
import secrets
from dataclasses import dataclass
from time import monotonic

from pydantic import BaseModel, ConfigDict, Field

from app.api.chat_schemas import SourceOutput
from app.core.errors import AppError

logger = logging.getLogger(__name__)


class SharedGeneration(BaseModel):
    model_config = ConfigDict(extra="forbid")
    eligibility: str
    corpus_revision: int
    cache_generation: int
    answer: str = Field(min_length=1)
    sources: list[SourceOutput]
    model: str
    prompt_tokens: int
    usage_metadata: dict
    routing_metadata: dict
    context_metadata: dict

RENEW_SCRIPT = """
if redis.call('get', KEYS[1]) == ARGV[1] then
  return redis.call('pexpire', KEYS[1], ARGV[2])
end
return 0
"""
RELEASE_SCRIPT = """
if redis.call('get', KEYS[1]) == ARGV[1] then
  return redis.call('del', KEYS[1])
end
return 0
"""
PUBLISH_SCRIPT = """
if redis.call('get', KEYS[1]) == ARGV[1] then
  redis.call('set', KEYS[2], ARGV[2], 'EX', ARGV[3])
  return 1
end
return 0
"""


@dataclass
class SingleFlightLease:
    redis: object
    lock_key: str
    result_key: str
    token: str
    ttl_ms: int
    result_ttl: int
    _renewal: asyncio.Task | None = None

    async def start(self):
        self._renewal = asyncio.create_task(self._renew())
        return self

    async def _renew(self):
        interval = max(1.0, self.ttl_ms / 3000)
        try:
            while True:
                await asyncio.sleep(interval)
                renewed = await self.redis.eval(
                    RENEW_SCRIPT, 1, self.lock_key, self.token, self.ttl_ms,
                )
                if not renewed:
                    return
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("singleflight_renewal_failed", extra={"event": "singleflight_renewal_failed"})

    async def publish(self, payload: dict):
        try:
            await self.redis.eval(
                PUBLISH_SCRIPT, 2, self.lock_key, self.result_key, self.token,
                json.dumps(payload, separators=(",", ":")), self.result_ttl,
            )
        except Exception:
            logger.warning("singleflight_publish_failed", extra={"event": "singleflight_publish_failed"})
            return False
        return True

    async def close(self):
        if self._renewal:
            self._renewal.cancel()
            try:
                await self._renewal
            except asyncio.CancelledError:
                pass
        try:
            await self.redis.eval(RELEASE_SCRIPT, 1, self.lock_key, self.token)
        except Exception:
            logger.warning("singleflight_release_failed", extra={"event": "singleflight_release_failed"})


@dataclass(frozen=True)
class SingleFlightOutcome:
    status: str
    lease: SingleFlightLease | None = None
    result: dict | None = None
    waited_ms: int = 0


class SingleFlight:
    def __init__(self, redis, access, settings):
        self.redis = redis
        self.access = access
        self.settings = settings

    def keys(self, fingerprint):
        base = self.access.cache_key("singleflight", fingerprint)
        return f"{base}:lock", f"{base}:result"

    async def acquire_or_wait(self, fingerprint) -> SingleFlightOutcome:
        if not self.settings.singleflight_enabled:
            return SingleFlightOutcome("disabled")
        lock_key, result_key = self.keys(fingerprint)
        started = monotonic()
        deadline = monotonic() + self.settings.singleflight_wait_timeout_seconds
        observed_lock = False
        while True:
            try:
                if observed_lock:
                    raw = await self.redis.get(result_key)
                    if raw:
                        return SingleFlightOutcome(
                            "shared", result=json.loads(raw),
                            waited_ms=round((monotonic() - started) * 1000),
                        )
                token = secrets.token_urlsafe(32)
                acquired = await self.redis.set(
                    lock_key, token, nx=True, px=self.settings.singleflight_lock_ttl_seconds * 1000,
                )
                if acquired:
                    lease = SingleFlightLease(
                        self.redis, lock_key, result_key, token,
                        self.settings.singleflight_lock_ttl_seconds * 1000,
                        self.settings.singleflight_result_ttl_seconds,
                    )
                    return SingleFlightOutcome(
                        "leader", lease=await lease.start(), waited_ms=round((monotonic() - started) * 1000),
                    )
                observed_lock = True
                if monotonic() >= deadline:
                    raise AppError(
                        "singleflight_wait_timeout",
                        "An identical request is still being generated. Please retry shortly.",
                        504,
                    )
                await asyncio.sleep(self.settings.singleflight_poll_interval_seconds)
            except AppError:
                raise
            except Exception:
                logger.warning("singleflight_unavailable", extra={"event": "singleflight_unavailable"})
                return SingleFlightOutcome("unavailable")
