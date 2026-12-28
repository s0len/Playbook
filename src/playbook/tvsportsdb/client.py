"""HTTP client for TVSportsDB REST API."""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

import httpx2

from .cache import TVSportsDBCache
from .models import (
    EpisodeResponse,
    PaginatedResponse,
    SeasonResponse,
    ShowResponse,
    TeamAliasResponse,
)

if TYPE_CHECKING:
    pass

LOGGER = logging.getLogger(__name__)

# TVSportsDB API endpoint (hardcoded - not configurable)
API_BASE_URL = "https://api.tvsportsdb.com/api/v1"

MAX_RETRIES = 3
RETRY_BACKOFF = 1.0
MAX_RETRY_AFTER = 30

# After a failed connection, answer from saved data for this long before trying again
OUTAGE_PAUSE_SECONDS = 300.0
UNREACHABLE_STATUS_CODES = frozenset({429, 502, 503, 504, *range(520, 528), 530})

SHOW_LIST_PAGE_SIZE = 100

# The largest real response is under 1 MB
MAX_RESPONSE_BYTES = 20 * 1024 * 1024


class TVSportsDBError(Exception):
    """Base exception for TVSportsDB API errors."""


class TVSportsDBNotFoundError(TVSportsDBError):
    """Resource not found (404)."""


class TVSportsDBUnreachableError(TVSportsDBError):
    """The API cannot be reached at all."""


