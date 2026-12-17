"""Unit tests for the async MediaWiki client, LRU cache, and eligibility validator."""

from __future__ import annotations

import httpx
import pytest

from wiki_chase.config import Settings
from wiki_chase.wiki_client import (
    MediaWikiClient,
    WikiClientError,
    WikiEligibilityError,
)


def _make_links_html(count: int) -> str:
    links = " ".join(f'<a href="/wiki/Target_{i}">Target {i}</a>' for i in range(count))
    return f'<div class="mw-parser-output"><p><b>Sample</b> links: {links}</p></div>'


@pytest.mark.asyncio
async def test_fetch_article_caches_and_resolves_redirects() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.url.host == "en.wikipedia.org"
        assert "WikiChase" in request.headers["user-agent"]
        return httpx.Response(
            200,
            json={
                "parse": {
                    "title": "Banana",
                    "displaytitle": "Banana",
                    "text": _make_links_html(12),
                }
            },
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as http_client:
        client = MediaWikiClient(Settings(), http_client=http_client)
        first = await client.fetch_article("Bananas")
        second = await client.fetch_article("Banana")
        third = await client.fetch_article("Bananas")

    assert first.canonical_title == "Banana"
    assert second.canonical_title == "Banana"
    assert third.canonical_title == "Banana"
    assert first.outgoing_link_count == 12
    assert calls == 1


@pytest.mark.asyncio
async def test_validate_article_rejects_disambiguation_and_low_links() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        if params.get("action") == "query":
            title = params.get("titles", "")
            if title == "Mercury":
                return httpx.Response(
                    200,
                    json={
                        "query": {
                            "pages": [
                                {
                                    "ns": 0,
                                    "title": "Mercury",
                                    "pageprops": {"disambiguation": ""},
                                    "linkshere": [{"pageid": i} for i in range(10)],
                                }
                            ]
                        }
                    },
                )
            if title == "Orphan":
                return httpx.Response(
                    200,
                    json={
                        "query": {
                            "pages": [
                                {
                                    "ns": 0,
                                    "title": "Orphan",
                                    "linkshere": [{"pageid": 1}],
                                }
                            ]
                        }
                    },
                )
            return httpx.Response(
                200,
                json={
                    "query": {
                        "pages": [
                            {
                                "ns": 0,
                                "title": title,
                                "linkshere": [{"pageid": i} for i in range(10)],
                            }
                        ]
                    }
                },
            )
        if params.get("action") == "parse":
            page = params.get("page", "")
            count = 2 if page == "Stub" else 12
            return httpx.Response(
                200,
                json={
                    "parse": {
                        "title": page,
                        "displaytitle": page,
                        "text": _make_links_html(count),
                    }
                },
            )
        return httpx.Response(400)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as http_client:
        client = MediaWikiClient(Settings(), http_client=http_client)

        with pytest.raises(WikiEligibilityError, match="(?i)disambiguation"):
            await client.validate_article("Mercury")

        with pytest.raises(WikiEligibilityError, match="incoming"):
            await client.validate_article("Orphan")

        with pytest.raises(WikiEligibilityError, match="outgoing"):
            await client.validate_article("Stub")

        valid = await client.validate_article("Banana")
        assert valid.canonical_title == "Banana"


@pytest.mark.asyncio
async def test_fetch_target_aliases_and_search_and_random() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        action = params.get("action")
        if action == "opensearch":
            return httpx.Response(
                200,
                json=[
                    "ban",
                    ["Banana", "Band"],
                    ["", ""],
                    [
                        "https://en.wikipedia.org/wiki/Banana",
                        "https://en.wikipedia.org/wiki/Band",
                    ],
                ],
            )
        if action == "query" and params.get("prop") == "redirects":
            return httpx.Response(
                200,
                json={
                    "query": {
                        "pages": [
                            {
                                "title": "Banana",
                                "redirects": [{"title": "Bananas"}, {"title": "Musa fruit"}],
                            }
                        ]
                    }
                },
            )
        if action == "query" and params.get("generator") == "random":
            return httpx.Response(
                200,
                json={
                    "query": {
                        "pages": [
                            {"ns": 0, "title": "Tiny"},
                            {"ns": 0, "title": "Switzerland"},
                        ]
                    }
                },
            )
        if action == "query" and params.get("prop") == "pageprops|linkshere":
            t = params.get("titles", "")
            links = [{"pageid": 1}] if t == "Tiny" else [{"pageid": i} for i in range(10)]
            return httpx.Response(
                200,
                json={"query": {"pages": [{"ns": 0, "title": t, "linkshere": links}]}},
            )
        if action == "parse":
            return httpx.Response(
                200,
                json={
                    "parse": {
                        "title": "Switzerland",
                        "displaytitle": "Switzerland",
                        "text": _make_links_html(15),
                    }
                },
            )
        return httpx.Response(500)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as http_client:
        client = MediaWikiClient(Settings(), http_client=http_client)

        results = await client.search_titles("ban")
        assert [r["title"] for r in results] == ["Banana", "Band"]

        aliases = await client.fetch_target_aliases("Banana")
        assert aliases == {"banana", "bananas", "musa fruit"}

        random_article = await client.fetch_random_eligible()
        assert random_article.canonical_title == "Switzerland"


@pytest.mark.asyncio
async def test_upstream_failure_raises_wiki_client_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="Service Unavailable")

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as http_client:
        client = MediaWikiClient(Settings(), http_client=http_client)
        with pytest.raises(WikiClientError):
            await client.fetch_article("Banana")


