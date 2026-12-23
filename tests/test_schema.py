import pytest
from psycopg.errors import ForeignKeyViolation, UniqueViolation


async def add_brand(db, slug):
    row = await (
        await db.execute("insert into brands (name, slug) values (%s, %s) returning id", (slug, slug))
    ).fetchone()
    return row[0]


async def test_nine_tables_have_rls(pool):
    async with pool.connection() as db:
        rows = await (
            await db.execute(
                "select relname, relrowsecurity from pg_class"
                " where relkind = 'r' and relnamespace = 'public'::regnamespace"
            )
        ).fetchall()
    assert len(rows) == 9
    assert all(rls for _, rls in rows)


async def test_second_running_crawl_for_a_brand_is_rejected(pool):
    async with pool.connection() as db:
        nike = await add_brand(db, "nike")
        await db.execute("insert into crawl_runs (brand_id) values (%s)", (nike,))
    with pytest.raises(UniqueViolation):
        async with pool.connection() as db:
            await db.execute("insert into crawl_runs (brand_id) values (%s)", (nike,))


async def test_known_name_cannot_point_to_another_brands_line(pool):
    async with pool.connection() as db:
        nike, apple = await add_brand(db, "nike"), await add_brand(db, "apple")
        line = (
            await (
                await db.execute(
                    "insert into product_lines (brand_id, name, line_key)"
                    " values (%s, 'Pegasus 42', 'pegasus 42') returning id",
                    (nike,),
                )
            ).fetchone()
        )[0]
    with pytest.raises(ForeignKeyViolation):
        async with pool.connection() as db:
            await db.execute(
                "insert into known_names (brand_id, name_key, line_id) values (%s, 'x', %s)",
                (apple, line),
            )
