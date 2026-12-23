import asyncio
from collections import Counter, defaultdict

import httpx
import psycopg
import pytest
from helpers import body, client, make_settings

from brand_ranking import http, pipeline
from brand_ranking.db import Store
from brand_ranking.extract import RawItem, ReadOutput
from brand_ranking.llm import ModelAccessError, ModelError
from brand_ranking.match import Group, MatchOutput
from brand_ranking.pipeline import Deps, run_search

A, B, C = "https://a.com/1", "https://b.com/2", "https://c.com/3"
PAGES = {
    A: "Nike Pegasus 42 and the AF1, or Air Force 1",
    B: "Pegasus 42 review",
    C: "We ran in the Pegasus 42",
}


class World:
    """The outside services: pages on the web, and a model that finds the names it is told to."""

    def __init__(self, pages, names=("Pegasus 42", "AF1", "Air Force 1"), lines=None):
        self.pages, self.names = dict(pages), names
        self.lines = lines or {"AF1": "Air Force 1"}
        self.unreadable, self.match_down, self.error = set(), False, None
        self.search_down = False
        self.calls = Counter()

    def web(self, request):
        if self.search_down:
            return httpx.Response(500)
        if request.url.host == "google.serper.dev":
            return httpx.Response(200, json={"organic": [{"link": u} for u in self.pages]})
        if request.url.path == "/search":
            return httpx.Response(200, json={"results": []})
        self.calls["fetched"] += len(body(request)["urls"])
        found = [{"id": u, "text": self.pages[u]} for u in body(request)["urls"] if self.pages[u]]
        return httpx.Response(200, json={"results": found})

    async def ask(self, system, user, schema):
        if self.error:
            raise self.error
        if schema is ReadOutput:
            self.calls["read"] += 1
            if any(self.pages[u] and self.pages[u] in user for u in self.unreadable):
                raise ModelError("cut off")
            return ReadOutput(
                items=[
                    RawItem(name=n, made_by_brand=True, kind="product", style_codes=[])
                    for n in self.names
                    if n in user
                ]
            )
        self.calls["match"] += 1
        if self.match_down:
            raise ModelError("cut off")
        rows = [row.split(": ", 1) for row in user.splitlines()[1:]]
        groups = defaultdict(list)
        for i, name in rows:
            groups[self.lines.get(name, name)].append(i)
        return MatchOutput(groups=[Group(name=n, ids=ids) for n, ids in groups.items()])


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(http, "RETRY_WAIT_S", 0)


@pytest.fixture
def search(pool):
    store = Store(pool)

    async def go(world, **settings):
        run, started = await store.start_run("Nike")
        assert started
        deps = Deps(store, client(world.web), world.ask, make_settings(**settings))
        await run_search(deps, run)
        async with pool.connection() as db:
            counts = await (
                await db.execute(
                    "select l.name, count(*) from mentions m join product_lines l on l.id = m.line_id"
                    " group by l.name"
                )
            ).fetchall()
        ranking = await store.ranking(run.brand_id, 90, "most")
        return await store.get_run(run.id), [(name, dict(counts)[name]) for name in ranking]

    return go


async def test_first_search_ranks_product_lines(search):
    run, ranking = await search(World(PAGES))
    assert (run.status, run.warnings) == ("done", [])
    assert ranking == [("Pegasus 42", 3), ("Air Force 1", 1)]


async def test_repeat_search_reads_nothing_again(search):
    world = World(PAGES)
    _, first = await search(world)
    world.calls.clear()
    run, second = await search(world)
    assert (run.status, second, world.calls) == ("done", first, Counter())


async def test_known_names_need_no_matching_call(search):
    world = World(PAGES)
    await search(world)
    world.pages["https://d.com/4"] = "AF1 again"
    world.calls.clear()
    _, ranking = await search(world)
    assert world.calls == {"fetched": 1, "read": 1}
    assert ranking == [("Pegasus 42", 3), ("Air Force 1", 2)]