@pytest.mark.asyncio
async def test_ssrf_host_allowlist_and_illegal_title_chars_rejected() -> None:
    with pytest.raises(ValueError, match="en.wikipedia.org"):
        MediaWikiClient(Settings(wiki_api_url="http://en.wikipedia.org/w/api.php"))

    with pytest.raises(ValueError, match="en.wikipedia.org"):
        MediaWikiClient(Settings(wiki_api_url="https://evil.example/w/api.php"))

    transport = httpx.MockTransport(lambda _req: httpx.Response(500))
    async with httpx.AsyncClient(transport=transport) as http_client:
        client = MediaWikiClient(Settings(), http_client=http_client)
        with pytest.raises(WikiEligibilityError, match="unsupported characters"):
            await client.validate_article("Roger Federer|Banana")
        with pytest.raises(WikiClientError, match="unsupported characters"):
            await client.fetch_article("Bad<Title>")


@pytest.mark.asyncio
async def test_validate_article_accepts_english_wikipedia_urls_and_rejects_other_urls() -> None:
    seen_titles: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        if params.get("action") == "query":
            title = params.get("titles", "")
            seen_titles.append(title)
            return httpx.Response(
                200,
                json={
                    "query": {
                        "pages": [
                            {
                                "ns": 0,
                                "title": title,
                                "linkshere": [{"pageid": i} for i in range(10)],
                            }
                        ]
                    }
                },
            )
        if params.get("action") == "parse":
            page = params.get("page", "")
            return httpx.Response(
                200,
                json={
                    "parse": {
                        "title": page,
                        "displaytitle": page,
                        "text": _make_links_html(12),
                    }
                },
            )
        return httpx.Response(400)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as http_client:
        client = MediaWikiClient(Settings(), http_client=http_client)

        rome = await client.validate_article("https://en.wikipedia.org/wiki/Ancient_Rome")
        seville = await client.validate_article("https://en.m.wikipedia.org/wiki/Seville#History")
        cafe = await client.validate_article("https://en.wikipedia.org/wiki/Caf%C3%A9?oldid=123")

        assert rome.canonical_title == "Ancient Rome"
        assert seville.canonical_title == "Seville"
        assert cafe.canonical_title == "Café"
        assert seen_titles == ["Ancient Rome", "Seville", "Café"]

        with pytest.raises(WikiEligibilityError, match="English Wikipedia"):
            await client.validate_article("https://fr.wikipedia.org/wiki/Rome")
        with pytest.raises(WikiEligibilityError, match="English Wikipedia"):
            await client.validate_article("https://example.com/wiki/Seville")


