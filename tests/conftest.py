import os
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import psycopg
import pytest
from psycopg.conninfo import make_conninfo
from psycopg_pool import AsyncConnectionPool

SERVER = os.environ.get(
    "TEST_DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:55322/postgres"
)
TEST_DB = "brand_ranking_test"  # the only database the tests ever change
MIGRATIONS = Path(__file__).parent.parent / "supabase" / "migrations"


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    with psycopg.connect(SERVER, autocommit=True, connect_timeout=5) as server:
        if not server.execute(
            "select 1 from pg_database where datname = %s", (TEST_DB,)
        ).fetchone():
            server.execute(f"create database {TEST_DB}")
    url = make_conninfo(SERVER, dbname=TEST_DB)
    with psycopg.connect(url, autocommit=True) as db:
        db.execute("drop schema public cascade")
        db.execute("create schema public")
        for migration in sorted(MIGRATIONS.glob("*.sql")):
            db.execute(migration.read_text())
    yield url


@pytest.fixture
async def pool(database_url: str) -> AsyncIterator[AsyncConnectionPool]:
    async with AsyncConnectionPool(database_url, min_size=1, max_size=5, open=False) as p:
        async with p.connection() as db:
            await db.execute("truncate brands, documents cascade")
        yield p
