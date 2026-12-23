"""All reading and writing of the database."""

import hashlib
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from psycopg.rows import class_row
from psycopg_pool import AsyncConnectionPool

from brand_ranking.extract import Item
from brand_ranking.fetch import Page
from brand_ranking.match import Line
from brand_ranking.names import name_key
from brand_ranking.search import Hit


@dataclass(frozen=True)
class Run:
    id: int
    brand_id: int
    brand: str
    status: str
    warnings: list[str]


@dataclass(frozen=True)
class PendingPage:
    document_id: int
    url: str
    content: str | None


@dataclass(frozen=True)
class PageLines:
    document_id: int
    items: list[tuple[Item, Line]]


@dataclass(frozen=True)
class Ranked:
    rank: int
    product_line: str
    pages: int
    style_codes: list[str]
    sources: list[str]


_RUN = """
select r.id, r.brand_id, b.name as brand, r.status, r.warnings
from crawl_runs r join brands b on b.id = r.brand_id
"""

_RANKING = """
select row_number() over (order by pages desc, name) as rank,
       name as product_line, pages, style_codes, sources
from (
  select l.name,
         count(distinct coalesce(d.content_hash, d.url)) as pages,
         array(select s.style_code from line_style_codes s
               where s.line_id = l.id order by 1) as style_codes,
         array_agg(d.url order by d.effective_at desc) as sources
  from product_lines l
  join mentions  m on m.line_id = l.id
  join documents d on d.id = m.document_id
  where l.brand_id = %s
    and d.effective_at >= now() - make_interval(days => %s)
  group by l.id
) counted
order by rank
"""


def _storable(text: str | None) -> str | None:
    """Postgres text cannot hold the NUL character."""
    return text.replace("\x00", "") if text else None