@pytest.mark.asyncio
async def test_fake_wiki_client_custom_html_empty_pages_and_redirects() -> None:
    from tests.fakes import FakeWikiClient

    fake = FakeWikiClient(
        pages={},
        redirects={},
        custom_html={
            "Ancient Rome": (
                "<div class='mw-parser-output'>"
                "<p><a href='/wiki/Italy'>Italy</a> and <a href='/wiki/Italy'>Italian</a>.</p>"
                "<h2>History</h2><p><a href='/wiki/Roman_Senate'>Senate</a></p>"
                "</div>"
            ),
            "Italy": (
                "<div class='mw-parser-output'><p><a href='/wiki/Ancient_Rome'>Rome</a></p></div>"
            ),
        },
    )
    assert [r["title"] for r in await fake.search_titles("rome")] == ["Ancient Rome"]
    art = await fake.fetch_article("ancient_rome")
    assert art.canonical_title == "Ancient Rome"
    assert art.outgoing_link_count == 3
    assert len(art.normalized_targets) == 2
    assert [(s.section_id, s.title) for s in art.link_sections] == [
        ("sec-overview", "Overview"),
        ("sec-1", "History"),
    ]
    validated = await fake.validate_article("Ancient Rome")
    assert validated.canonical_title == "Ancient Rome"
    rand = await fake.fetch_random_eligible()
    assert rand.canonical_title in {"Ancient Rome", "Italy"}


