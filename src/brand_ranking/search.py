"""Finds pages that may mention a brand's products."""

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import httpx

from brand_ranking.http import post_json
from brand_ranking.settings import Settings
from brand_ranking.urls import clean_url

log = logging.getLogger(__name__)

Provider = Literal["serper", "exa"]
RESULTS_PER_QUERY = 10  # Serper returns 10 even when asked for more
REQUESTS_AT_ONCE = 5

_TEMPLATES = (
    "{b} review",
    "best {b} products",
    "new {b} release",
    "{b} launch",
    "{b} product news",
    "{b} most popular",
    "{b} vs",
    "{b} hands-on",
    "{b} sale",
    "{b} trends",
)
# Serper sends these for most results when a date filter is set. They hide the real
# address and change on every search, so the same page would be stored again and again.
_REDIRECT = "https://www.google.com/goto?"
_AGO = re.compile(r"(\d+) (minute|hour|day|week|month)s? ago")
_UNIT = {
    "minute": timedelta(minutes=1),
    "hour": timedelta(hours=1),
    "day": timedelta(days=1),
    "week": timedelta(weeks=1),
    "month": timedelta(days=30),
}


class SearchFailed(Exception):
    """Both providers failed on every query."""


@dataclass(frozen=True)
class Hit:
    url: str
    title: str | None
    published_at: datetime | None
    provider: Provider
    query: str
    position: int


def queries(brand: str) -> list[str]:
    return [t.format(b=brand) for t in _TEMPLATES]


def parse_date(value: str | None, now: datetime) -> datetime | None:
    """Unknown and future dates give None, so the page counts from when we first saw it."""
    if not value:
        return None
    if ago := _AGO.fullmatch(value.strip().lower()):
        return now - int(ago[1]) * _UNIT[ago[2]]
    try:
        date = datetime.fromisoformat(value)
    except ValueError:
        try:
            date = datetime.strptime(value, "%b %d, %Y")
        except ValueError:
            return None
    if date.tzinfo is None:
        date = date.replace(tzinfo=UTC)
    return date if date <= now else None


async def find_pages(
    client: httpx.AsyncClient, settings: Settings, brand: str, now: datetime
) -> tuple[list[Hit], list[str]]:
    since = now - timedelta(days=settings.window_days)

    def day(d: datetime) -> str:
        return f"{d.month}/{d.day}/{d.year}"

    async def serper(query: str) -> list[dict[str, Any]]:
        data = await post_json(
            client,
            "https://google.serper.dev/search",
            {"X-API-KEY": settings.serper_api_key.get_secret_value()},
            {
                "q": query,
                "num": RESULTS_PER_QUERY,
                "tbs": f"cdr:1,cd_min:{day(since)},cd_max:{day(now)}",
            },
        )
        return [
            {"url": r["link"], "title": r.get("title"), "date": r.get("date")}
            for r in data.get("organic", [])
        ]

    async def exa(query: str) -> list[dict[str, Any]]:
        data = await post_json(
            client,
            "https://api.exa.ai/search",
            {"x-api-key": settings.exa_api_key.get_secret_value()},
            {
                "query": query,
                "type": "auto",
                "numResults": RESULTS_PER_QUERY,
                "startPublishedDate": since.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            },
        )
        return [
            {"url": r["url"], "title": r.get("title"), "date": r.get("publishedDate")}
            for r in data.get("results", [])
        ]

    async def ask_provider(
        provider: Provider, call: Callable[[str], Awaitable[list[dict[str, Any]]]]
    ) -> tuple[list[Hit], list[str], bool]:
        limit = asyncio.Semaphore(REQUESTS_AT_ONCE)

        async def one(query: str) -> list[Hit] | None:
            async with limit:
                try:
                    results = await call(query)
                except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
                    log.warning("%s query failed: %s", provider, type(error).__name__)
                    return None
            return [
                Hit(url, r["title"], parse_date(r["date"], now), provider, query, position)
                for position, r in enumerate(results, start=1)
                if (url := clean_url(r["url"]))
            ]

        answers = await asyncio.gather(*(one(q) for q in queries(brand)))
        hits = [h for a in answers if a for h in a]
        usable = [h for h in hits if not h.url.startswith(_REDIRECT)]
        failed = sum(a is None for a in answers)
        warnings = []
        if failed:
            warnings.append(f"{provider.title()} failed on {failed} of {len(answers)} queries")
        if hidden := len(hits) - len(usable):
            warnings.append(f"{provider.title()} hid the address of {hidden} of {len(hits)} results")
        return usable, warnings, failed == len(answers)

    (serper_hits, serper_warnings, serper_down), (exa_hits, exa_warnings, exa_down) = (
        await asyncio.gather(ask_provider("serper", serper), ask_provider("exa", exa))
    )
    if serper_down and exa_down:
        raise SearchFailed
    return serper_hits + exa_hits, serper_warnings + exa_warnings
