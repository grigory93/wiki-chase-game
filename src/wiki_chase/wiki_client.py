"""Async English Wikipedia Action API client with bounded LRU+TTL cache and eligibility checks."""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections import OrderedDict
from typing import Any, Protocol
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from wiki_chase.config import Settings
from wiki_chase.models import ArticleData, ArticlePreview
from wiki_chase.wiki_sanitizer import (
    normalize_wiki_title,
    sanitize_img_src,
    sanitize_wikipedia_html,
    strip_html_text,
)

_ILLEGAL_TITLE_CHARS = frozenset("|<>[]{}")
_RETRYABLE_STATUS_CODES = frozenset({429, 502, 503, 504})
_RETRYABLE_EXCEPTIONS = (
    httpx.TimeoutException,
    httpx.NetworkError,
    httpx.RemoteProtocolError,
)
_MAX_RETRY_DELAY_SECONDS = 2.0

logger = logging.getLogger(__name__)


def _retry_delay_seconds(
    attempt: int,
    base_backoff: float,
    response: httpx.Response | None = None,
) -> float:
    if response is not None:
        retry_after = response.headers.get("retry-after", "").strip()
        if retry_after:
            try:
                parsed = float(retry_after)
                if math.isfinite(parsed) and parsed >= 0:
                    return min(parsed, _MAX_RETRY_DELAY_SECONDS)
            except ValueError:
                pass
    if base_backoff <= 0:
        return 0.0
    return min(base_backoff * (2**attempt), _MAX_RETRY_DELAY_SECONDS)


class WikiClientError(Exception):
    """Raised when an upstream Wikipedia lookup fails or an article cannot be found."""


class WikiNotFoundError(WikiClientError):
    """Raised when a requested Wikipedia article title is missing, invalid, or non-ns0."""


class WikiEligibilityError(WikiClientError):
    """Raised when an article exists but fails game eligibility requirements."""


class WikiClientProtocol(Protocol):
    async def fetch_article(self, title: str) -> ArticleData: ...

    async def fetch_preview(self, title: str) -> ArticlePreview: ...

    async def search_titles(self, query: str, limit: int = 10) -> list[dict[str, str]]: ...

    async def validate_article(self, title: str) -> ArticleData: ...

    async def fetch_random_eligible(self) -> ArticleData: ...

    async def fetch_target_aliases(self, canonical_title: str) -> set[str]: ...


class _TTLCache[T]:
    """Bounded in-memory LRU + TTL cache."""

    def __init__(self, max_entries: int, ttl_seconds: int) -> None:
        self._max_entries = max_entries
        self._ttl_seconds = ttl_seconds
        self._store: OrderedDict[str, tuple[float, T]] = OrderedDict()

    def get(self, key: str) -> T | None:
        entry = self._store.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if time.monotonic() > expires_at:
            self._store.pop(key, None)
            return None
        self._store.move_to_end(key)
        return value

    def put(self, key: str, value: T) -> None:
        expires_at = time.monotonic() + self._ttl_seconds
        self._store[key] = (expires_at, value)
        self._store.move_to_end(key)
        while len(self._store) > self._max_entries:
            self._store.popitem(last=False)


_WIKI_URL_HOSTS = frozenset({"en.wikipedia.org", "en.m.wikipedia.org"})


def _extract_title_from_url(raw: str, error_cls: type[WikiClientError]) -> str:
    """Extract an English Wikipedia article title from a pasted URL."""
    candidate = raw if "://" in raw else f"https://{raw}"
    parsed = urlparse(candidate)
    host = (parsed.hostname or "").lower()
    if host not in _WIKI_URL_HOSTS:
        raise error_cls(
            "Only English Wikipedia (en.wikipedia.org) article URLs or titles are supported."
        )

    if parsed.path.startswith("/wiki/"):
        raw_title = parsed.path[len("/wiki/") :]
    elif parsed.path == "/w/index.php":
        raw_title = (parse_qs(parsed.query).get("title") or [""])[0]
    else:
        raise error_cls("Paste a valid English Wikipedia article URL (e.g. /wiki/Ancient_Rome).")

    extracted = unquote(raw_title).replace("_", " ").strip()
    if not extracted:
        raise error_cls("Could not extract an article title from that Wikipedia URL.")
    return extracted


