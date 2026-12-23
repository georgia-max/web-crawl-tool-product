"""Runs one search from start to finish."""

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

import httpx

from brand_ranking.db import PageLines, PendingPage, Run, Store
from brand_ranking.extract import Item, read_page
from brand_ranking.fetch import fetch_pages
from brand_ranking.llm import Ask, ModelAccessError, ModelError
from brand_ranking.match import match_names
from brand_ranking.search import SearchFailed, find_pages
from brand_ranking.settings import Settings

log = logging.getLogger(__name__)

FINISH_WAITS_S = (1, 5, 15, 30)


@dataclass(frozen=True)
class Deps:
    store: Store
    http: httpx.AsyncClient
    ask: Ask
    settings: Settings


async def run_search(deps: Deps, run: Run) -> None:
    """Always finishes the run, so the brand can be searched again."""
    limit_s = deps.settings.search_timeout_s
    try:
        async with asyncio.timeout(limit_s):
            warnings = await _search(deps, run)
    except SearchFailed:
        failure = "Serper and Exa both failed"
    except ModelAccessError as error:
        failure = str(error)
    except TimeoutError:
        limit = f"{limit_s / 60:g} minutes" if limit_s >= 60 else f"{limit_s:g} seconds"
        failure = f"The search took longer than {limit}"
    except Exception as error:
        log.exception("search %d failed", run.id)
        failure = f"Unexpected error: {type(error).__name__}"
    else:
        await _finish(deps.store, run, "done", warnings)
        return
    await _finish(deps.store, run, "failed", [failure])


async def _finish(
    store: Store, run: Run, status: Literal["done", "failed"], warnings: list[str]
) -> None:
    """Outlasts a short database outage. After a long one, a restart marks the run failed."""
    for wait in FINISH_WAITS_S:
        try:
            return await store.finish_run(run.id, status, warnings)
        except Exception:
            log.exception("could not finish search %d, trying again in %ss", run.id, wait)
            await asyncio.sleep(wait)
    await store.finish_run(run.id, status, warnings)


async def _search(deps: Deps, run: Run) -> list[str]:
    store, settings = deps.store, deps.settings
    now = datetime.now(UTC)
    since = now - timedelta(days=settings.window_days)

    hits, warnings = await find_pages(deps.http, settings, run.brand, now)
    if not hits:
        return [*warnings, "No pages found for this brand"]
    await store.save_hits(run.id, hits)
    pending = await store.pages_to_read(run, since, settings.max_new_pages)

    texts, unfetched = await _texts(deps, pending, since, now)
    if unfetched:
        warnings.append(f"{len(unfetched)} page(s) could not be fetched")

    items, unread = await _read(deps, run.brand, texts)
    if unread:
        warnings.append(f"{len(unread)} page(s) could not be read")

    lines = await store.known_names(run.brand_id)
    new_names = {i.key: i.name for page in items.values() for i in page if i.key not in lines}
    try:
        lines |= await match_names(
            deps.ask, run.brand, new_names, await store.lines(run.brand_id)
        )
    except ModelError:
        pass  # pages with new names are left out below, and retried on the next search
    done = [
        PageLines(document_id, [(i, lines[i.key]) for i in page])
        for document_id, page in items.items()
        if all(i.key in lines for i in page)
    ]
    unmatched = items.keys() - {page.document_id for page in done}
    if unmatched:
        warnings.append(
            f"New names could not be matched. {len(unmatched)} page(s)"
            " will be retried on the next search"
        )
    await store.save_extractions(
        run, settings.extractor, done, [*unfetched, *unread, *sorted(unmatched)]
    )
    return warnings


async def _texts(
    deps: Deps, pending: list[PendingPage], since: datetime, now: datetime
) -> tuple[dict[int, str], list[int]]:
    """Text by document, and the documents that could not be fetched."""
    texts = {p.document_id: p.content for p in pending if p.content}
    missing = [p for p in pending if not p.content]
    fetched = await fetch_pages(deps.http, deps.settings, [p.url for p in missing], now)
    unfetched = []
    for p in missing:
        page = fetched.get(p.url)
        if page is None:
            unfetched.append(p.document_id)
            continue
        published_at = await deps.store.save_page(p.document_id, page)
        if published_at is None or published_at >= since:
            texts[p.document_id] = page.text
    return texts, unfetched


async def _read(
    deps: Deps, brand: str, texts: dict[int, str]
) -> tuple[dict[int, list[Item]], list[int]]:
    """Product names by document, and the documents Haiku could not read."""
    limit = asyncio.Semaphore(deps.settings.read_concurrency)
    items: dict[int, list[Item]] = {}
    unread: list[int] = []

    async def one(document_id: int, text: str) -> None:
        async with limit:
            try:
                items[document_id] = await read_page(deps.ask, brand, text)
            except ModelError:
                unread.append(document_id)

    tasks = [asyncio.ensure_future(one(d, t)) for d, t in texts.items()]
    try:
        await asyncio.gather(*tasks)
    finally:
        for task in tasks:  # stop paying for the rest when one error ends the search
            task.cancel()
    return items, sorted(unread)
