from abc import ABC, abstractmethod
from typing import List, Optional, Any, TYPE_CHECKING
import httpx

if TYPE_CHECKING:
    from app.services.query_processor import ProcessedQuery

DEFAULT_TIMEOUT = 5.0
DEFAULT_USER_AGENT = "StoreImageFinder/1.0 (https://github.com/storeimagefinder; contact: info@storeimagefinder.local)"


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
