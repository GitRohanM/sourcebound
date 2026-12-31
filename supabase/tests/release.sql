-- Read-only. Run as the administrator, never as the serving login.
do $$
declare
    visitor text;
    rel record;
    fn record;
    api constant text := 'sourcebound_api';
begin
    if not has_schema_privilege(api, 'sourcebound', 'usage')
       or has_schema_privilege(api, 'sourcebound', 'create')
       or not has_table_privilege(api, 'sourcebound.ready_documents', 'select')
       or exists (select from pg_roles where rolname = api
                  and (rolsuper or rolcreaterole or rolcreatedb or rolbypassrls or rolcanlogin))
    then raise exception 'Unexpected API role privileges'; end if;

    for visitor in select rolname from pg_roles where rolname in ('anon','authenticated') loop
        if has_schema_privilege(visitor, 'sourcebound', 'usage,create')
            or pg_has_role(visitor, api, 'member')
        then raise exception 'Visitor role % has private schema access', visitor; end if;
    end loop;
    for rel in select oid,relname from pg_class where relnamespace='sourcebound'::regnamespace
               and relkind in ('r','v','m','p') loop
        if has_table_privilege(api, rel.oid, 'insert,update,delete,truncate,references,trigger')
           or (rel.relname <> 'ready_documents' and has_table_privilege(api, rel.oid, 'select'))
           or exists (select from pg_roles where rolname in ('anon','authenticated')
                      and has_table_privilege(rolname, rel.oid, 'select,insert,update,delete,truncate,references,trigger'))
        then raise exception 'Unexpected grants on %', rel.relname; end if;
    end loop;
    for fn in select oid,proname,prosecdef,proconfig from pg_proc
              where pronamespace='sourcebound'::regnamespace loop
        if has_function_privilege(api, fn.oid, 'execute') <> (fn.proname in (
            'api_search','reserve_call','beta_auth','beta_reserve','beta_record','beta_feedback',
            'beta_allowance','beta_admit','beta_charge','beta_release'))
           or exists (select from pg_roles where rolname in ('anon','authenticated')
                      and has_function_privilege(rolname, fn.oid, 'execute'))
           or (fn.prosecdef and not coalesce(fn.proconfig && array[
               'search_path=pg_catalog, sourcebound, extensions, pg_temp',
               'search_path=pg_catalog, sourcebound, pg_temp'], false))
        then raise exception 'Unexpected grants or definer path on %', fn.proname; end if;
    end loop;
    if to_regprocedure('sourcebound.beta_allowance(uuid,integer,integer)') is null
    then raise exception 'Missing beta allowance function'; end if;
    if to_regprocedure('sourcebound.beta_admit(uuid,uuid,integer,integer,integer,integer,integer,integer,integer)') is null
       or to_regprocedure('sourcebound.beta_charge(uuid,uuid,integer,integer,integer,integer)') is null
       or to_regprocedure('sourcebound.beta_release(uuid,uuid)') is null
    then raise exception 'Missing beta hold functions'; end if;
    if (select count(*) from pg_class where relnamespace='sourcebound'::regnamespace
        and relname in ('beta_testers','beta_responses','beta_usage','beta_holds')
        and relrowsecurity) <> 4
    then raise exception 'Beta tables missing or unprotected'; end if;
    if to_regclass('sourcebound.release_migrations') is not null then
        if exists (select from pg_roles where rolname = 'sourcebound_release'
                   and (rolsuper or rolcreaterole or rolcreatedb or rolbypassrls or rolcanlogin))
           or pg_has_role(api, 'sourcebound_release', 'member')
           or has_schema_privilege('sourcebound_release', 'sourcebound', 'create')
           or has_table_privilege('sourcebound_release', 'sourcebound.release_migrations',
                                  'insert,update,delete,truncate')
           or exists (select from pg_class where relnamespace='sourcebound'::regnamespace
                      and (relname like 'beta_%' or relname='daily_usage')
                      and has_table_privilege('sourcebound_release', oid,
                          'select,insert,update,delete,truncate'))
        then raise exception 'Unexpected release privileges'; end if;
    end if;
end $$;

select pg_database_size(current_database()) as database_bytes,
       sum(pg_total_relation_size(oid))::bigint as schema_bytes_including_indexes,
       sum(pg_indexes_size(oid))::bigint as index_bytes
from pg_class where relnamespace = 'sourcebound'::regnamespace and relkind in ('r','m');
