"""In-memory rate limiting and concurrency control (RFC 001).

Single-instance design for Render Free: sliding-window counters in process
memory, asyncio semaphores for expensive operations. No Redis. All limits are
environment-configurable and enforcement is OFF by default
(RATE_LIMIT_ENABLED=false). RATE_LIMIT_SHADOW=true logs would-be rejections
without blocking, for staged rollout.

Bucket namespaces:
    api_key:{key_id}            per API key        (default 30/min)
    tenant:{tenant_id}          per tenant         (default 120/min)
    ip:{client_ip}:search       public search      (default 20/min)
    ip:{client_ip}:proxy        image proxy        (default 30/min)
    ip:{client_ip}:auth_fail    failed auth tries  (default 20/min)

Raw API keys are NEVER used as bucket identifiers - only the stored key id.
"""

import asyncio
import ipaddress
import logging
import os
import threading
import time
from collections import deque
from typing import Deque, Dict, List, Optional, Tuple

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.database.connection import get_db

logger = logging.getLogger("store_image_finder.rate_limit")

WINDOW_SECONDS = 60.0
MAX_BUCKETS = int(os.getenv("RATE_LIMIT_MAX_BUCKETS", "10000"))


def _env_bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, "true" if default else "false").strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def enabled() -> bool:
    return _env_bool("RATE_LIMIT_ENABLED", False)


def shadow_mode() -> bool:
    return _env_bool("RATE_LIMIT_SHADOW", False)


def _limits() -> dict:
    return {
        "api_key": _env_int("RATE_LIMIT_API_KEY_PER_MIN", 30),
        "tenant": _env_int("RATE_LIMIT_TENANT_PER_MIN", 120),
        "ip_search": _env_int("RATE_LIMIT_IP_SEARCH_PER_MIN", 20),
        "ip_proxy": _env_int("RATE_LIMIT_IP_PROXY_PER_MIN", 30),
        "auth_fail": _env_int("RATE_LIMIT_AUTH_FAIL_PER_MIN", 20),
    }


class RateLimitExceeded(Exception):
    """Raised when a rate limit is hit. Carries retry_after seconds."""

    def __init__(self, retry_after: int):
        super().__init__("Rate limit exceeded")
        self.retry_after = max(1, int(retry_after))


class SlidingWindowLimiter:
    """Thread-safe sliding-window counters with bounded bucket memory."""

    def __init__(self, max_buckets: int = MAX_BUCKETS):
        self._buckets: Dict[str, Deque[float]] = {}
        self._seen: Dict[str, float] = {}
        self._lock = threading.Lock()
        self._max_buckets = max_buckets

    def _evict_if_needed(self, now: float) -> None:
        if len(self._buckets) <= self._max_buckets:
            return
        # First drop buckets with no timestamps left inside any window.
        for name in list(self._buckets):
            dq = self._buckets[name]
            while dq and dq[0] <= now - WINDOW_SECONDS:
                dq.popleft()
            if not dq:
                del self._buckets[name]
                self._seen.pop(name, None)
            if len(self._buckets) <= self._max_buckets:
                return
        # Still over cap: evict least-recently-seen buckets.
        if len(self._buckets) > self._max_buckets:
            oldest = sorted(self._seen.items(), key=lambda kv: kv[1])
            for name, _ in oldest[: len(self._buckets) - self._max_buckets]:
                self._buckets.pop(name, None)
                self._seen.pop(name, None)

    def check_many(self, specs: List[Tuple[str, int, float]]) -> Tuple[bool, int]:
        """Atomically evaluate all buckets; record only if every bucket allows.

        specs: list of (bucket_name, limit, window_seconds)
        Returns (allowed, retry_after_seconds). retry_after is the max across
        violated buckets, or 0 when allowed.
        """
        now = time.monotonic()
        with self._lock:
            # Pass 1: evaluate without recording.
            retry = 0
            for name, limit, window in specs:
                dq = self._buckets.get(name)
                if dq is None:
                    continue
                cutoff = now - window
                while dq and dq[0] <= cutoff:
                    dq.popleft()
                if len(dq) >= limit:
                    retry = max(retry, int(dq[0] + window - now + 0.999))
            if retry > 0:
                return False, max(1, retry)
            # Pass 2: all allowed - record the hit in every bucket.
            for name, _limit, _window in specs:
                dq = self._buckets.setdefault(name, deque())
                dq.append(now)
                self._seen[name] = now
            # Bound memory: evict expired buckets first, then least-recently-seen.
            # Just-recorded buckets have _seen == now, so they are never evicted.
            self._evict_if_needed(now)
            return True, 0


