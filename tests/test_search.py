from datetime import UTC, datetime

import httpx
import pytest
from helpers import NOW, body, client, make_settings

from brand_ranking import http
from brand_ranking.search import SearchFailed, find_pages, parse_date, queries

SERPER = "google.serper.dev"


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(http, "RETRY_WAIT_S", 0)


def serper(*links):
    return httpx.Response(
        200, json={"organic": [{"link": u, "title": "T", "position": i + 1} for i, u in enumerate(links)]}
    )


def exa(*urls):
    return httpx.Response(200, json={"results": [{"url": u, "title": "T"} for u in urls]})


def test_ten_distinct_queries_contain_the_brand():
    assert len(set(queries("New Balance"))) == 10
    assert all("New Balance" in q for q in queries("New Balance"))


async def test_requests_cover_the_last_90_days():
    sent = {}

    def handler(request):
        sent[request.url.host] = (request.headers, body(request))
        return serper() if request.url.host == SERPER else exa()

    assert await find_pages(client(handler), make_settings(), "Nike", NOW) == ([], [])
    headers, serper_body = sent[SERPER]
    assert headers["X-API-KEY"] == "s"
    assert serper_body["tbs"] == "cdr:1,cd_min:9/23/2026,cd_max:12/22/2026"
    headers, exa_body = sent["api.exa.ai"]
    assert headers["x-api-key"] == "e"
    assert exa_body["startPublishedDate"] == "2026-09-23T12:00:00.000Z"
    assert exa_body["numResults"] == 10


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Nov 12, 2026", datetime(2026, 11, 12, tzinfo=UTC)),
        ("3 days ago", datetime(2026, 12, 19, 12, tzinfo=UTC)),
        ("2026-11-12T08:30:00.000Z", datetime(2026, 11, 12, 8, 30, tzinfo=UTC)),
        ("2026-11-12", datetime(2026, 11, 12, tzinfo=UTC)),
        ("Jan 5, 2027", None),
        ("soon", None),
        (None, None),
    ],
)
def test_parse_date(text, expected):
    assert parse_date(text, NOW) == expected


async def test_one_provider_down_gives_warning():
    def handler(request):
        return serper("https://a.com/1") if request.url.host == SERPER else httpx.Response(500)

    hits, warnings = await find_pages(client(handler), make_settings(), "Nike", NOW)
    assert {h.provider for h in hits} == {"serper"}
    assert warnings == ["Exa failed on 10 of 10 queries"]


async def test_both_providers_down_raises():
    with pytest.raises(SearchFailed):
        await find_pages(client(lambda r: httpx.Response(500)), make_settings(), "Nike", NOW)


async def test_hits_have_clean_urls():
    def handler(request):
        if request.url.host == SERPER:
            return serper("http://a.com/x/?utm_source=z", "mailto:a@b.com")
        return exa("https://b.com/y")

    hits, _ = await find_pages(client(handler), make_settings(), "Nike", NOW)
    assert {(h.provider, h.url, h.position) for h in hits} == {
        ("serper", "https://a.com/x", 1),
        ("exa", "https://b.com/y", 1),
    }


async def test_google_redirect_links_are_dropped_with_a_warning():
    # The real address is hidden and the link changes on every search.
    def handler(request):
        if request.url.host == SERPER:
            return serper("https://www.google.com/goto?url=CAES", "https://a.com/1")
        return exa("https://b.com/y")

    hits, warnings = await find_pages(client(handler), make_settings(), "Nike", NOW)
    assert {h.url for h in hits} == {"https://a.com/1", "https://b.com/y"}
    assert warnings == ["Serper hid the address of 10 of 20 results"]


async def test_malformed_reply_counts_as_a_failed_query():
    def handler(request):
        if request.url.host == SERPER:
            return serper("https://a.com/1")
        return httpx.Response(200, text="<html>busy</html>")

    _, warnings = await find_pages(client(handler), make_settings(), "Nike", NOW)
    assert warnings == ["Exa failed on 10 of 10 queries"]


async def test_characters_that_cannot_be_stored_are_removed():
    reply = httpx.Response(200, text='{"a": [{"text": "Pega\\ud800sus\\u0000 42 \\ud83d\\udc5f"}]}')
    got = await http.post_json(client(lambda r: reply), "https://x.com", {}, {})
    assert got == {"a": [{"text": "Pegasus 42 \U0001f45f"}]}


async def test_retries_once_on_429():
    replies = [httpx.Response(429), httpx.Response(200, json={"ok": True})]
    got = await http.post_json(client(lambda r: replies.pop(0)), "https://x.com", {}, {})
    assert got == {"ok": True}
    assert replies == []
