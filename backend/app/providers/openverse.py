import asyncio
import os
import time
import logging
from typing import List, Optional, Dict, Any
import httpx
from app.providers.base import (
    BaseImageProvider,
    ProviderHTTPError,
    ProviderRateLimitError,
    retry_after_seconds,
)
from app.services.query_processor import ProcessedQuery, build_provider_query
from app.services.telemetry import sanitize_query_text

logger = logging.getLogger("store_image_finder.providers.openverse")


class OpenverseAuthManager:
    """
    Manages Openverse OAuth2 client credentials authentication.
    Handles token generation, caching, expiry tracking, and automatic refresh.
    Falls back gracefully to anonymous access if credentials are missing or auth fails.
    """

    TOKEN_URL = "https://api.openverse.org/v1/auth_tokens/token/"
    REGISTER_URL = "https://api.openverse.org/v1/auth_tokens/register/"

    def __init__(self):
        self.client_id = os.getenv("OPENVERSE_CLIENT_ID", "").strip()
        self.client_secret = os.getenv("OPENVERSE_CLIENT_SECRET", "").strip()
        # Credentials present => authenticated access, unless explicitly disabled.
        # OPENVERSE_AUTH_ENABLED defaults to true; set "false" to force anonymous.
        self.auth_enabled = os.getenv("OPENVERSE_AUTH_ENABLED", "true").strip().lower() != "false"
        self._access_token: Optional[str] = None
        self._token_expires_at: float = 0
        self._token_lock = asyncio.Lock()

    @property
    def has_credentials(self) -> bool:
        return bool(self.client_id and self.client_secret)

    @property
    def is_configured_for_auth(self) -> bool:
        return self.auth_enabled and self.has_credentials

    async def get_token(self, client: httpx.AsyncClient) -> Optional[str]:
        """
        Get a valid access token, generating or refreshing as needed.
        Returns None if authentication is not configured or fails.
        """
        if not self.is_configured_for_auth:
            return None

        now = time.time()
        if self._access_token and now < self._token_expires_at - 60:
            return self._access_token

        async with self._token_lock:
            # Re-check inside the lock: another coroutine may have refreshed.
            if self._access_token and time.time() < self._token_expires_at - 60:
                return self._access_token
            return await self._generate_token(client)

    async def _generate_token(self, client: httpx.AsyncClient) -> Optional[str]:
        """Generate a new access token using client credentials grant."""
        if not self.has_credentials:
            logger.debug("Openverse: No client credentials configured, using anonymous access")
            return None

        payload = {
            "grant_type": "client_credentials",
            "client_id": self.client_id,
            "client_secret": self.client_secret,
        }

        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "StoreImageFinder/1.0",
        }

        try:
            response = await client.post(
                self.TOKEN_URL,
                data=payload,
                headers=headers,
                timeout=15.0,
            )

            if response.status_code != 200:
                logger.warning(
                    f"Openverse token generation failed: HTTP {response.status_code}"
                )
                return None

            data = response.json()
            access_token = data.get("access_token")
            expires_in = data.get("expires_in", 3600)

            if not access_token:
                logger.warning("Openverse: No access_token in response")
                return None

            self._access_token = access_token
            self._token_expires_at = time.time() + expires_in
            logger.info(f"Openverse: Generated new token, expires in {expires_in}s")
            return access_token

        except httpx.TimeoutException:
            logger.warning("Openverse: Token generation timed out")
            return None
        except Exception as e:
            logger.warning(f"Openverse: Token generation error: {e}")
            return None

    def clear_token(self):
        """Clear cached token (e.g., after auth failure)."""
        self._access_token = None
        self._token_expires_at = 0


