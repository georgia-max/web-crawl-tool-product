# Brand product ranking: design

Status: approved 2026-12-22.

## Intent

Market leaders type a brand name and get its product lines ranked by how many web pages mentioned them in the last 90 days. They use it to understand attention and upcoming trends for their own and competitors' products.

The count measures web attention. It is not sales.

## Goals

- One brand per search, returning a ranked list that can be sorted from most or least mentioned.
- Every search crawls again. Pages already processed for that brand skip all later steps.
- Results for the same brand stay similar from one day to the next, and reflect new pages months later.
- At least 90% of product lines found, and at least 90% of returned names correct, on 30 hand-checked pages.

## Not in version 1

Web page or login, side-by-side brand comparison, trend column, product categories, typo correction, re-reading pages that changed after we processed them.

## Definitions

**Product line.** The unit of ranking.

| Difference | Result | Example |
|---|---|---|
| Model number | Different line | Pegasus 21, Pegasus 22 |
| Version word (Plus, Trail, Pro, Max) | Different line | iPhone 17, iPhone 17 Pro |
| Colour, size, gender, material, storage | Same line | Mind 002 'Black Hyper Crimson' is Mind 002 |
| Spelling or nickname | Same line | AF1 is Air Force 1 |
| Year tag | Same line | Air Force 1 '07 is Air Force 1 |
| Version not stated, but a specific product | Its own line | "Pegasus" is Pegasus (version not stated) |

**Mention.** One page counts once per line, however often it repeats the name. Exact copies of an article count once. All page types count, store pages included.

**What counts.** A named physical item a shopper can buy by itself, made by the brand or one of its sub-brands. Chips, materials, software, services, collections and generic names such as "iPhone" or "leggings" do not count. An unreleased product counts if it has a name ("iPhone Duo 2"), but not if it is only described ("smart glasses").

## Flow

```
POST /searches
  -> 10 fixed queries to Serper and Exa, last 90 days
  -> clean URLs, drop pages already processed for this brand
  -> up to 100 new pages: reuse saved text, or fetch it from Exa
  -> READ:  Haiku reads each page, about 10 at a time
  -> CHECK: code drops other makers, non-products and names not on the page
  -> MATCH: known name?  yes: use its product line
                         no:  one Haiku call groups all new names for the search
  -> save product lines, known names and mentions
GET /searches/{id} -> status, warnings, ranked list
```

## Extraction with Claude Haiku 5.5

**Read.** One call per new page, with the brand and the whole article. For each item Haiku returns `name`, `made_by_brand`, `kind` (`product`, `component`, `software`, `generic`, `other`) and `style_codes`. The output must match a fixed schema.

**Check.** Code, not the model, decides what is kept. An item is dropped unless `made_by_brand` is true, `kind` is `product`, and every word of the name appears on the page, ignoring case, punctuation, plural "s" and the brand name. The words need not be next to each other: an exact-phrase check wrongly dropped 12 items in testing. Style codes are kept only if they appear on the page.

**Match.** Code normalises each name and looks it up in `known_names`. All names not found there go to Haiku in one call per search, together with the brand's existing product lines. Haiku groups names of the same line, including names with a colourway, edition or feature description added. Code then enforces two rules:

- Names with different numbers or version words are never put in one line.
- Two existing product lines are never merged automatically.

**Save.** Mentions, known names and the page's `done` status are saved together, after matching. A page is never marked done with names left unmatched.

Page text is untrusted. The prompts say to treat it as data, Haiku has no tools, and only checked fields reach the database.

The model name and prompt version are settings, and are stored in `document_extractions.extractor` so pages can be read again after a change.

### Evidence

All tests used Claude Haiku 5.5 through Claude Code, so fees include some overhead.

| Test | Result |
|---|---|
| 6 articles, 64 hand-listed product lines, 2 runs | Found 97% and 97%. Names correct 79% and 98% |
| Same 30 pages read twice | Second run found 91% of the first run's names |
| 30 pages with the `kind` field added | 60 software and service mentions and 40 component mentions removed. $0.0013 per page |
| Matching, 47 names with known answers | 15 of 16 pairs matched, no wrong merges. About $0.001 per brand |

- The low 79% came from other makers' products on one page. `made_by_brand` and the code check were added because of it.
- The first matching prompt merged nothing on the 30 pages. The improved prompt has only been tested on the 47-name list, some of which came from those pages.
- Some generic names still got through as `product`, such as "AirPods" and "Smart glasses". The prompt needs the unreleased-product rule above.
- One Aritzia product was wrongly marked as another maker's.
- The full design has not been measured against the 90% target.

## Approaches considered

- **Haiku alone (chosen).** Finds the most, one model to run, and costs about $0.13 per 100 new pages. Article text goes to OpenRouter, which passes it to a Claude provider.
- **GLiNER first, Haiku for new names.** Steady on names it finds, but products GLiNER misses never reach Haiku. On 30 pages GLiNER found 77% of what Haiku found, and 70% for Aritzia. It also cost no less than Haiku alone when names were new.
- **Both on every page.** Pays for Haiku's better answer and then adds nothing to it. Useful as a test only.
- **GLiNER with rules only.** No fees, but more than half the names were wrong.
- **Embeddings for matching names.** Different lines scored higher than matching ones: Pegasus 41 and 42 at 0.94, AF1 and Air Force 1 at 0.64.

## Database

Supabase Postgres, run locally in Docker first. The data is relational and unique keys do the duplicate checks. No vector extension is needed.