limiter = SlidingWindowLimiter()


# --- Concurrency control -------------------------------------------------
# asyncio.Semaphore binds to the running loop lazily; create per-loop via
# a small registry so tests and uvicorn workers each get working semaphores.

class ConcurrencyController:
    def __init__(self):
        self._lock = threading.Lock()
        self._per_key: Dict[Tuple[int, str], asyncio.Semaphore] = {}
        self._global_sem: Optional[asyncio.Semaphore] = None
        self._global_loop: Optional[asyncio.AbstractEventLoop] = None

    def _sems_for_loop(self):
        loop = asyncio.get_running_loop()
        with self._lock:
            if self._global_sem is None or self._global_loop is not loop:
                self._global_sem = asyncio.Semaphore(_env_int("RATE_LIMIT_GLOBAL_CONCURRENCY", 20))
                self._global_loop = loop
                self._per_key = {}
            return self._global_sem, self._per_key

    def _key_sem(self, bucket: str) -> asyncio.Semaphore:
        _gs, per_key = self._sems_for_loop()
        if bucket not in per_key:
            per_key[bucket] = asyncio.Semaphore(_env_int("RATE_LIMIT_KEY_CONCURRENCY", 5))
        return per_key[bucket]

    async def acquire(self, key_bucket: Optional[str]) -> List[asyncio.Semaphore]:
        """Acquire global + optional per-key semaphore with bounded wait.

        Raises RateLimitExceeded on timeout. Caller must release via
        release() (use the async context manager helper below).
        """
        timeout = float(_env_int("RATE_LIMIT_SEM_TIMEOUT_SECONDS", 30))
        global_sem, _ = self._sems_for_loop()
        sems = [global_sem]
        if key_bucket:
            sems.append(self._key_sem(key_bucket))
        acquired: List[asyncio.Semaphore] = []
        try:
            for sem in sems:
                try:
                    await asyncio.wait_for(sem.acquire(), timeout=timeout)
                except asyncio.TimeoutError:
                    raise RateLimitExceeded(timeout)
                acquired.append(sem)
        except BaseException:
            for sem in acquired:
                sem.release()
            raise
        return acquired

    @staticmethod
    def release(sems: List[asyncio.Semaphore]) -> None:
        for sem in sems:
            sem.release()


concurrency = ConcurrencyController()


# --- Client IP resolution ------------------------------------------------