class OpenverseProvider(BaseImageProvider):
    """
    Openverse API Provider with OAuth2 support.
    Supports both anonymous access (no credentials required) and registered app authentication.
    Automatically falls back to anonymous if authentication fails or is not configured.
    """

    name = "Openverse"

    def __init__(
        self,
        user_agent: Optional[str] = None,
        timeout: float = 15.0,
    ):
        ua = user_agent or os.getenv(
            "OPENVERSE_USER_AGENT",
            "StoreImageFinder/1.0 (contact: info@storeimagefinder.local)",
        )
        super().__init__(user_agent=ua, timeout=timeout)
        self.api_url = "https://api.openverse.org/v1/images/"
        self.auth_manager = OpenverseAuthManager()
        self._use_anonymous = False

    def supports_category(self, category: str, is_fresh_produce: bool = False) -> bool:
        return True

    async def _get_auth_header(self, client: httpx.AsyncClient) -> Dict[str, str]:
        """Get authorization header, handling token refresh and fallback."""
        headers = {
            "User-Agent": self.user_agent,
            "Accept": "application/json",
        }

        if self._use_anonymous:
            return headers

        token = await self.auth_manager.get_token(client)
        if token:
            headers["Authorization"] = f"Bearer {token}"
            return headers

        logger.debug("Openverse: Falling back to anonymous access")
        self._use_anonymous = True
        return headers

    async def search(
        self,
        client: httpx.AsyncClient,
        query: str,
        query_info: ProcessedQuery,
        limit: int = 5,
    ) -> List[dict]:
        """
        Search Openverse for images.
        Tries authenticated access first (if configured), falls back to anonymous on failure.
        """
        page_size = int(os.getenv("OPENVERSE_PAGE_SIZE", "10"))

        # Build more targeted search query for food/departmental store items
        search_query = query
        if query_info.unbranded_only and query_info.cleaned_terms:
            search_query = f"{query_info.cleaned_terms} product photo isolated white background"
        elif query_info.is_fresh_produce:
            search_query = f"{query} fresh produce food"
        elif query_info.brand:
            search_query = build_provider_query(query, query_info, "product packaging")
        else:
            search_query = f"{query} product packshot white background"

        params = {
            "q": search_query,
            "page_size": min(limit * 2, page_size),
        }

        max_retries = 2 if self.auth_manager.is_configured_for_auth else 1

        for attempt in range(max_retries):
            headers = await self._get_auth_header(client)

            try:
                response = await client.get(
                    self.api_url,
                    params=params,
                    headers=headers,
                    timeout=self.timeout,
                )

                if response.status_code == 401 and attempt == 0 and not self._use_anonymous:
                    logger.warning("Openverse: 401 Unauthorized, clearing token and retrying")
                    self.auth_manager.clear_token()
                    self._use_anonymous = False
                    continue

                if response.status_code != 200:
                    logger.warning(f"Openverse: HTTP {response.status_code} - {response.text[:200]}")
                    if attempt == 0 and not self._use_anonymous:
                        self._use_anonymous = True
                        continue
                    # Surface throttling/server failures as typed errors so
                    # telemetry and cooldown logic can distinguish them from
                    # a genuine "search succeeded with zero results". Other
                    # client errors (e.g. 400) remain a plain empty result.
                    if response.status_code == 429:
                        raise ProviderRateLimitError(
                            "Openverse rate limited (HTTP 429)",
                            status_code=429,
                            retry_after=retry_after_seconds(response),
                        )
                    if response.status_code >= 500:
                        raise ProviderHTTPError(
                            f"Openverse server error (HTTP {response.status_code})",
                            status_code=response.status_code,
                        )
                    return []

                data = response.json()
                items = data.get("results", [])
                results: List[dict] = []

                for item in items:
                    img_url = item.get("url")
                    if not img_url:
                        continue

                    thumb_url = item.get("thumbnail") or img_url
                    title = item.get("title") or query_info.raw_query.title()
                    license_str = item.get("license", "").upper()
                    license_ver = item.get("license_version", "")
                    full_license = (
                        f"Creative Commons {license_str} {license_ver}".strip()
                        if license_str
                        else "Creative Commons"
                    )

                    creator = item.get("creator")
                    creator_url = item.get("creator_url")
                    source = item.get("source")
                    foreign_landing_url = item.get("foreign_landing_url")
                    attribution = item.get("attribution")

                    results.append(
                        {
                            "product_name": title[:60] if len(title) > 60 else title,
                            "brand": None,
                            "category": query_info.category,
                            "image_url": img_url,
                            "thumbnail_url": thumb_url,
                            "source": self.name,
                            "source_url": foreign_landing_url,
                            "license": full_license,
                            "creator": creator,
                            "creator_url": creator_url,
                            "source_domain": source,
                            "attribution": attribution,
                            "is_unbranded": True,
                        }
                    )
                    if len(results) >= limit:
                        break

                return results

            except httpx.TimeoutException:
                logger.warning(f"Openverse: Request timeout (attempt {attempt + 1})")
            except Exception as e:
                logger.warning(
                    "Openverse: Search error (attempt %d): %s",
                    attempt + 1,
                    sanitize_query_text(e, search_query, query),
                )

            if attempt == 0 and not self._use_anonymous:
                self._use_anonymous = True
                continue

        return []

    @classmethod
    async def register_application(
        cls,
        name: str,
        description: str,
        email: str,
    ) -> Dict[str, Any]:
        """
        Register a new application with Openverse.
        This should be run once by the application owner, not during normal operation.
        Returns client_id and client_secret.
        """
        payload = {
            "name": name,
            "description": description,
            "email": email,
        }

        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.post(
                cls.REGISTER_URL,
                json=payload,
                headers={"Content-Type": "application/json"},
            )
            response.raise_for_status()
            return response.json()