@pytest.mark.asyncio
async def test_fetch_preview_sanitizes_thumbnail_description_errors_and_caches() -> None:
    from wiki_chase.wiki_client import WikiNotFoundError

    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        params = dict(request.url.params)
        assert params.get("action") == "query"
        title = params.get("titles", "")
        if title == "MaxLagPage":
            return httpx.Response(200, json={"error": {"code": "maxlag", "info": "Lagging"}})
        if title == "MissingPage":
            return httpx.Response(
                200, json={"query": {"pages": [{"title": title, "missing": True}]}}
            )
        if title == "Special:Random":
            return httpx.Response(
                200, json={"query": {"pages": [{"title": title, "invalid": True}]}}
            )
        if title == "Talk:Banana":
            return httpx.Response(200, json={"query": {"pages": [{"ns": 1, "title": title}]}})
        if title == "EmptyPages":
            return httpx.Response(200, json={"query": {"pages": []}})
        if title == "LongDesc":
            long_sentence = " ".join(["encyclopedia"] * 30)
            return httpx.Response(
                200,
                json={
                    "query": {
                        "pages": [
                            {
                                "ns": 0,
                                "title": "LongDesc",
                                "pageprops": {"displaytitle": "H<sub>2</sub>O"},
                                "description": long_sentence,
                                "thumbnail": {
                                    "source": "https://upload.wikimedia.org/wikipedia/commons/a.jpg",
                                    "width": True,
                                    "height": 5000,
                                },
                            }
                        ]
                    }
                },
            )
        if title == "EvilThumb":
            return httpx.Response(
                200,
                json={
                    "query": {
                        "pages": [
                            {
                                "ns": 0,
                                "title": "EvilThumb",
                                "extract": "<b>Fallback</b> extract sentence for preview.",
                                "thumbnail": {
                                    "source": "https://evil.example/a.jpg",
                                    "width": 320,
                                    "height": 200,
                                },
                            }
                        ]
                    }
                },
            )
        return httpx.Response(
            200,
            json={
                "query": {
                    "pages": [
                        {
                            "ns": 0,
                            "title": "Homo sapiens",
                            "pageprops": {"displaytitle": "<i>Homo sapiens</i>"},
                            "description": "Species of primate",
                            "thumbnail": {
                                "source": "https://upload.wikimedia.org/wikipedia/commons/thumb/a.jpg",
                                "width": 320,
                                "height": 240,
                            },
                        }
                    ]
                }
            },
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as http_client:
        client = MediaWikiClient(Settings(), http_client=http_client)

        preview = await client.fetch_preview("https://en.wikipedia.org/wiki/Homo_sapiens")
        cached = await client.fetch_preview("Homo sapiens")
        assert preview.title == "Homo sapiens"
        assert preview.display_title == "Homo sapiens"
        assert preview.description == "Species of primate"
        assert preview.thumbnail_url == "https://upload.wikimedia.org/wikipedia/commons/thumb/a.jpg"
        assert preview.thumbnail_width == 320
        assert preview.thumbnail_height == 240
        assert cached == preview
        assert calls == 1

        # Evil thumbnail host stripped to None; extract fallback stripped of HTML tags
        fallback = await client.fetch_preview("EvilThumb")
        assert fallback.thumbnail_url is None
        assert fallback.thumbnail_width is None
        assert fallback.thumbnail_height is None
        assert fallback.description == "Fallback extract sentence for preview."

        # Missing / invalid / non-ns0 / pipe / control-char / #-only / empty -> WikiNotFoundError
        for bad_title in (
            "MissingPage",
            "Special:Random",
            "Talk:Banana",
            "EmptyPages",
            "A|B",
            "Bad\x07Title",
            "#section-only",
            "   ",
        ):
            with pytest.raises(WikiNotFoundError):
                await client.fetch_preview(bad_title)

        # >180-char description truncates at word boundary; inline displaytitle stays unsplit;
        # boolean / out-of-range thumbnail dims coerce to None while valid Wikimedia URL stays
        long_p = await client.fetch_preview("LongDesc")
        assert long_p.display_title == "H2O"
        assert len(long_p.description) <= 180 and long_p.description.endswith("…")
        assert long_p.thumbnail_url == "https://upload.wikimedia.org/wikipedia/commons/a.jpg"
        assert long_p.thumbnail_width is None
        assert long_p.thumbnail_height is None

        # HTTP-200 MediaWiki API error -> plain WikiClientError (502), NOT WikiNotFoundError (404)
        with pytest.raises(WikiClientError) as exc_info:
            await client.fetch_preview("MaxLagPage")
        assert not isinstance(exc_info.value, WikiNotFoundError)


@pytest.mark.asyncio
async def test_request_retries_on_transient_timeout_and_succeeds() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls < 3:
            raise httpx.ReadTimeout("upstream timed out", request=request)
        return httpx.Response(
            200,
            json={
                "parse": {
                    "title": "Rome",
                    "displaytitle": "Rome",
                    "text": _make_links_html(12),
                }
            },
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as http_client:
        client = MediaWikiClient(
            Settings(wiki_max_retries=2, wiki_retry_backoff_seconds=0.0),
            http_client=http_client,
        )
        article = await client.fetch_article("Rome")

    assert article.canonical_title == "Rome"
    assert calls == 3


@pytest.mark.asyncio
async def test_request_retries_on_transient_status_and_protocol_error() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(503, text="Service Unavailable")
        if calls == 2:
            raise httpx.RemoteProtocolError("Server disconnected without sending a response")
        return httpx.Response(
            200,
            json={
                "query": {
                    "pages": [
                        {
                            "ns": 0,
                            "title": "Rome",
                            "description": "Capital city of Italy",
                        }
                    ]
                }
            },
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as http_client:
        client = MediaWikiClient(
            Settings(wiki_max_retries=2, wiki_retry_backoff_seconds=0.0),
            http_client=http_client,
        )
        preview = await client.fetch_preview("Rome")

    assert preview.title == "Rome"
    assert preview.description == "Capital city of Italy"
    assert calls == 3


@pytest.mark.asyncio
async def test_request_does_not_retry_non_retryable_4xx_and_logs_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(403, text="Forbidden")

    transport = httpx.MockTransport(handler)
    with caplog.at_level("WARNING", logger="wiki_chase.wiki_client"):
        async with httpx.AsyncClient(transport=transport) as http_client:
            client = MediaWikiClient(
                Settings(wiki_max_retries=2, wiki_retry_backoff_seconds=0.0),
                http_client=http_client,
            )
            with pytest.raises(WikiClientError):
                await client.fetch_article("Rome")

    assert calls == 1
    assert any("403" in rec.message and "parse" in rec.message for rec in caplog.records)


@pytest.mark.asyncio
async def test_request_does_not_persist_wikimedia_cookies_across_requests() -> None:
    seen_cookie_headers: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_cookie_headers.append(request.headers.get("cookie"))
        return httpx.Response(
            200,
            headers={"Set-Cookie": "WMF-Uniq=session-token; Path=/; Secure; HttpOnly"},
            json=["q", ["Rome"], [""], ["https://en.wikipedia.org/wiki/Rome"]],
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as http_client:
        client = MediaWikiClient(
            Settings(wiki_max_retries=0, wiki_retry_backoff_seconds=0.0),
            http_client=http_client,
        )
        await client.search_titles("rom")
        await client.search_titles("rome")

    assert seen_cookie_headers == [None, None]


@pytest.mark.asyncio
async def test_retry_delay_honors_and_caps_retry_after_and_exponential_backoff(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorded_delays: list[float] = []

    async def fake_sleep(delay: float) -> None:
        recorded_delays.append(delay)

    monkeypatch.setattr("wiki_chase.wiki_client.asyncio.sleep", fake_sleep)

    responses = iter(
        [
            httpx.Response(429, headers={"Retry-After": "1.25"}, text="Too Many Requests"),
            httpx.Response(429, headers={"Retry-After": "99"}, text="Too Many Requests"),
            httpx.Response(503, headers={"Retry-After": "-5"}, text="Service Unavailable"),
            httpx.Response(
                503,
                headers={"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"},
                text="Service Unavailable",
            ),
            httpx.Response(
                200,
                json={
                    "parse": {
                        "title": "Rome",
                        "displaytitle": "Rome",
                        "text": _make_links_html(12),
                    }
                },
            ),
        ]
    )

    transport = httpx.MockTransport(lambda _req: next(responses))
    async with httpx.AsyncClient(transport=transport) as http_client:
        client = MediaWikiClient(
            Settings(wiki_max_retries=4, wiki_retry_backoff_seconds=0.3),
            http_client=http_client,
        )
        article = await client.fetch_article("Rome")

    assert article.canonical_title == "Rome"
    assert recorded_delays == [1.25, 2.0, pytest.approx(1.2), 2.0]

    # Even with wiki_retry_backoff_seconds=0.0, an explicit Retry-After on 429 must be honored.
    recorded_delays.clear()
    zero_backoff_responses = iter(
        [
            httpx.Response(429, headers={"Retry-After": "0.75"}, text="Too Many Requests"),
            httpx.Response(
                200,
                json={
                    "parse": {
                        "title": "Paris",
                        "displaytitle": "Paris",
                        "text": _make_links_html(12),
                    }
                },
            ),
        ]
    )
    transport_zero = httpx.MockTransport(lambda _req: next(zero_backoff_responses))
    async with httpx.AsyncClient(transport=transport_zero) as http_client:
        client_zero = MediaWikiClient(
            Settings(wiki_max_retries=1, wiki_retry_backoff_seconds=0.0),
            http_client=http_client,
        )
        paris = await client_zero.fetch_article("Paris")

    assert paris.canonical_title == "Paris"
    assert recorded_delays == [0.75]


@pytest.mark.asyncio
async def test_fetch_random_eligible_aborts_immediately_on_upstream_failure() -> None:
    calls = 0
    queried_candidates: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        params = dict(request.url.params)
        if params.get("generator") == "random":
            return httpx.Response(
                200,
                json={
                    "query": {
                        "pages": [
                            {"ns": 0, "title": "Orphan_1"},
                            {"ns": 0, "title": "Outage_2"},
                            {"ns": 0, "title": "Untouched_3"},
                            {"ns": 0, "title": "Untouched_4"},
                        ]
                    }
                },
            )
        title = params.get("titles", "")
        queried_candidates.append(title)
        if title == "Orphan_1":
            return httpx.Response(
                200,
                json={
                    "query": {"pages": [{"ns": 0, "title": title, "linkshere": [{"pageid": 1}]}]}
                },
            )
        return httpx.Response(503, text="Service Unavailable")

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as http_client:
        client = MediaWikiClient(
            Settings(wiki_max_retries=2, wiki_retry_backoff_seconds=0.0),
            http_client=http_client,
        )
        with pytest.raises(WikiClientError):
            await client.fetch_random_eligible()

    # 1 random draw + 1 ineligible candidate check + 3 attempts on Outage_2 = 5 calls total
    assert queried_candidates == ["Orphan_1", "Outage_2", "Outage_2", "Outage_2"]
    assert calls == 5