class TVSportsDBClient:
    """HTTP client for TVSportsDB REST API.

    Provides methods to fetch shows, seasons, episodes, and team aliases
    with automatic caching, conditional requests, and retry logic.

    The client uses HTTP conditional requests (ETag/If-None-Match) to
    efficiently check for updates without re-downloading unchanged data.
    """

    def __init__(
        self,
        cache_dir: Path,
        ttl_hours: int = 2,
        timeout: float = 30.0,
    ) -> None:
        """Initialize the client.

        Args:
            cache_dir: Directory for caching responses
            ttl_hours: Cache time-to-live in hours (default reduced to 2)
            timeout: HTTP request timeout in seconds
        """
        self.base_url = API_BASE_URL
        self.cache = TVSportsDBCache(cache_dir / "tvsportsdb", ttl_hours)
        self._client = httpx2.Client(timeout=timeout)
        self._owns_client = True
        self._outage_lock = threading.Lock()
        self._outage_until: float | None = None
        self._reported_missing: set[str] = set()

    def first_miss(self, slug: str) -> bool:
        """Return True the first time a show is reported as missing."""
        with self._outage_lock:
            if slug in self._reported_missing:
                return False
            self._reported_missing.add(slug)
            return True

    def _check_outage(self) -> None:
        with self._outage_lock:
            if self._outage_until is not None and time.monotonic() < self._outage_until:
                raise TVSportsDBUnreachableError("TVSportsDB cannot be reached")

    def _record_outage(self, exc: Exception) -> None:
        with self._outage_lock:
            if self._outage_until is None:
                LOGGER.warning("TVSportsDB cannot be reached, using saved data until it is back: %s", exc)
            self._outage_until = time.monotonic() + OUTAGE_PAUSE_SECONDS

    def _record_contact(self) -> None:
        with self._outage_lock:
            if self._outage_until is not None:
                LOGGER.info("TVSportsDB can be reached again")
                self._outage_until = None

    def _send(self, method: str, url: str, **kwargs) -> httpx2.Response:
        """Send one request, and give up as soon as the unpacked body is too large."""
        with self._client.stream(method, url, **kwargs) as response:
            body = bytearray()
            for chunk in response.iter_bytes():
                body += chunk
                if len(body) > MAX_RESPONSE_BYTES:
                    raise TVSportsDBError(f"Response larger than {MAX_RESPONSE_BYTES} bytes: {url}")

        headers = {
            name: value
            for name, value in response.headers.items()
            if name.lower() not in ("content-encoding", "content-length", "transfer-encoding")
        }
        return httpx2.Response(response.status_code, headers=headers, content=bytes(body), request=response.request)

    def _request(
        self,
        method: str,
        path: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        **kwargs,
    ) -> httpx2.Response | None:
        """Make an HTTP request with retry logic and conditional request support.

        Args:
            method: HTTP method
            path: URL path
            etag: Optional ETag for conditional request (If-None-Match)
            last_modified: Optional Last-Modified for conditional request (If-Modified-Since)
            **kwargs: Additional arguments passed to httpx2

        Returns:
            Response object, or None if server returned 304 Not Modified

        Raises:
            TVSportsDBNotFoundError: If resource not found (404)
            TVSportsDBUnreachableError: If the API cannot be reached
            TVSportsDBError: On other API errors
        """
        self._check_outage()
        url = f"{self.base_url}{path}"
        last_exception: Exception | None = None
        backoff = RETRY_BACKOFF

        # Add conditional request headers if provided
        headers = kwargs.pop("headers", {})
        if etag:
            headers["If-None-Match"] = etag
        if last_modified:
            headers["If-Modified-Since"] = last_modified
        if headers:
            kwargs["headers"] = headers

        for attempt in range(MAX_RETRIES):
            try:
                response = self._send(method, url, **kwargs)
                if response.status_code not in UNREACHABLE_STATUS_CODES:
                    self._record_contact()

                # Handle 304 Not Modified - content hasn't changed
                if response.status_code == 304:
                    LOGGER.debug("Content not modified (304): %s", path)
                    return None

                if response.status_code == 404:
                    raise TVSportsDBNotFoundError(f"Resource not found: {path}")
                if response.status_code == 429:
                    # Rate limited - wait and retry
                    wanted = response.headers.get("Retry-After", "")
                    retry_after = min(int(wanted), MAX_RETRY_AFTER) if wanted.isdigit() else backoff
                    last_exception = TVSportsDBUnreachableError("Too many requests (429)")
                    if attempt < MAX_RETRIES - 1:
                        LOGGER.debug("Rate limited, waiting %d seconds", retry_after)
                        time.sleep(retry_after)
                        backoff = min(backoff * 2, 30.0)
                    continue
                response.raise_for_status()
                return response
            except httpx2.HTTPStatusError as exc:
                if exc.response.status_code == 404:
                    raise TVSportsDBNotFoundError(f"Resource not found: {path}") from exc
                last_exception = exc
                if attempt < MAX_RETRIES - 1:
                    LOGGER.debug("Request failed (attempt %d/%d): %s", attempt + 1, MAX_RETRIES, exc)
                    time.sleep(backoff)
                    backoff = min(backoff * 2, 30.0)
            except httpx2.RequestError as exc:
                last_exception = exc
                if attempt < MAX_RETRIES - 1:
                    LOGGER.debug("Request error (attempt %d/%d): %s", attempt + 1, MAX_RETRIES, exc)
                    time.sleep(backoff)
                    backoff = min(backoff * 2, 30.0)

        message = f"Failed to fetch {path} after {MAX_RETRIES} attempts"
        if isinstance(last_exception, (httpx2.RequestError, TVSportsDBUnreachableError)) or (
            isinstance(last_exception, httpx2.HTTPStatusError)
            and last_exception.response.status_code in UNREACHABLE_STATUS_CODES
        ):
            self._record_outage(last_exception)
            raise TVSportsDBUnreachableError(message) from last_exception
        raise TVSportsDBError(message) from last_exception

    def get_show(self, slug: str, *, include_episodes: bool = True) -> ShowResponse:
        """Fetch show with seasons.

        Uses conditional requests to efficiently check for updates.
        When include_episodes is True, season-level caches are always checked
        independently so that episode additions are picked up even when the
        show-level structure hasn't changed.

        Args:
            slug: Show slug (e.g., "formula-1-2026")
            include_episodes: If True, fetches episodes for each season

        Returns:
            ShowResponse with populated seasons (and optionally episodes)

        Raises:
            TVSportsDBNotFoundError: If the show doesn't exist
            TVSportsDBError: On API errors
        """
        from .models import ShowResponse

        # Check cache first (including expired entries for conditional requests)
        cached_entry = self.cache.get_show_entry(slug, include_expired=True)
        show: ShowResponse | None = None

        if cached_entry is not None:
            if cached_entry.is_fresh:
                # Cache is still valid for show structure
                LOGGER.debug("Using cached show (fresh): %s", slug)
                show = ShowResponse.model_validate(cached_entry.content)
            else:
                # Cache expired - try conditional request
                LOGGER.debug("Cache expired, checking for updates: %s", slug)
                stale = False
                try:
                    response = self._request(
                        "GET",
                        f"/shows/{slug}",
                        etag=cached_entry.etag,
                        last_modified=cached_entry.last_modified,
                    )
                except TVSportsDBNotFoundError:
                    raise
                except TVSportsDBError as exc:
                    LOGGER.debug("Using saved show %s: %s", slug, exc)
                    stale = True

                if stale:
                    show = ShowResponse.model_validate(cached_entry.content)
                elif response is None:
                    # 304 Not Modified - show structure unchanged
                    LOGGER.debug("Show structure unchanged (304): %s", slug)
                    self.cache.refresh_show_ttl(slug)
                    show = ShowResponse.model_validate(cached_entry.content)
                else:
                    LOGGER.debug("Fetched fresh show data: %s", slug)
                    show = ShowResponse.model_validate(response.json())
                    etag = response.headers.get("ETag")
                    last_modified = response.headers.get("Last-Modified")
                    self.cache.save_show(slug, show, etag=etag, last_modified=last_modified)
        else:
            # No cached entry - make fresh request
            response = self._request("GET", f"/shows/{slug}")
            LOGGER.debug("Fetched fresh show data: %s", slug)
            show = ShowResponse.model_validate(response.json())
            etag = response.headers.get("ETag")
            last_modified = response.headers.get("Last-Modified")
            self.cache.save_show(slug, show, etag=etag, last_modified=last_modified)

        # Always check season-level caches for episodes, even on show cache hit.
        # The show-level ETag/304 only reflects the show structure (title, season
        # list), NOT episode changes within seasons.  Each season endpoint has its
        # own ETag and TTL, so get_season() will efficiently return cached data
        # when episodes haven't changed, but fetch fresh data when they have.
        if include_episodes:
            for season in show.seasons:
                try:
                    season_detail = self.get_season(slug, season.number)
                    season.episodes = season_detail.episodes
                except TVSportsDBUnreachableError:
                    raise
                except TVSportsDBError as exc:
                    LOGGER.warning("Failed to fetch episodes for %s season %d: %s", slug, season.number, exc)

        return show

    def get_season(self, slug: str, number: int) -> SeasonResponse:
        """Fetch season with episodes.

        Uses conditional requests to efficiently check for updates.

        Args:
            slug: Show slug
            number: Season number

        Returns:
            SeasonResponse with populated episodes

        Raises:
            TVSportsDBNotFoundError: If the season doesn't exist
            TVSportsDBError: On API errors
        """
        from .models import SeasonResponse

        # Check cache first (including expired entries for conditional requests)
        cached_entry = self.cache.get_season_entry(slug, number, include_expired=True)

        if cached_entry is not None:
            if cached_entry.is_fresh:
                # Cache is still valid
                LOGGER.debug("Using cached season (fresh): %s/season/%d", slug, number)
                return SeasonResponse.model_validate(cached_entry.content)

            # Cache expired - try conditional request
            LOGGER.debug("Cache expired, checking for updates: %s/season/%d", slug, number)
            try:
                response = self._request(
                    "GET",
                    f"/shows/{slug}/seasons/{number}",
                    etag=cached_entry.etag,
                    last_modified=cached_entry.last_modified,
                )
            except TVSportsDBNotFoundError:
                raise
            except TVSportsDBError as exc:
                LOGGER.debug("Using saved season %s/season/%d: %s", slug, number, exc)
                return SeasonResponse.model_validate(cached_entry.content)

            if response is None:
                # 304 Not Modified - refresh TTL and use cached data
                LOGGER.debug("Content unchanged (304), refreshing TTL: %s/season/%d", slug, number)
                self.cache.refresh_season_ttl(slug, number)
                return SeasonResponse.model_validate(cached_entry.content)
        else:
            # No cached entry - make fresh request
            response = self._request("GET", f"/shows/{slug}/seasons/{number}")

        # Parse new response
        LOGGER.debug("Fetched fresh season data: %s/season/%d", slug, number)
        season = SeasonResponse.model_validate(response.json())

        # Cache with ETag if provided
        etag = response.headers.get("ETag")
        last_modified = response.headers.get("Last-Modified")
        self.cache.save_season(slug, number, season, etag=etag, last_modified=last_modified)

        return season

    def get_team_aliases(self, sport_slug: str) -> list[TeamAliasResponse]:
        """Fetch team aliases for a sport.

        Args:
            sport_slug: Sport/show slug

        Returns:
            List of team alias mappings

        Raises:
            TVSportsDBError: On API errors
        """
        # Check cache first
        cached = self.cache.get_team_aliases(sport_slug)
        if cached is not None:
            LOGGER.debug("Using cached team aliases: %s", sport_slug)
            return cached

        LOGGER.debug("Fetching team aliases: %s", sport_slug)
        response = self._request("GET", "/team-aliases", params={"sport_slug": sport_slug, "limit": 1000})
        if response is None:
            # Shouldn't happen for team aliases (no conditional request), but handle it
            return []

        data = PaginatedResponse[TeamAliasResponse].model_validate(response.json())

        # Cache with ETag if provided
        etag = response.headers.get("ETag")
        last_modified = response.headers.get("Last-Modified")
        self.cache.save_team_aliases(sport_slug, data.items, etag=etag, last_modified=last_modified)

        return data.items

    def list_shows(self, limit: int = 100) -> list[ShowResponse]:
        """List all available shows.

        Args:
            limit: Maximum number of shows to return

        Returns:
            List of shows (without full season/episode data)

        Raises:
            TVSportsDBError: On API errors
        """
        LOGGER.debug("Listing shows (limit=%d)", limit)
        response = self._request("GET", "/shows", params={"limit": limit})
        if response is None:
            return []
        data = PaginatedResponse[ShowResponse].model_validate(response.json())
        return data.items

    def saved_show_slugs(self) -> list[str]:
        """Return the saved list of show slugs without asking the API."""
        saved = self.cache.get_show_list_entry()
        return list(saved.content) if saved is not None else []

    def list_show_slugs(self) -> list[str]:
        """List the slug of every show, from the saved list while it is fresh or the API cannot answer.

        Returns:
            Slugs, or an empty list if nothing is saved and the API cannot answer
        """
        saved = self.cache.get_show_list_entry()
        if saved is not None and saved.is_fresh:
            return list(saved.content)

        slugs: list[str] = []
        try:
            while True:
                params = {"skip": len(slugs), "limit": SHOW_LIST_PAGE_SIZE}
                response = self._request("GET", "/shows", params=params)
                page = response.json() if response is not None else {}
                slugs.extend(str(show["slug"]) for show in page["items"])
                if not page["items"] or len(slugs) >= page["total"]:
                    break
        except (TVSportsDBError, ValueError, KeyError, TypeError) as exc:
            LOGGER.debug("Could not list the shows: %s", exc)
            slugs = []

        if not slugs:
            return self.saved_show_slugs()
        self.cache.save_show_list(slugs)
        return slugs

    def search_episodes(
        self,
        slug: str,
        *,
        title: str | None = None,
        date: str | None = None,
    ) -> list[EpisodeResponse]:
        """Search episodes by title or date.

        Args:
            slug: Show slug
            title: Optional title search term
            date: Optional date filter (YYYY-MM-DD)

        Returns:
            List of matching episodes

        Raises:
            TVSportsDBError: On API errors
        """
        params: dict[str, str | int] = {"limit": 100}
        if title:
            params["title"] = title
        if date:
            params["date"] = date

        LOGGER.debug("Searching episodes in %s: %s", slug, params)
        response = self._request("GET", f"/shows/{slug}/episodes", params=params)
        if response is None:
            return []
        data = PaginatedResponse[EpisodeResponse].model_validate(response.json())
        return data.items

    def invalidate_cache(self, slug: str | None = None) -> None:
        """Invalidate cached data.

        Args:
            slug: Show slug to invalidate, or None to clear all
        """
        if slug:
            self.cache.invalidate_show(slug)
        else:
            self.cache.invalidate_all()

    def close(self) -> None:
        """Close the HTTP client."""
        if self._owns_client:
            self._client.close()
        self.cache.close()

    def __enter__(self) -> TVSportsDBClient:
        return self

    def __exit__(self, *args) -> None:
        self.close()