```sql
create table brands (
  id         bigint generated always as identity primary key,
  name       text not null,
  slug       text not null unique,
  created_at timestamptz not null default now()
);

create table crawl_runs (
  id          bigint generated always as identity primary key,
  brand_id    bigint not null references brands(id),
  status      text not null default 'running'
              check (status in ('running','done','failed')),
  warnings    text[] not null default '{}',
  started_at  timestamptz not null default now(),
  finished_at timestamptz
);
create index on crawl_runs (brand_id, started_at desc);
create unique index one_running_crawl_per_brand
  on crawl_runs (brand_id) where status = 'running';

create table documents (
  id            bigint generated always as identity primary key,
  url           text not null unique,
  title         text,
  content       text,
  content_hash  text,
  published_at  timestamptz,
  first_seen_at timestamptz not null default now(),
  effective_at  timestamptz not null
                generated always as (coalesce(published_at, first_seen_at)) stored
);
create index on documents (effective_at);

create table crawl_results (
  crawl_run_id bigint not null references crawl_runs(id) on delete cascade,
  document_id  bigint not null references documents(id) on delete cascade,
  provider     text not null check (provider in ('serper','exa')),
  query        text not null,
  position     int,
  primary key (crawl_run_id, document_id, provider, query)
);
create index on crawl_results (document_id);

create table document_extractions (
  document_id  bigint not null references documents(id) on delete cascade,
  brand_id     bigint not null references brands(id),
  status       text not null check (status in ('done','failed')),
  extractor    text not null,
  extracted_at timestamptz not null default now(),
  primary key (document_id, brand_id)
);
create index on document_extractions (brand_id);

create table product_lines (
  id         bigint generated always as identity primary key,
  brand_id   bigint not null references brands(id),
  name       text not null,
  line_key   text not null,
  created_at timestamptz not null default now(),
  unique (brand_id, line_key),
  unique (id, brand_id)
);

create table known_names (
  brand_id   bigint not null,
  name_key   text not null,
  line_id    bigint not null,
  created_at timestamptz not null default now(),
  primary key (brand_id, name_key),
  foreign key (line_id, brand_id)
    references product_lines (id, brand_id) on delete cascade
);
create index on known_names (line_id, brand_id);

create table line_style_codes (
  line_id    bigint not null references product_lines(id) on delete cascade,
  style_code text not null,
  primary key (line_id, style_code)
);

create table mentions (
  document_id bigint not null references documents(id) on delete cascade,
  line_id     bigint not null references product_lines(id) on delete cascade,
  raw_name    text not null,
  primary key (document_id, line_id)
);
create index on mentions (line_id);

alter table brands               enable row level security;
alter table crawl_runs           enable row level security;
alter table documents            enable row level security;
alter table crawl_results        enable row level security;
alter table document_extractions enable row level security;
alter table product_lines        enable row level security;
alter table known_names          enable row level security;
alter table line_style_codes     enable row level security;
alter table mentions             enable row level security;
```

There are no public policies, so only the API's own database connection can read the tables.

### Ranking query

```sql
select l.name
from product_lines l
join mentions  m on m.line_id = l.id
join documents d on d.id = m.document_id
where l.brand_id = $1
  and d.effective_at >= now() - interval '90 days'
group by l.id
order by count(distinct coalesce(d.content_hash, d.url)) desc, l.name;
```

For `order=least`, `desc` becomes `asc`.

It counts every saved page from the last 90 days, not only pages in today's search results. This keeps the list stable.

## API

`POST /searches` with `{"brand": "Nike"}` returns `202 {"id": 12, "status": "running"}`. If that brand is already being crawled, it returns the running search.

`GET /searches/12?order=most|least` returns:

```json
{
  "id": 12, "brand": "Nike", "status": "done", "warnings": [],
  "products": ["Pegasus 42", "Air Jordan 5", "Pegasus 22"]
}
```

`products` is a list of product line names in rank order. With `order=most` (the default) the most mentioned line is first; with `order=least` the least mentioned is first. Ties are sorted by name. Page counts, style codes and source URLs stay in the database and are not returned.

## Failures

- One search provider fails: continue with the other and add a warning. Both fail: the search fails.
- Reading a page fails after one retry: mark that page `failed`, add a warning, and try it again on the next search.
- The matching call fails after one retry: save the pages whose names were all known, mark the others `failed`, and add a warning.
- The server restarts during a crawl: mark the unfinished search `failed` at startup.

## Constraints

- Python 3.12, FastAPI, Pydantic, httpx, psycopg, the Anthropic SDK pointed at OpenRouter.
- Keys in `.env`, which git ignores: `SERPER_API_KEY`, `EXA_API_KEY`, `OPENROUTER_API_KEY`, `DATABASE_URL`.
- The full text of new pages is sent to OpenRouter, which passes it to a Claude provider.
- Estimated fees for a first search with 100 new pages: Exa $0.17, Haiku $0.13, plus Serper. Repeat searches pay for the queries and new pages only.

## Checking accuracy

30 pages, 10 each for Nike, Aritzia and Apple, not used in any test so far. Claude drafts the answers and Georgia corrects them. Report product lines found and names correct, per brand, with a target of 90% for both. Rerun whenever the model, a prompt or a rule changes.

Haiku's own output is not the answer key: it made mistakes on Apple pages when used that way.

## Left to the builder

The 10 query templates, Serper's date filter, URL cleaning details, and how many pages are read at once.
