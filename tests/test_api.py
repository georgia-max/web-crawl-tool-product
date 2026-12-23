import asyncio

import httpx
import pytest
from helpers import client, make_settings

from brand_ranking.api import create_app
from brand_ranking.db import Store
from brand_ranking.extract import RawItem, ReadOutput
from brand_ranking.match import Group, MatchOutput
from brand_ranking.pipeline import Deps

PAGES = {
    "https://a.com/1": "Pegasus 42 and Zegama",
    "https://b.com/2": "Pegasus 42",
}


class World:
    def __init__(self):
        self.go = asyncio.Event()  # the crawl waits here until the test lets it go on
        self.reads = 0

    async def web(self, request):
        await self.go.wait()
        if request.url.host == "google.serper.dev":
            return httpx.Response(200, json={"organic": [{"link": u} for u in PAGES]})
        if request.url.path == "/search":
            return httpx.Response(200, json={"results": []})
        return httpx.Response(200, json={"results": [{"id": u, "text": t} for u, t in PAGES.items()]})

    async def ask(self, system, user, schema):
        if schema is ReadOutput:
            self.reads += 1
            return ReadOutput(
                items=[
                    RawItem(name=n, made_by_brand=True, kind="product", style_codes=[])
                    for n in ("Pegasus 42", "Zegama")
                    if n in user
                ]
            )
        rows = [row.split(": ", 1) for row in user.splitlines()[1:]]
        return MatchOutput(groups=[Group(name=n, ids=[i]) for i, n in rows])


@pytest.fixture
def world():
    return World()


@pytest.fixture
async def api(pool, world):
    app = create_app(Deps(Store(pool), client(world.web), world.ask, make_settings()))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


async def finished(api, search_id):
    for _ in range(200):
        reply = (await api.get(f"/searches/{search_id}")).json()
        if reply["status"] != "running":
            return reply
        await asyncio.sleep(0.02)
    raise AssertionError("search did not finish")


async def test_post_starts_one_search_per_brand(api, world):
    first = await api.post("/searches", json={"brand": "Nike"})
    assert first.status_code == 202
    assert first.json() == {"id": first.json()["id"], "status": "running"}
    second = await api.post("/searches", json={"brand": " nike"})
    assert (second.status_code, second.json()) == (202, first.json())
    world.go.set()
    await finished(api, first.json()["id"])
    assert world.reads == 2


async def test_get_returns_ranked_list(api, world):
    world.go.set()
    search_id = (await api.post("/searches", json={"brand": "Nike"})).json()["id"]
    reply = await finished(api, search_id)
    pegasus = {"rank": 1, "product_line": "Pegasus 42", "pages": 2, "style_codes": []}
    zegama = {"rank": 2, "product_line": "Zegama", "pages": 1, "style_codes": []}
    for product in reply["products"]:
        product["sources"].sort()
    assert reply == {
        "id": search_id,
        "brand": "Nike",
        "status": "done",
        "warnings": [],
        "products": [
            pegasus | {"sources": ["https://a.com/1", "https://b.com/2"]},
            zegama | {"sources": ["https://a.com/1"]},
        ],
    }
    least = (await api.get(f"/searches/{search_id}?order=least")).json()
    assert [p["rank"] for p in least["products"]] == [2, 1]


@pytest.mark.parametrize("brand", ["", "   ", "x" * 101, "Ni\x00ke", None])
async def test_bad_brand_is_rejected(api, brand):
    assert (await api.post("/searches", json={"brand": brand})).status_code == 422


async def test_bad_get_requests(api):
    assert (await api.get("/searches/1?order=other")).status_code == 422
    assert (await api.get("/searches/999999")).status_code == 404
    assert (await api.get(f"/searches/{10**30}")).status_code == 422


async def test_startup_fails_unfinished_searches(pool):
    store = Store(pool)
    run, _ = await store.start_run("Nike")
    app = create_app(Deps(store, client(World().web), World().ask, make_settings()))
    async with app.router.lifespan_context(app):
        after = await store.get_run(run.id)
    assert after.status == "failed"