class Store:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def start_run(self, brand: str) -> tuple[Run, bool]:
        """The brand's running search, and whether this call started it."""
        name = " ".join(brand.split())
        slug = name.casefold()
        while True:
            async with self._pool.connection() as db:
                await db.execute(
                    "insert into brands (name, slug) values (%s, %s) on conflict (slug) do nothing",
                    (name, slug),
                )
                started = await db.execute(
                    "insert into crawl_runs (brand_id) select id from brands where slug = %s"
                    " on conflict do nothing returning id",
                    (slug,),
                )
                is_new = await started.fetchone() is not None
                cursor = db.cursor(row_factory=class_row(Run))
                await cursor.execute(
                    _RUN + "where b.slug = %s and r.status = 'running'", (slug,)
                )
                if run := await cursor.fetchone():
                    return run, is_new
            # The running search finished between the two statements: start again.

    async def get_run(self, run_id: int) -> Run | None:
        async with self._pool.connection() as db:
            cursor = db.cursor(row_factory=class_row(Run))
            await cursor.execute(_RUN + "where r.id = %s", (run_id,))
            return await cursor.fetchone()

    async def finish_run(
        self, run_id: int, status: Literal["done", "failed"], warnings: list[str]
    ) -> None:
        async with self._pool.connection() as db:
            await db.execute(
                "update crawl_runs set status = %s, warnings = %s, finished_at = now()"
                " where id = %s",
                (status, warnings, run_id),
            )

    async def fail_unfinished_runs(self) -> int:
        async with self._pool.connection() as db:
            cursor = await db.execute(
                "update crawl_runs set status = 'failed', finished_at = now(),"
                " warnings = warnings || %s::text where status = 'running'",
                ("The server restarted during this search",),
            )
            return cursor.rowcount

    async def save_hits(self, run_id: int, hits: list[Hit]) -> None:
        async with self._pool.connection() as db, db.cursor() as cursor:
            # One order for every search, so two searches cannot block each other.
            await cursor.executemany(
                "insert into documents (url, title, published_at) values (%s, %s, %s)"
                " on conflict (url) do update set"
                " title = coalesce(documents.title, excluded.title),"
                " published_at = coalesce(documents.published_at, excluded.published_at)",
                [
                    (h.url, _storable(h.title), h.published_at)
                    for h in sorted(hits, key=lambda h: h.url)
                ],
            )
            await cursor.executemany(
                "insert into crawl_results (crawl_run_id, document_id, provider, query, position)"
                " select %s, id, %s, %s, %s from documents where url = %s"
                " on conflict do nothing",
                [(run_id, h.provider, h.query, h.position, h.url) for h in hits],
            )

    async def pages_to_read(self, run: Run, since: datetime, limit: int) -> list[PendingPage]:
        """This run's pages not yet read for the brand. Pages that failed before come last."""
        async with self._pool.connection() as db:
            cursor = db.cursor(row_factory=class_row(PendingPage))
            await cursor.execute(
                """
                select d.id as document_id, d.url, d.content
                from crawl_results r
                join documents d on d.id = r.document_id
                left join document_extractions e
                  on e.document_id = d.id and e.brand_id = %s
                where r.crawl_run_id = %s
                  and e.status is distinct from 'done'
                  and (d.published_at is null or d.published_at >= %s)
                group by d.id, e.status
                order by e.status is not null, min(r.position), d.id
                limit %s
                """,
                (run.brand_id, run.id, since, limit),
            )
            return await cursor.fetchall()

    async def save_page(self, document_id: int, page: Page) -> None:
        text = _storable(page.text) or ""
        digest = hashlib.sha256(" ".join(text.split()).encode()).hexdigest()
        async with self._pool.connection() as db:
            await db.execute(
                "update documents set content = %s, content_hash = %s,"
                " title = coalesce(title, %s), published_at = coalesce(published_at, %s)"
                " where id = %s",
                (text, digest, _storable(page.title), page.published_at, document_id),
            )

    async def known_names(self, brand_id: int) -> dict[str, Line]:
        async with self._pool.connection() as db:
            cursor = await db.execute(
                "select k.name_key, l.id, l.name from known_names k"
                " join product_lines l on l.id = k.line_id where k.brand_id = %s",
                (brand_id,),
            )
            return {key: Line(line_id, name) for key, line_id, name in await cursor.fetchall()}

    async def lines(self, brand_id: int) -> list[Line]:
        async with self._pool.connection() as db:
            cursor = db.cursor(row_factory=class_row(Line))
            await cursor.execute(
                "select id, name from product_lines where brand_id = %s order by id", (brand_id,)
            )
            return await cursor.fetchall()

    async def save_extractions(
        self, run: Run, extractor: str, done: list[PageLines], failed: list[int]
    ) -> None:
        """Saves lines, known names, mentions and page status together, or nothing."""
        async with self._pool.connection() as db, db.cursor() as cursor:
            new_ids: dict[str, int] = {}

            async def know(key: str, line_id: int) -> None:
                await cursor.execute(
                    "insert into known_names (brand_id, name_key, line_id) values (%s, %s, %s)"
                    " on conflict do nothing",
                    (run.brand_id, key, line_id),
                )

            async def line_id_of(line: Line) -> int:
                if line.id is not None:
                    return line.id
                key = name_key(line.name, run.brand)
                if key not in new_ids:
                    await cursor.execute(
                        "insert into product_lines (brand_id, name, line_key) values (%s, %s, %s)"
                        " on conflict (brand_id, line_key)"
                        " do update set line_key = excluded.line_key returning id",
                        (run.brand_id, line.name, key),
                    )
                    row = await cursor.fetchone()
                    assert row is not None
                    new_ids[key] = row[0]
                    await know(key, row[0])
                return new_ids[key]

            for page in done:
                for item, line in page.items:
                    line_id = await line_id_of(line)
                    await know(item.key, line_id)
                    await cursor.execute(
                        "insert into mentions (document_id, line_id, raw_name) values (%s, %s, %s)"
                        " on conflict do nothing",
                        (page.document_id, line_id, item.name),
                    )
                    for code in item.style_codes:
                        await cursor.execute(
                            "insert into line_style_codes (line_id, style_code) values (%s, %s)"
                            " on conflict do nothing",
                            (line_id, code),
                        )
            statuses = [(p.document_id, "done") for p in done] + [(d, "failed") for d in failed]
            await cursor.executemany(
                "insert into document_extractions (document_id, brand_id, status, extractor)"
                " values (%s, %s, %s, %s)"
                " on conflict (document_id, brand_id) do update set status = excluded.status,"
                " extractor = excluded.extractor, extracted_at = now()"
                " where document_extractions.status <> 'done'",
                [(d, run.brand_id, status, extractor) for d, status in statuses],
            )

    async def ranking(
        self, brand_id: int, window_days: int, order: Literal["most", "least"]
    ) -> list[Ranked]:
        """Rank always counts from the most mentioned. "least" reverses the list."""
        async with self._pool.connection() as db:
            cursor = db.cursor(row_factory=class_row(Ranked))
            await cursor.execute(_RANKING, (brand_id, window_days))
            rows = await cursor.fetchall()
        return rows if order == "most" else rows[::-1]