async def test_unreadable_page_is_retried_next_search(search):
    world = World(PAGES)
    world.unreadable = {C}
    run, ranking = await search(world)
    assert (run.status, run.warnings) == ("done", ["1 page(s) could not be read"])
    assert ranking[0] == ("Pegasus 42", 2)
    world.unreadable = set()
    world.calls.clear()
    run, ranking = await search(world)
    assert (run.warnings, ranking[0]) == ([], ("Pegasus 42", 3))
    assert world.calls == {"read": 1}


async def test_page_without_text_gives_warning(search):
    run, ranking = await search(World({B: PAGES[B], C: ""}))
    assert (run.status, run.warnings) == ("done", ["1 page(s) could not be fetched"])
    assert ranking == [("Pegasus 42", 1)]


async def test_match_failure_keeps_pages_with_known_names(search):
    world = World({B: PAGES[B]})
    await search(world)
    world.pages = {A: PAGES[A], C: PAGES[C]}
    world.match_down = True
    run, ranking = await search(world)
    assert run.status == "done"
    assert run.warnings == [
        "New names could not be matched. 1 page(s) will be retried on the next search"
    ]
    assert ranking == [("Pegasus 42", 2)]
    world.match_down = False
    _, ranking = await search(world)
    assert ranking == [("Pegasus 42", 3), ("Air Force 1", 1)]


async def test_no_pages_found(search):
    run, ranking = await search(World({}))
    assert (run.status, run.warnings, ranking) == ("done", ["No pages found for this brand"], [])


async def test_both_providers_down_fails_the_search(search):
    world = World(PAGES)
    world.search_down = True
    run, _ = await search(world)
    assert (run.status, run.warnings) == ("failed", ["Serper and Exa both failed"])


async def test_unusable_openrouter_account_fails_the_search(search):
    world = World(PAGES)
    world.error = ModelAccessError("The OpenRouter account is out of credits")
    run, _ = await search(world)
    assert (run.status, run.warnings) == ("failed", ["The OpenRouter account is out of credits"])
    world.error = None
    world.calls.clear()
    await search(world)
    assert world.calls["read"] == 3


async def test_hung_search_is_ended(search):
    world = World(PAGES)

    async def sleep(*_):
        await asyncio.sleep(60)

    world.ask = sleep
    run, _ = await search(world, search_timeout_s=0.3)
    assert (run.status, run.warnings) == ("failed", ["The search took longer than 0.3 seconds"])
    run, _ = await search(World(PAGES))
    assert run.status == "done"


async def test_unexpected_error_does_not_leak_details(search):
    world = World(PAGES)
    world.error = RuntimeError("secret")
    run, _ = await search(world)
    assert (run.status, run.warnings) == ("failed", ["Unexpected error: RuntimeError"])


async def test_short_database_outage_does_not_leave_the_search_running(search, monkeypatch):
    monkeypatch.setattr(pipeline, "FINISH_WAITS_S", (0, 0))
    real, failures = Store.finish_run, [psycopg.OperationalError(), psycopg.OperationalError()]

    async def flaky(*args):
        if failures:
            raise failures.pop()
        await real(*args)

    monkeypatch.setattr(Store, "finish_run", flaky)
    run, _ = await search(World(PAGES))
    assert run.status == "done"


async def test_the_first_known_date_decides_whether_a_page_is_read(search):
    # Serper says recent and Exa says old: every step must use the same date.
    world = World({B: PAGES[B]})
    plain = world.web

    def web(request):
        reply = plain(request).json()
        for result in reply.get("organic", []):
            result["date"] = "2 days ago"
        for result in reply.get("results", []):
            result["publishedDate"] = "2020-01-01"
        return httpx.Response(200, json=reply)

    world.web = web
    _, ranking = await search(world)
    assert ranking == [("Pegasus 42", 1)]
