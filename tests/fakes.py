"""Deterministic in-memory fake Wikipedia client for fast unit and integration tests."""

from __future__ import annotations

from wiki_chase.models import ArticleData, ArticlePreview
from wiki_chase.wiki_client import (
    WikiClientError,
    WikiEligibilityError,
    WikiNotFoundError,
    _clean_and_validate_title_input,
)
from wiki_chase.wiki_sanitizer import normalize_wiki_title, sanitize_wikipedia_html


class FakeWikiClient:
    """In-memory Wikipedia client with deterministic graph, redirects, and error injection."""

    def __init__(
        self,
        pages: dict[str, list[str]] | None = None,
        redirects: dict[str, str] | None = None,
        disambiguations: set[str] | None = None,
        incoming_counts: dict[str, int] | None = None,
        custom_html: dict[str, str] | None = None,
        min_outgoing_links: int = 1,
        min_incoming_links: int = 1,
    ) -> None:
        default_pages = {
            "Roger Federer": ["Switzerland", "Tennis", "Basel"],
            "Switzerland": ["Europe", "Alps", "Banana", "Roger Federer"],
            "Tennis": ["Sport", "Ball", "Yellow"],
            "Yellow": ["Color", "Bananas"],
            "Basel": ["Switzerland"],
            "Europe": ["Switzerland", "Fruit"],
            "Fruit": ["Banana", "Apple"],
            "Banana": ["Fruit", "Plant", "Tropical"],
            "Apple": ["Fruit"],
            "Sport": ["Tennis"],
            "Ball": ["Tennis"],
            "Alps": ["Switzerland"],
            "Plant": ["Banana"],
            "Tropical": ["Banana"],
            "Color": ["Yellow"],
            "Dead End": [],
        }
        self.pages: dict[str, list[str]] = pages if pages is not None else default_pages
        self.custom_html: dict[str, str] = custom_html if custom_html is not None else {}
        # Map alias -> canonical title
        self.redirects: dict[str, str] = (
            redirects if redirects is not None else {"Bananas": "Banana"}
        )
        self.disambiguations: set[str] = disambiguations or set()
        self.incoming_counts: dict[str, int] = incoming_counts or {}
        self.min_outgoing_links = min_outgoing_links
        self.min_incoming_links = min_incoming_links
        self.fail_on_titles: set[str] = set()
        self._random_index = 0

    def _all_titles(self) -> list[str]:
        seen: list[str] = []
        seen_norms: set[str] = set()
        for title in (*self.pages.keys(), *self.custom_html.keys()):
            norm = normalize_wiki_title(title)
            if norm not in seen_norms:
                seen_norms.add(norm)
                seen.append(title)
        return seen

    def _lookup_custom_html(self, canonical: str) -> str | None:
        if canonical in self.custom_html:
            return self.custom_html[canonical]
        norm = normalize_wiki_title(canonical)
        for key, html in self.custom_html.items():
            if normalize_wiki_title(key) == norm:
                return html
        return None

    def _resolve_canonical(
        self, title: str, error_cls: type[WikiClientError] = WikiClientError
    ) -> str:
        cleaned = _clean_and_validate_title_input(title, error_cls)
        norm = normalize_wiki_title(cleaned)
        for alias, target in self.redirects.items():
            if normalize_wiki_title(alias) == norm:
                return target
        for page_title in self._all_titles():
            if normalize_wiki_title(page_title) == norm:
                return page_title
        raise error_cls(f"Article not found: {cleaned}")

    async def fetch_article(self, title: str) -> ArticleData:
        if title in self.fail_on_titles or normalize_wiki_title(title) in self.fail_on_titles:
            raise WikiClientError(f"Simulated upstream failure for {title}")
        canonical = self._resolve_canonical(title)
        custom_raw = self._lookup_custom_html(canonical)
        if custom_raw is not None:
            raw_html = custom_raw
        else:
            links = self.pages[canonical]
            link_html = " ".join(f'<a href="/wiki/{t.replace(" ", "_")}">{t}</a>' for t in links)
            raw_html = (
                '<div class="mw-parser-output">'
                f"<p><b>{canonical}</b> is an encyclopedia article connected to {link_html}.</p>"
                "</div>"
            )
        return sanitize_wikipedia_html(
            canonical_title=canonical,
            display_title=canonical,
            raw_html=raw_html,
        )

    async def fetch_preview(self, title: str) -> ArticlePreview:
        cleaned = _clean_and_validate_title_input(title, WikiNotFoundError)
        if cleaned in self.fail_on_titles or normalize_wiki_title(cleaned) in self.fail_on_titles:
            raise WikiClientError(f"Simulated upstream failure for {cleaned}")
        try:
            canonical = self._resolve_canonical(cleaned)
        except WikiClientError as exc:
            raise WikiNotFoundError(str(exc)) from exc
        links = self.pages.get(canonical, [])
        sample = ", ".join(links[:3]) if links else "related topics"
        thumb = (
            "https://upload.wikimedia.org/wikipedia/commons/thumb/4/4c/Bananas.jpg/250px-Bananas.jpg"
            if canonical == "Banana"
            else None
        )
        return ArticlePreview(
            title=canonical,
            display_title=canonical,
            description=f"Encyclopedia article covering {canonical} ({sample}).",
            thumbnail_url=thumb,
            thumbnail_width=320 if thumb else None,
            thumbnail_height=213 if thumb else None,
        )

    async def search_titles(self, query: str, limit: int = 10) -> list[dict[str, str]]:
        q = query.strip().lower()
        if not q:
            return []
        matches = [
            {
                "title": title,
                "url": f"https://en.wikipedia.org/wiki/{title.replace(' ', '_')}",
            }
            for title in self._all_titles()
            if q in title.lower()
        ]
        return matches[:limit]

    async def validate_article(self, title: str) -> ArticleData:
        canonical = self._resolve_canonical(title, WikiEligibilityError)
        if canonical in self.disambiguations:
            raise WikiEligibilityError("Disambiguation pages are not eligible.")
        incoming = self.incoming_counts.get(canonical, self.min_incoming_links)
        if incoming < self.min_incoming_links:
            raise WikiEligibilityError("Article does not have enough incoming links.")
        article = await self.fetch_article(canonical)
        if article.outgoing_link_count < self.min_outgoing_links:
            raise WikiEligibilityError("Article does not have enough outgoing links.")
        return article

    async def fetch_random_eligible(self) -> ArticleData:
        eligible_titles: list[str] = []
        for title in self._all_titles():
            if title in self.disambiguations:
                continue
            if self.incoming_counts.get(title, self.min_incoming_links) < self.min_incoming_links:
                continue
            art = await self.fetch_article(title)
            if art.outgoing_link_count >= self.min_outgoing_links:
                eligible_titles.append(title)
        if not eligible_titles:
            raise WikiClientError("No eligible random articles available.")
        choice = eligible_titles[self._random_index % len(eligible_titles)]
        self._random_index += 1
        return await self.fetch_article(choice)

    async def fetch_target_aliases(self, canonical_title: str) -> set[str]:
        aliases = {normalize_wiki_title(canonical_title)}
        for alias, target in self.redirects.items():
            if normalize_wiki_title(target) == normalize_wiki_title(canonical_title):
                aliases.add(normalize_wiki_title(alias))
        return aliases
