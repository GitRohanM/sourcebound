-- Grant the API login membership in this group separately. Never put credentials in migrations.
do $$
begin
    if not exists (select from pg_roles where rolname = 'sourcebound_api') then
        create role sourcebound_api nologin;
    end if;
end $$;
grant usage on schema sourcebound, extensions to sourcebound_api;

create view sourcebound.ready_documents as
select d.revision, d.source as id, d.title, d.url, r.encoder, count(p.id)::int as chunks
from sourcebound.active a
join sourcebound.revisions r on r.id = a.revision
join sourcebound.documents d using (revision)
join sourcebound.passages p using (revision, source)
group by d.revision, d.source, d.title, d.url, r.encoder;
grant select on sourcebound.ready_documents to sourcebound_api;

-- Keep the importer and its tables private. A running query may finish on a previous revision.
create function sourcebound.api_search(rev text, pages text[], question text,
                                       literals text[], embedding extensions.vector)
returns table (
    id text, source text, heading text, anchor text, url text, body text,
    start_offset integer, end_offset integer, matched text[],
    dense_rank bigint, lexical_rank bigint, symbol_rank bigint, score double precision
) language sql stable security definer
set search_path = pg_catalog, sourcebound, extensions, pg_temp
as $$
    select * from sourcebound.hybrid_candidates(rev, pages, question, literals, embedding)
$$;

create table sourcebound.daily_usage (
    day date primary key,
    calls int not null,
    reserved_tokens bigint not null
);

-- Reserve before the network call. Failed calls consume their reservation too.
create function sourcebound.reserve_call(call_cap int, token_cap int, cost int)
returns boolean language sql volatile security definer
set search_path = pg_catalog, sourcebound, pg_temp
as $$
    with reservation as (
        insert into sourcebound.daily_usage as usage
        select (now() at time zone 'UTC')::date, 1, cost
        where call_cap > 0 and cost > 0 and cost <= token_cap
        on conflict (day) do update
        set calls = usage.calls + 1, reserved_tokens = usage.reserved_tokens + cost
        where usage.calls < call_cap and usage.reserved_tokens + cost <= token_cap
        returning 1
    ) select exists (select from reservation)
$$;
revoke execute on function sourcebound.api_search, sourcebound.reserve_call from public;
grant execute on function sourcebound.api_search, sourcebound.reserve_call to sourcebound_api;
