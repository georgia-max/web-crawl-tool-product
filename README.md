# Brand product ranking

Give it a brand name. It returns the brand's product lines, ranked by how many web pages mentioned them in the last 90 days. The count measures web attention, not sales.

## Set up

You need Python 3.12, [uv](https://docs.astral.sh/uv/), Docker and the [Supabase CLI](https://supabase.com/docs/guides/local-development).

1. Copy `.env.example` to `.env` and fill in the keys for Serper, Exa and OpenRouter.
2. Start the database: `supabase db start`. It listens on port 55322.
3. Start the API: `uv run uvicorn --factory brand_ranking.api:create_app --port 8000`

Run one worker only. On startup the API marks every unfinished search as failed.

The API has no login. Keep it on your own machine or a private network, because every search costs money.

## Use

Start a search. The reply comes at once, with an ID:

```sh
curl -X POST localhost:8000/searches -H 'Content-Type: application/json' -d '{"brand": "Nike"}'
# {"id": 1, "status": "running"}
```

Ask for the result until `status` is `done` or `failed`:

```sh
curl 'localhost:8000/searches/1?order=most'
```

```json
{"id": 1, "brand": "Nike", "status": "done", "warnings": [], "products": ["Pegasus 42", "Air Jordan 5"]}
```

`products` holds product line names, most mentioned first. `order=least` puts the least mentioned first. `warnings` lists anything that was skipped, such as pages that could not be read.

Searching a brand again crawls again, but only reads pages it has not read before.

## Test

```sh
uv run pytest
uv run mypy src
```

The database tests create and use a separate database, `brand_ranking_test`, on the same server. Set `TEST_DATABASE_URL` to use another server.

## More

- [Design](docs/superpowers/specs/2026-12-22-brand-product-ranking-design.md)
- [Glossary](GLOSSARY.md)
