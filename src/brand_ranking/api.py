import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Literal

import httpx
from fastapi import FastAPI, HTTPException, Path
from psycopg_pool import AsyncConnectionPool
from pydantic import AfterValidator, BaseModel, StringConstraints

from brand_ranking.db import Store
from brand_ranking.llm import Haiku, openrouter_client
from brand_ranking.pipeline import Deps, run_search
from brand_ranking.settings import Settings


def _printable(value: str) -> str:
    if not value.isprintable():
        raise ValueError("must not contain control characters")
    return value


Brand = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=100),
    AfterValidator(_printable),
]


class SearchRequest(BaseModel):
    brand: Brand


class SearchStarted(BaseModel):
    id: int
    status: str


class SearchResult(BaseModel):
    id: int
    brand: str
    status: str
    warnings: list[str]
    products: list[str]  # product line names in rank order


@asynccontextmanager
async def _live_deps() -> AsyncIterator[Deps]:
    settings = Settings()  # type: ignore[call-arg]  # values come from .env
    async with (
        AsyncConnectionPool(settings.database_url.get_secret_value(), open=False) as pool,
        httpx.AsyncClient() as http,
        openrouter_client(settings.openrouter_api_key.get_secret_value()) as claude,
    ):
        yield Deps(Store(pool), http, Haiku(claude, settings.model), settings)


def create_app(deps: Deps | None = None) -> FastAPI:
    """Run with one worker: startup marks every unfinished search as failed."""
    current: Deps
    crawls: set[asyncio.Task[None]] = set()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        nonlocal current
        if deps is not None:
            current = deps
            await current.store.fail_unfinished_runs()
            yield
        else:
            async with _live_deps() as current:
                await current.store.fail_unfinished_runs()
                yield
                for crawl in crawls:
                    crawl.cancel()
                await asyncio.gather(*crawls, return_exceptions=True)

    app = FastAPI(title="Brand product ranking", lifespan=lifespan)

    @app.post("/searches", status_code=202)
    async def start_search(request: SearchRequest) -> SearchStarted:
        run, is_new = await current.store.start_run(request.brand)
        if is_new:
            crawl = asyncio.create_task(run_search(current, run))
            crawls.add(crawl)  # asyncio keeps only a weak reference to tasks
            crawl.add_done_callback(crawls.discard)
        return SearchStarted(id=run.id, status=run.status)

    @app.get("/searches/{search_id}")
    async def get_search(
        search_id: Annotated[int, Path(ge=1, lt=2**63)],
        order: Literal["most", "least"] = "most",
    ) -> SearchResult:
        run = await current.store.get_run(search_id)
        if run is None:
            raise HTTPException(404, "No such search")
        products = await current.store.ranking(run.brand_id, current.settings.window_days, order)
        return SearchResult(
            id=run.id,
            brand=run.brand,
            status=run.status,
            warnings=run.warnings,
            products=products,
        )

    return app
