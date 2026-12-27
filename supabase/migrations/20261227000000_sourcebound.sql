create schema if not exists extensions;
create extension if not exists vector with schema extensions;
create schema sourcebound;
revoke all on schema sourcebound from public;
set search_path = sourcebound, extensions, public;

create table revisions (
    id text primary key,
    source_commit text not null,
    encoder text not null,
    settings jsonb not null,
    created_at timestamptz not null default now(),
    unique (id, encoder)
);

-- Only completed revisions are committed. One row publishes the corpus and encoder together.
create table active (
    singleton boolean primary key default true check (singleton),
    revision text not null references revisions
);

create table documents (
    revision text not null references revisions,
    source text not null,
    url text not null,
    title text not null,
    content_hash text not null,
    article text not null check (length(article) > 0),
    primary key (revision, source),
    unique (revision, url)
);

create table embeddings (
    encoder text not null,
    input_hash text not null,
    embedding vector(768) not null check (abs(vector_norm(embedding) - 1) < 0.001),
    primary key (encoder, input_hash)
);

create table passages (
    revision text not null,
    id text not null,
    source text not null,
    heading text not null,
    anchor text not null,
    start_offset integer not null check (start_offset >= 0),
    end_offset integer not null,
    body text not null,
    content_hash text not null,
    symbols text[] not null,
    encoder text not null,
    input_hash text not null,
    terms tsvector generated always as (
        setweight(to_tsvector('english', heading), 'A') ||
        setweight(to_tsvector('english', replace(source, '-', ' ')), 'B') ||
        setweight(to_tsvector('english', body), 'C')
    ) stored,
    primary key (revision, id),
    foreign key (revision, source) references documents,
    foreign key (revision, encoder) references revisions (id, encoder),
    foreign key (encoder, input_hash) references embeddings,
    check (end_offset - start_offset = length(body) and end_offset > start_offset)
);
create index passages_scope on passages (revision, source);
create index passages_terms on passages using gin (terms);
create index passages_symbols on passages using gin (symbols);

-- Only approved inputs are cacheable. Keys include scope, settings and revision.
create table result_cache (
    kind text not null check (kind in ('query','evaluation','demo')),
    revision text not null references revisions,
    key_hash text not null,
    payload jsonb not null,
    expires_at timestamptz not null,
    primary key (kind, revision, key_hash)
);
create index cache_expiry on result_cache (expires_at);

-- Restrict the input to all three rankings before LIMIT. Use exact cosine for the pilot.
create function hybrid_candidates(
    rev text, pages text[], query_text text, literals text[], query_vector vector
) returns table (
    id text, source text, heading text, anchor text, url text, body text,
    start_offset integer, end_offset integer, matched text[],
    dense_rank bigint, lexical_rank bigint, symbol_rank bigint, score double precision
) language sql stable security invoker
set search_path = sourcebound, extensions, public
as $$
with scoped as not materialized (
    select p.* from passages p
    where p.revision = rev and p.source = any(pages)
), dense as (
    select p.id, row_number() over (order by e.embedding <=> query_vector, p.id) as r
    from scoped p join embeddings e using (encoder, input_hash)
    where query_vector is not null
    order by r limit 16
), query_terms as (
    select replace(plainto_tsquery('english', query_text)::text, ' & ', ' | ')::tsquery as q
), lexical as (
    select p.id, row_number() over (
        order by p.source = any(literals) desc, ts_rank(p.terms, q) desc, p.id
    ) as r
    from scoped p cross join query_terms where p.terms @@ q
    order by r limit 16
), literal as (
    select p.id, row_number() over (
        order by cardinality(array(select unnest(p.symbols) intersect select unnest(literals))) desc,
                 p.id
    ) as r
    from scoped p where p.symbols && literals
    order by r limit 16
), ranked as (
    select id, d.r as dr, l.r as lr, s.r as sr,
        coalesce(1.0 / (60+d.r), 0) + coalesce(1.0 / (60+l.r), 0)
        + coalesce(1.0 / (60+s.r), 0) as fusion
    from dense d full join lexical l using (id) full join literal s using (id)
)
select p.id, p.source, p.heading, p.anchor, doc.url, p.body,
       p.start_offset, p.end_offset,
       array(select unnest(p.symbols) intersect select unnest(literals) order by 1),
       r.dr, r.lr, r.sr, r.fusion::double precision
from ranked r join scoped p using (id) join documents doc using (revision, source)
order by r.fusion desc, p.id
$$;
revoke execute on all functions in schema sourcebound from public;
reset search_path;
