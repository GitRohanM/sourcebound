-- Install once as the schema owner. Never give the serving login this role.
do $$
begin
    if not exists (select from pg_roles where rolname = 'sourcebound_release') then
        create role sourcebound_release nologin;
    end if;
end $$;

create table sourcebound.release_migrations (
    filename text primary key check (filename ~ '^[0-9]{14}_[a-z0-9_]+[.]sql$'),
    checksum text not null check (checksum ~ '^[0-9a-f]{64}$'),
    recorded_at timestamptz not null default now()
);
create unique index release_versions on sourcebound.release_migrations (left(filename, 14));

-- Keep older qualified revisions readable during a rollout and on rollback.
create table sourcebound.release_pins (
    revision text primary key references sourcebound.revisions,
    qualified_at timestamptz not null default now()
);
revoke all on sourcebound.release_migrations, sourcebound.release_pins
    from public, sourcebound_api;

create or replace view sourcebound.ready_documents as
with requested as (
    select revision as current_id,
           coalesce(nullif(current_setting('sourcebound.revision', true), ''), revision) as wanted
    from sourcebound.active
)
select d.revision, d.source as id, d.title, d.url, r.encoder, count(p.id)::int as chunks
from requested a
join sourcebound.revisions r on r.id = a.wanted
join sourcebound.documents d on d.revision = r.id
join sourcebound.passages p using (revision, source)
where a.wanted = a.current_id
   or exists (select from sourcebound.release_pins where revision = a.wanted)
group by d.revision, d.source, d.title, d.url, r.encoder;

-- Accept typed parameters only. No runner-supplied SQL runs as the owner.
create function sourcebound.release_column(
    migration text, sha text, target_table text, target_column text, data_type text
) returns void language plpgsql security definer
set search_path = pg_catalog, sourcebound, pg_temp
as $$
begin
    if target_table not in ('documents', 'passages', 'revisions')
       or target_column !~ '^[a-z][a-z0-9_]{0,62}$'
       or data_type not in ('text', 'integer', 'bigint', 'boolean', 'timestamptz', 'jsonb')
    then raise exception 'Review this migration with the database owner'; end if;
    lock table release_migrations in exclusive mode;
    if not exists (select from release_migrations)
       or exists (select from release_migrations where left(filename,14) >= left(migration,14))
    then raise exception 'Unexpected release history'; end if;
    insert into release_migrations(filename, checksum) values(migration, sha);
    execute format('alter table sourcebound.%I add column %I %s',
                   target_table, target_column, data_type);
end $$;
revoke all on function sourcebound.release_column from public;
grant usage on schema sourcebound, extensions to sourcebound_release;
grant select on sourcebound.release_migrations, sourcebound.ready_documents to sourcebound_release;
grant select, insert on sourcebound.revisions, sourcebound.documents, sourcebound.passages,
    sourcebound.embeddings, sourcebound.release_pins to sourcebound_release;
grant select, update on sourcebound.active to sourcebound_release;
grant execute on function sourcebound.release_column, sourcebound.hybrid_candidates
    to sourcebound_release;