def _trusted_networks() -> List[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    raw = os.getenv("RATE_LIMIT_TRUSTED_PROXIES", "").strip()
    nets = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            nets.append(ipaddress.ip_network(part, strict=False))
        except ValueError:
            logger.warning("Invalid RATE_LIMIT_TRUSTED_PROXIES entry ignored")
    return nets


def _ip_is_trusted(ip_str: str, trusted: List) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    if ip.is_loopback or ip.is_private:
        return True  # local/Render-internal proxy hops are trusted by default
    return any(ip in net for net in trusted)


def client_ip(request: Request) -> str:
    """Resolve client IP trusting X-Forwarded-For only behind trusted proxies.

    Never trusts the left-most XFF value blindly: walks right-to-left skipping
    trusted hops and returns the first untrusted address. Without a trusted
    proxy peer, the socket peer address is used and XFF is ignored entirely.
    """
    peer = request.client.host if request.client else ""
    trusted = _trusted_networks()
    if peer and _ip_is_trusted(peer, trusted):
        xff = request.headers.get("x-forwarded-for", "")
        hops = [h.strip() for h in xff.split(",") if h.strip()]
        for hop in reversed(hops):
            if not _ip_is_trusted(hop, trusted):
                return hop
        # All hops trusted (or none): fall back to right-most XFF entry.
        if hops:
            return hops[-1]
    return peer or "unknown"


# --- HTTP integration -----------------------------------------------------

def _raise_or_shadow(bucket: str, retry: int, route: str) -> None:
    if shadow_mode():
        logger.warning(
            "RATE_LIMIT_SHADOW bucket=%s retry_after=%ds route=%s",
            bucket, retry, route,
        )
        return
    logger.warning(
        "RATE_LIMIT_EXCEEDED bucket=%s retry_after=%ds route=%s",
        bucket, retry, route,
    )
    raise RateLimitExceeded(retry)


def _route_label(request: Request) -> str:
    return request.url.path


def ip_rate_limit(scope: str):
    """Dependency factory for unauthenticated routes (search/proxy buckets)."""
    per_min_key = f"ip_{scope}"

    async def dep(request: Request):
        if not enabled():
            return
        lim = _limits()[per_min_key]
        ip = client_ip(request)
        bucket = f"ip:{ip}:{scope}"
        ok, retry = limiter.check_many([(bucket, lim, WINDOW_SECONDS)])
        if not ok:
            _raise_or_shadow(bucket, retry, _route_label(request))
    return dep


def auth_fail_ip_limit():
    """Dependency for the auth boundary: throttles repeated invalid keys per IP."""

    async def dep(request: Request):
        if not enabled():
            return
        ip = client_ip(request)
        bucket = f"ip:{ip}:auth_fail"
        ok, retry = limiter.check_many([(bucket, _limits()["auth_fail"], WINDOW_SECONDS)])
        if not ok:
            _raise_or_shadow(bucket, retry, _route_label(request))
    return dep


def authenticated_rate_limit(permission: str, concurrency_scope: str = "search"):
    """Dependency factory: rate-limit AFTER auth+permission, then hold the
    expensive-operation semaphores for the request duration (yield dep).

    Buckets: api_key:{key_id} (30/min) + tenant:{tenant_id} (120/min).
    Concurrency: global (20) + per-key (5), bounded acquisition -> 429.
    """
    from app.auth.dependencies import require_permission  # lazy: avoids cycle
    auth_dep = require_permission(permission)

    async def dep(
        request: Request,
        ctx=Depends(auth_dep),
        db: Session = Depends(get_db),
    ):
        if not enabled():
            yield ctx
            return
        api_key = ctx.get("api_key") or {}
        tenant = ctx.get("tenant") or {}
        key_id = api_key.get("id") or api_key.get("key_prefix") or "unknown"
        tenant_id = tenant.get("id") or "unknown"
        lim = _limits()
        specs = [
            (f"api_key:{key_id}", lim["api_key"], WINDOW_SECONDS),
            (f"tenant:{tenant_id}", lim["tenant"], WINDOW_SECONDS),
        ]
        ok, retry = limiter.check_many(specs)
        if not ok:
            _raise_or_shadow(f"api_key:{key_id}+tenant:{tenant_id}", retry, _route_label(request))
        sems = await concurrency.acquire(f"key:{key_id}")
        try:
            yield ctx
        finally:
            concurrency.release(sems)

    return dep


def public_search_rate_limit():
    """IP bucket + global concurrency semaphore for public search routes."""

    async def dep(request: Request):
        if not enabled():
            yield
            return
        ip = client_ip(request)
        lim = _limits()["ip_search"]
        bucket = f"ip:{ip}:search"
        ok, retry = limiter.check_many([(bucket, lim, WINDOW_SECONDS)])
        if not ok:
            _raise_or_shadow(bucket, retry, _route_label(request))
        sems = await concurrency.acquire(None)
        try:
            yield
        finally:
            concurrency.release(sems)

    return dep
