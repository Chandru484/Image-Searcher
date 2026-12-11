from abc import ABC, abstractmethod
from typing import List, Optional, Any, TYPE_CHECKING
import httpx

if TYPE_CHECKING:
    from app.services.query_processor import ProcessedQuery

import time
from email.utils import parsedate_to_datetime

DEFAULT_TIMEOUT = 5.0
DEFAULT_USER_AGENT = "StoreImageFinder/1.0 (https://github.com/storeimagefinder; contact: info@storeimagefinder.local)"

# Upper bound for honoring Retry-After so a hostile/buggy header cannot park
# a provider for hours.
MAX_RETRY_AFTER_SECONDS = 600.0


class ProviderHTTPError(Exception):
    """A provider returned a non-success HTTP status.

    Carries enough structure for telemetry and cooldown handling without
    leaking response bodies or credentials.
    """

    def __init__(self, message: str, status_code: Optional[int] = None,
                 retry_after: float = 0.0):
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = max(0.0, float(retry_after or 0.0))


class ProviderRateLimitError(ProviderHTTPError):
    """HTTP 429 (or equivalent throttle). retry_after comes from Retry-After."""


def retry_after_seconds(response, default: float = 0.0) -> float:
    """Parse a Retry-After header (delta-seconds or HTTP-date)."""
    try:
        value = response.headers.get("retry-after")
    except Exception:
        return default
    if not value:
        return default
    value = value.strip()
    try:
        return max(0.0, min(float(value), MAX_RETRY_AFTER_SECONDS))
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(value)
        delta = dt.timestamp() - time.time()
        return max(0.0, min(delta, MAX_RETRY_AFTER_SECONDS))
    except Exception:
        return default


class BaseImageProvider(ABC):
    name: str = "BaseProvider"
    enabled: bool = True

    def __init__(self, user_agent: Optional[str] = None, timeout: float = DEFAULT_TIMEOUT):
        self.user_agent = user_agent or DEFAULT_USER_AGENT
        self.timeout = timeout

    @abstractmethod
    def supports_category(self, category: str, is_fresh_produce: bool = False) -> bool:
        """Return True if this provider specializes in or supports the given category."""
        pass

    @abstractmethod
    async def search(
        self,
        client: httpx.AsyncClient,
        query: str,
        query_info: Any,
        limit: int = 5,
    ) -> List[dict]:
        """Perform search and return normalized raw result dictionaries."""
        pass
