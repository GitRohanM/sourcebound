-- A point-in-time balance, never a reservation. Only beta_reserve can grant a call.
create function sourcebound.beta_allowance(who uuid, call_cap int, token_cap int)
returns table(calls_remaining int, tokens_remaining bigint, shared_exhausted boolean, resets_at text)
language sql stable security definer
set search_path = pg_catalog, sourcebound, pg_temp
as $$
    with clock as (select (statement_timestamp() at time zone 'UTC')::date as today)
    select greatest(t.call_limit - coalesce(u.calls, 0), 0),
           greatest(t.token_limit - coalesce(u.reserved_tokens, 0), 0),
           coalesce(d.calls, 0) >= call_cap or coalesce(d.reserved_tokens, 0) >= token_cap,
           to_char(clock.today + 1, 'YYYY-MM-DD') || 'T00:00:00Z'
    from beta_testers t cross join clock
    left join beta_usage u on u.tester=t.id and u.day=clock.today
    left join daily_usage d on d.day=clock.today
    where t.id=who and t.revoked_at is null and t.expires_at > statement_timestamp()
$$;

revoke execute on function sourcebound.beta_allowance(uuid, int, int) from public;
grant execute on function sourcebound.beta_allowance(uuid, int, int) to sourcebound_api;
