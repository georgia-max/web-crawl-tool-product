import httpx
import pytest
from helpers import NOW, body, client, make_settings

from brand_ranking import http
from brand_ranking.fetch import fetch_pages


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(http, "RETRY_WAIT_S", 0)


def result(url, text="words"):
    return {"id": url, "url": "https://elsewhere.com", "title": "T", "text": text}


async def test_fetch_matches_by_id_and_skips_failures():
    def handler(request):
        assert body(request)["text"] == {"maxCharacters": 200_000}
        return httpx.Response(200, json={"results": [result("https://a.com"), result("https://b.com", " ")]})

    urls = ["https://a.com", "https://b.com", "https://c.com"]
    pages = await fetch_pages(client(handler), make_settings(), urls, NOW)
    assert list(pages) == ["https://a.com"]
    assert (pages["https://a.com"].title, pages["https://a.com"].text) == ("T", "words")


async def test_fetch_batches_of_25_and_survives_one_bad_batch():
    urls = [f"https://a.com/{i}" for i in range(30)]

    def handler(request):
        batch = body(request)["urls"]
        if urls[29] in batch:
            return httpx.Response(500)
        return httpx.Response(200, json={"results": [result(u) for u in batch]})

    pages = await fetch_pages(client(handler), make_settings(), urls, NOW)
    assert list(pages) == urls[:25]