def _clean_and_validate_title_input(title: str, error_cls: type[WikiClientError]) -> str:
    cleaned = title.strip()
    if not cleaned:
        raise error_cls("Article title cannot be empty.")
    lower = cleaned.lower()
    if lower.startswith(("http://", "https://")) or lower.startswith(
        ("en.wikipedia.org/", "en.m.wikipedia.org/")
    ):
        cleaned = _extract_title_from_url(cleaned, error_cls)
    if len(cleaned) > 256:
        raise error_cls("Article title is too long.")
    if any(ch in _ILLEGAL_TITLE_CHARS or ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise error_cls("Article title contains unsupported characters.")
    if not normalize_wiki_title(cleaned):
        raise error_cls("Article title cannot be empty.")
    return cleaned


def extract_clean_wiki_title(raw: str) -> str:
    """Extract a clean Wikipedia article title from either a raw title or pasted Wikipedia URL."""
    try:
        return _clean_and_validate_title_input(raw, WikiClientError)
    except WikiClientError:
        return raw.strip()


def _truncate_preview_description(raw: str, max_chars: int = 180) -> str:
    clean = strip_html_text(raw[:4096])
    if len(clean) <= max_chars:
        return clean
    trimmed = clean[: max_chars - 1].rsplit(" ", 1)[0].strip()
    return f"{trimmed or clean[: max_chars - 1]}…"


def _valid_thumb_dim(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 4000:
        return value
    return None


class MediaWikiClient:
    """Async MediaWiki Action API client locked to en.wikipedia.org."""

    ALLOWED_HOSTS: frozenset[str] = frozenset({"en.wikipedia.org"})

    def __init__(self, settings: Settings, http_client: httpx.AsyncClient | None = None) -> None:
        parsed = urlparse(settings.wiki_api_url)
        if parsed.scheme != "https" or parsed.hostname not in self.ALLOWED_HOSTS:
            raise ValueError("wiki_api_url must use HTTPS on en.wikipedia.org")
        self._settings = settings
        self._api_url = settings.wiki_api_url
        self._owns_client = http_client is None
        self._http = http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(settings.wiki_request_timeout_seconds),
            headers={"User-Agent": settings.wiki_user_agent},
            follow_redirects=False,
        )
        self._cache: _TTLCache[ArticleData] = _TTLCache(
            max_entries=settings.wiki_cache_max_entries,
            ttl_seconds=settings.wiki_cache_ttl_seconds,
        )
        self._search_cache: _TTLCache[list[dict[str, str]]] = _TTLCache(
            max_entries=200,
            ttl_seconds=300,
        )
        self._preview_cache: _TTLCache[ArticlePreview] = _TTLCache(
            max_entries=300,
            ttl_seconds=900,
        )

    async def close(self) -> None:
        if self._owns_client:
            await self._http.aclose()

    async def _request_json(self, params: dict[str, Any]) -> Any:
        action = str(params.get("action") or "unknown")
        max_attempts = self._settings.wiki_max_retries + 1
        for attempt in range(max_attempts):
            try:
                self._http.cookies.clear()
                response = await self._http.get(
                    self._api_url,
                    params=params,
                    headers={"User-Agent": self._settings.wiki_user_agent},
                )
                response.raise_for_status()
                if len(response.content) > self._settings.max_wiki_response_bytes:
                    raise WikiClientError("Wikipedia response exceeded size limit.")
                return response.json()
            except WikiClientError:
                raise
            except (httpx.HTTPError, ValueError) as exc:
                is_status_err = isinstance(exc, httpx.HTTPStatusError)
                status_code = exc.response.status_code if is_status_err else None
                retryable = (
                    status_code in _RETRYABLE_STATUS_CODES
                    if status_code is not None
                    else isinstance(exc, _RETRYABLE_EXCEPTIONS)
                )
                reason = f"HTTP {status_code}" if status_code is not None else type(exc).__name__
                if retryable and attempt + 1 < max_attempts:
                    delay = _retry_delay_seconds(
                        attempt,
                        self._settings.wiki_retry_backoff_seconds,
                        exc.response if is_status_err else None,
                    )
                    logger.warning(
                        "Wikipedia API %s failed with %s (attempt %d/%d); retrying in %.2fs",
                        action,
                        reason,
                        attempt + 1,
                        max_attempts,
                        delay,
                    )
                    if delay > 0:
                        await asyncio.sleep(delay)
                    continue
                logger.warning(
                    "Wikipedia API %s failed with %s after %d attempt(s)",
                    action,
                    reason,
                    attempt + 1,
                )
                raise WikiClientError("Failed to fetch data from Wikipedia.") from exc
            finally:
                self._http.cookies.clear()
        raise WikiClientError("Failed to fetch data from Wikipedia.")

    async def fetch_article(self, title: str) -> ArticleData:
        """Fetch, resolve redirects, sanitize, redact, and cache a Wikipedia article.

        Source: https://www.mediawiki.org/wiki/API:Parsing_wikitext
        """
        cleaned = _clean_and_validate_title_input(title, WikiClientError)

        norm_key = normalize_wiki_title(cleaned)
        cached = self._cache.get(norm_key)
        if cached is not None:
            return cached

        data = await self._request_json(
            {
                "action": "parse",
                "page": cleaned,
                "prop": "text|displaytitle",
                "redirects": "true",
                "disableeditsection": "true",
                "format": "json",
                "formatversion": "2",
            }
        )

        if not isinstance(data, dict) or "error" in data or "parse" not in data:
            raise WikiClientError(f"Wikipedia article not found: {cleaned}")

        parsed = data["parse"]
        canonical_title = str(parsed.get("title") or cleaned)
        display_title = str(parsed.get("displaytitle") or canonical_title)
        raw_html = str(parsed.get("text") or "")

        # Offload CPU-heavy BeautifulSoup/lxml parsing so large articles don't stall WebSockets
        article = await asyncio.to_thread(
            sanitize_wikipedia_html,
            canonical_title,
            display_title,
            raw_html,
        )
        canonical_key = normalize_wiki_title(canonical_title)
        self._cache.put(canonical_key, article)
        if norm_key != canonical_key:
            self._cache.put(norm_key, article)
        return article

    async def fetch_preview(self, title: str) -> ArticlePreview:
        """Fetch sanitized lead thumbnail and 1-line description for a Wikipedia article."""
        cleaned = _clean_and_validate_title_input(title, WikiNotFoundError)
        norm_key = normalize_wiki_title(cleaned)
        cached = self._preview_cache.get(norm_key)
        if cached is not None:
            return cached

        data = await self._request_json(
            {
                "action": "query",
                "titles": cleaned,
                "redirects": "1",
                "prop": "pageprops|pageimages|description|extracts",
                "ppprop": "displaytitle",
                "piprop": "thumbnail",
                "pithumbsize": "320",
                "exintro": "1",
                "explaintext": "1",
                "exsentences": "1",
                "format": "json",
                "formatversion": "2",
            }
        )
        if not isinstance(data, dict) or "error" in data or "query" not in data:
            raise WikiClientError("Failed to load article preview from Wikipedia.")

        pages = data["query"].get("pages") if isinstance(data["query"], dict) else None
        if not isinstance(pages, list) or not pages:
            raise WikiNotFoundError(f"Article not found on English Wikipedia: {cleaned}")

        page = pages[0]
        if page.get("missing") or page.get("invalid") or page.get("ns", 0) != 0:
            raise WikiNotFoundError(f"Article not found on English Wikipedia: {cleaned}")

        canonical_title = str(page.get("title") or cleaned)
        raw_display = str((page.get("pageprops") or {}).get("displaytitle") or canonical_title)
        display_title = strip_html_text(raw_display) or canonical_title

        raw_desc = str(page.get("description") or page.get("extract") or "")
        description = _truncate_preview_description(raw_desc)

        thumb_obj = page.get("thumbnail") if isinstance(page.get("thumbnail"), dict) else None
        thumb_url = sanitize_img_src(thumb_obj.get("source")) if thumb_obj else None
        thumb_w = _valid_thumb_dim(thumb_obj.get("width")) if thumb_obj and thumb_url else None
        thumb_h = _valid_thumb_dim(thumb_obj.get("height")) if thumb_obj and thumb_url else None

        preview = ArticlePreview(
            title=canonical_title,
            display_title=display_title,
            description=description,
            thumbnail_url=thumb_url,
            thumbnail_width=thumb_w,
            thumbnail_height=thumb_h,
        )
        canonical_key = normalize_wiki_title(canonical_title)
        self._preview_cache.put(canonical_key, preview)
        if norm_key != canonical_key:
            self._preview_cache.put(norm_key, preview)
        return preview

    async def search_titles(self, query: str, limit: int = 10) -> list[dict[str, str]]:
        """Autocomplete English Wikipedia main-namespace article titles.

        Source: https://www.mediawiki.org/wiki/API:Opensearch
        """
        cleaned = query.strip()
        if not cleaned:
            return []
        capped_limit = max(1, min(limit, 15))
        cache_key = f"{cleaned.lower()}:{capped_limit}"
        cached = self._search_cache.get(cache_key)
        if cached is not None:
            return cached

        data = await self._request_json(
            {
                "action": "opensearch",
                "search": cleaned,
                "namespace": "0",
                "limit": str(capped_limit),
                "format": "json",
            }
        )
        if not isinstance(data, list) or len(data) < 4:
            return []
        titles = data[1] if isinstance(data[1], list) else []
        urls = data[3] if isinstance(data[3], list) else []
        results: list[dict[str, str]] = []
        for idx, title in enumerate(titles):
            if isinstance(title, str):
                url = str(urls[idx]) if idx < len(urls) else ""
                results.append({"title": title, "url": url})
        self._search_cache.put(cache_key, results)
        return results

    async def validate_article(self, title: str) -> ArticleData:
        """Validate article existence, non-disambiguation, incoming links, and outgoing links.

        Source: https://www.mediawiki.org/wiki/API:Query
        """
        cleaned = _clean_and_validate_title_input(title, WikiEligibilityError)

        data = await self._request_json(
            {
                "action": "query",
                "titles": cleaned,
                "redirects": "1",
                "prop": "pageprops|linkshere",
                "ppprop": "disambiguation",
                "lhnamespace": "0",
                "lhlimit": str(self._settings.min_incoming_links),
                "format": "json",
                "formatversion": "2",
            }
        )

        pages = data.get("query", {}).get("pages", []) if isinstance(data, dict) else []
        if not pages or pages[0].get("missing"):
            raise WikiEligibilityError(f"Article not found on English Wikipedia: {cleaned}")

        page = pages[0]
        if page.get("ns", 0) != 0:
            raise WikiEligibilityError("Only main-namespace Wikipedia articles are eligible.")

        pageprops = page.get("pageprops") or {}
        if "disambiguation" in pageprops:
            raise WikiEligibilityError("Disambiguation pages are not eligible.")

        linkshere = page.get("linkshere") or []
        if len(linkshere) < self._settings.min_incoming_links:
            raise WikiEligibilityError(
                f"Article needs at least {self._settings.min_incoming_links} incoming links."
            )

        canonical_title = str(page.get("title") or cleaned)
        article = await self.fetch_article(canonical_title)
        if article.outgoing_link_count < self._settings.min_outgoing_links:
            raise WikiEligibilityError(
                f"Article needs at least {self._settings.min_outgoing_links} eligible "
                "outgoing body links."
            )
        return article

    async def fetch_random_eligible(
        self, max_attempts: int = 3, max_candidates: int = 8
    ) -> ArticleData:
        """Fetch a random English Wikipedia article passing all eligibility checks.

        Note: MediaWiki's prop=linkshere lhlimit is global across a multi-page batch, so
        we draw non-disambiguation random titles first and validate each candidate cleanly.
        Each candidate costs ~2 upstream calls plus a sanitize, so the total is capped
        (worst case ~3 + 2*8 calls instead of ~5 + 2*50).
        """
        candidates_tried = 0
        for _ in range(max_attempts):
            data = await self._request_json(
                {
                    "action": "query",
                    "generator": "random",
                    "grnnamespace": "0",
                    "grnfilterredir": "nonredirects",
                    "grnlimit": "10",
                    "prop": "pageprops",
                    "ppprop": "disambiguation",
                    "format": "json",
                    "formatversion": "2",
                }
            )
            pages = data.get("query", {}).get("pages", []) if isinstance(data, dict) else []
            for page in pages:
                if page.get("missing") or page.get("ns", 0) != 0:
                    continue
                if "disambiguation" in (page.get("pageprops") or {}):
                    continue
                candidate_title = str(page.get("title") or "")
                if not candidate_title:
                    continue
                if candidates_tried >= max_candidates:
                    break
                candidates_tried += 1
                try:
                    return await self.validate_article(candidate_title)
                except (WikiEligibilityError, WikiNotFoundError):
                    continue
            if candidates_tried >= max_candidates:
                break
        raise WikiClientError("Could not find an eligible random Wikipedia article. Try again.")

    async def fetch_target_aliases(self, canonical_title: str) -> set[str]:
        """Fetch canonical title plus incoming redirect aliases for accurate Match Point checks.

        Source: https://www.mediawiki.org/wiki/API:Redirects
        """
        aliases: set[str] = {normalize_wiki_title(canonical_title)}
        try:
            data = await self._request_json(
                {
                    "action": "query",
                    "titles": canonical_title,
                    "prop": "redirects",
                    "rdnamespace": "0",
                    "rdlimit": "500",
                    "format": "json",
                    "formatversion": "2",
                }
            )
        except WikiClientError:
            return aliases

        pages = data.get("query", {}).get("pages", []) if isinstance(data, dict) else []
        if pages:
            for redirect in pages[0].get("redirects") or []:
                redirect_title = redirect.get("title")
                if isinstance(redirect_title, str) and redirect_title.strip():
                    aliases.add(normalize_wiki_title(redirect_title))
        return aliases
