from datetime import UTC, datetime, timedelta

import pytest
from psycopg.errors import ForeignKeyViolation

from brand_ranking.db import PageLines, Store
from brand_ranking.extract import Item
from brand_ranking.fetch import Page
from brand_ranking.match import Line
from brand_ranking.names import name_key
from brand_ranking.search import Hit

NOW = datetime.now(UTC)
SINCE = NOW - timedelta(days=90)


@pytest.fixture
def store(pool):
    return Store(pool)


def hit(url, position=1, days_ago=None, title="T"):
    date = None if days_ago is None else NOW - timedelta(days=days_ago)
    return Hit(url, title, date, "exa", "q", position)


def item(name, *codes):
    return Item(name, name_key(name, "Nike"), codes)


async def crawl(store, brand, *hits, limit=100):
    run, _ = await store.start_run(brand)
    await store.save_hits(run.id, list(hits))
    return run, await store.pages_to_read(run, SINCE, limit)


async def save(store, run, done=(), failed=()):
    await store.save_extractions(
        run, "m/1", [PageLines(d, items) for d, items in done], list(failed)
    )
    await store.finish_run(run.id, "done", [])


async def test_same_brand_shares_one_running_search(store):
    first, started = await store.start_run("Nike")
    assert (first.brand, first.status, started) == ("Nike", "running", True)
    again, started = await store.start_run(" nike ")
    assert (again, started) == (first, False)
    await store.finish_run(first.id, "done", ["w"])
    finished = await store.get_run(first.id)
    assert (finished.status, finished.warnings) == ("done", ["w"])
    later, started = await store.start_run("NIKE")
    assert started and later.id != first.id
    assert await store.get_run(later.id + 1) is None


async def test_done_pages_are_skipped_for_that_brand_only(store):
    run, [page] = await crawl(store, "Nike", hit("https://a.com"))
    assert page.content is None
    await store.save_page(page.document_id, Page("T", "Zegama\x00 text", None))
    await save(store, run, done=[(page.document_id, [])])

    assert (await crawl(store, "Nike", hit("https://a.com")))[1] == []
    [for_apple] = (await crawl(store, "Apple", hit("https://a.com")))[1]
    assert for_apple.content == "Zegama text"


async def test_old_pages_are_not_pending(store):
    _, pages = await crawl(store, "Nike", hit("https://old.com", days_ago=120), hit("https://b.com"))
    assert [p.url for p in pages] == ["https://b.com"]


async def test_failed_pages_come_after_new_pages(store):
    broken = [hit(f"https://broken.com/{i}", i) for i in (1, 2, 3)]
    run, pages = await crawl(store, "Nike", *broken)
    await save(store, run, failed=[p.document_id for p in pages])
    fresh = [hit("https://new.com/9", 9), hit("https://new.com/10", 10)]
    _, pages = await crawl(store, "Nike", *broken, *fresh, limit=2)
    assert [p.url for p in pages] == ["https://new.com/9", "https://new.com/10"]


async def test_ranking_counts_pages_once(store):
    run, _ = await crawl(
        store,
        "Nike",
        hit("https://a.com", days_ago=1),
        hit("https://copy1.com", days_ago=2),
        hit("https://copy2.com", days_ago=3),
        hit("https://old.com", days_ago=200),
    )
    all_pages = await store.pages_to_read(run, NOW - timedelta(days=365), 100)
    ids = {p.url: p.document_id for p in all_pages}
    for url, text in {
        "https://a.com": "one",
        "https://copy1.com": "same  text",
        "https://copy2.com": "same\ntext",
        "https://old.com": "old",
    }.items():
        await store.save_page(ids[url], Page(None, text, None))
    af1 = Line(None, "Air Force 1")
    await save(
        store,
        run,
        done=[
            (ids["https://a.com"], [(item("AF1", "CW2288-111"), af1), (item("Air Force 1"), af1)]),
            (ids["https://copy1.com"], [(item("AF1"), af1)]),
            (ids["https://copy2.com"], [(item("AF1"), af1)]),
            (ids["https://old.com"], [(item("AF1"), af1)]),
        ],
    )
    [ranked] = await store.ranking(run.brand_id, 90, "most")
    assert (ranked.rank, ranked.product_line, ranked.pages) == (1, "Air Force 1", 2)
    assert ranked.style_codes == ["CW2288-111"]
    assert ranked.sources == ["https://a.com", "https://copy1.com", "https://copy2.com"]


async def test_ranking_order_least_reverses_but_keeps_rank(store):
    run, pages = await crawl(store, "Nike", *(hit(f"https://a.com/{i}", i) for i in (1, 2, 3)))
    names = ["Zegama", "Vomero 18", "Pegasus 42"]
    done = [
        (p.document_id, [(item(n), Line(None, n)) for n in names[: 3 - i]])
        for i, p in enumerate(pages)
    ]
    await save(store, run, done=done)
    most = await store.ranking(run.brand_id, 90, "most")
    assert [(r.rank, r.product_line, r.pages) for r in most] == [
        (1, "Zegama", 3),
        (2, "Vomero 18", 2),
        (3, "Pegasus 42", 1),
    ]
    assert await store.ranking(run.brand_id, 90, "least") == most[::-1]


async def test_new_line_is_a_known_name_next_time(store):
    run, [page] = await crawl(store, "Nike", hit("https://a.com"))
    await save(store, run, done=[(page.document_id, [(item("AF1"), Line(None, "Air Force 1"))])])
    [line] = await store.lines(run.brand_id)
    assert line.name == "Air Force 1"
    assert await store.known_names(run.brand_id) == {"af1": line, "air force 1": line}


async def test_save_is_all_or_nothing(store):
    run, [page] = await crawl(store, "Nike", hit("https://a.com"))
    good = PageLines(page.document_id, [(item("Zegama"), Line(None, "Zegama"))])
    bad = PageLines(page.document_id + 999, [(item("Zegama"), Line(None, "Zegama"))])
    with pytest.raises(ForeignKeyViolation):
        await store.save_extractions(run, "m/1", [good, bad], [])
    assert await store.lines(run.brand_id) == []
    assert await store.known_names(run.brand_id) == {}
    assert await store.pages_to_read(run, SINCE, 10) == [page]


async def test_failed_never_replaces_done(store):
    run, [page] = await crawl(store, "Nike", hit("https://a.com"))
    await store.save_extractions(run, "m/1", [PageLines(page.document_id, [])], [])
    await store.save_extractions(run, "m/1", [], [page.document_id])
    assert await store.pages_to_read(run, SINCE, 10) == []


async def test_unfinished_runs_are_failed(store):
    run, _ = await store.start_run("Nike")
    assert await store.fail_unfinished_runs() == 1
    after = await store.get_run(run.id)
    assert (after.status, after.warnings) == ("failed", ["The server restarted during this search"])
