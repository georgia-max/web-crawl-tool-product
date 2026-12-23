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
