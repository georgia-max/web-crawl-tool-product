"""Gets the text of pages we have not read before."""

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime

import httpx

from brand_ranking.http import post_json
from brand_ranking.search import REQUESTS_AT_ONCE, parse_date
from brand_ranking.settings import Settings

log = logging.getLogger(__name__)

BATCH = 25
MAX_CHARACTERS = 200_000  # bounds the cost of a rare huge page


@dataclass(frozen=True)
class Page:
    title: str | None
    text: str
    published_at: datetime | None


async def fetch_pages(
    client: httpx.AsyncClient, settings: Settings, urls: list[str], now: datetime
) -> dict[str, Page]:
    """Pages that could not be fetched, or have no text, are missing from the result."""
    limit = asyncio.Semaphore(REQUESTS_AT_ONCE)

    async def one(batch: list[str]) -> dict[str, Page]:
        async with limit:
            try:
                data = await post_json(
                    client,
                    "https://api.exa.ai/contents",
                    {"x-api-key": settings.exa_api_key.get_secret_value()},
                    {"urls": batch, "text": {"maxCharacters": MAX_CHARACTERS}},
                )
                return {
                    r["id"]: Page(r.get("title"), r["text"], parse_date(r.get("publishedDate"), now))
                    for r in data.get("results", [])
                    if (r.get("text") or "").strip()
                }
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
                log.warning("fetching %d pages failed: %s", len(batch), type(error).__name__)
                return {}

    batches = [urls[i : i + BATCH] for i in range(0, len(urls), BATCH)]
    return {url: page for pages in await asyncio.gather(*map(one, batches)) for url, page in pages.items()}
