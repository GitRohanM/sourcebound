-- Set capacity aside for one whole turn, so overlapping turns cannot each spend part of it.
-- A hold is not usage. Only beta_charge turns held capacity into usage, once per attempt.
create table sourcebound.beta_holds (
    tester uuid references sourcebound.beta_testers not null,
    day date not null,
    request_id uuid not null,
    calls int not null check (calls >= 0),
    reserved_tokens bigint not null check (reserved_tokens >= 0),
    attempts int not null default 0,
    expires_at timestamptz not null,
    closed boolean not null default false,
    primary key (tester, day, request_id)
);
create index beta_holds_day on sourcebound.beta_holds (day);
alter table sourcebound.beta_holds enable row level security;
revoke all on sourcebound.beta_holds from public, sourcebound_api;

-- Every function locks the invitation first and the shared day second, like beta_reserve.
-- Returns no row, and holds nothing, unless the smallest useful turn fits both budgets.
create function sourcebound.beta_admit(
    who uuid, rid uuid, call_cap int, token_cap int,
    need_calls int, want_calls int, need_tokens int, want_tokens int, seconds int
) returns table(held_calls int, held_tokens bigint)
language plpgsql volatile security definer
set search_path = pg_catalog, sourcebound, pg_temp
as $$
declare
    today date;
    person beta_testers%rowtype;
    free_calls bigint;
    free_tokens bigint;
begin
    if rid is null or not coalesce(
        need_calls > 0 and want_calls >= need_calls and need_tokens > 0
        and want_tokens >= need_tokens and seconds between 1 and 300, false)
    then return; end if;

    select * into person from beta_testers where id = who for update;
    if not found or person.revoked_at is not null or person.expires_at <= clock_timestamp()
    then return; end if;

    today := (clock_timestamp() at time zone 'UTC')::date;
    insert into daily_usage values (today, 0, 0) on conflict (day) do nothing;
    perform 1 from daily_usage where day = today for update;
    delete from beta_holds where day < today;

    -- A separate statement after both locks sees every committed charge and hold.
    select least(call_cap - d.calls - h.calls, person.call_limit - u.calls - h.own_calls),
           least(token_cap - d.reserved_tokens - h.tokens,
                 person.token_limit - u.tokens - h.own_tokens)
    into free_calls, free_tokens
    from daily_usage d
    cross join (
        select coalesce(sum(b.calls), 0) as calls, coalesce(sum(b.reserved_tokens), 0) as tokens
        from beta_usage b where b.tester = who and b.day = today
    ) u
    cross join (
        select coalesce(sum(b.calls), 0) as calls,
               coalesce(sum(b.reserved_tokens), 0) as tokens,
               coalesce(sum(b.calls) filter (where b.tester = who), 0) as own_calls,
               coalesce(sum(b.reserved_tokens) filter (where b.tester = who), 0) as own_tokens
        from beta_holds b
        where b.day = today and not b.closed and b.expires_at > clock_timestamp()
    ) h
    where d.day = today;
    if free_calls < need_calls or free_tokens < need_tokens then return; end if;

    -- A closed or expired hold keeps its key, so one request can never be admitted twice.
    return query
    insert into beta_holds as b (tester, day, request_id, calls, reserved_tokens, expires_at)
    values (who, today, rid, least(want_calls, free_calls), least(want_tokens, free_tokens),
            clock_timestamp() + make_interval(secs => seconds))
    on conflict do nothing
    returning b.calls, b.reserved_tokens;
end $$;

-- Call immediately before each provider request. The attempt number makes a repeated
-- dispatch fail. A charge is never refunded, because the provider may have received it.
create function sourcebound.beta_charge(
    who uuid, rid uuid, attempt int, call_cap int, token_cap int, cost int
) returns boolean language plpgsql volatile security definer
set search_path = pg_catalog, sourcebound, pg_temp
as $$
declare
    today date;
begin
    perform 1 from beta_testers where id = who for update;
    today := (clock_timestamp() at time zone 'UTC')::date;
    perform 1 from beta_holds h
    where h.tester = who and h.day = today and h.request_id = rid
      and not h.closed and h.expires_at > clock_timestamp()
      and attempt = h.attempts + 1 and h.calls > 0 and cost between 1 and h.reserved_tokens;
    -- beta_reserve still checks revocation, expiry and both daily limits.
    if not found or not beta_reserve(who, call_cap, token_cap, cost) then return false; end if;

    update beta_holds h
    set calls = h.calls - 1, reserved_tokens = h.reserved_tokens - cost, attempts = attempt
    where h.tester = who and h.day = today and h.request_id = rid;
    return true;
end $$;

-- Give back what the turn did not use. Safe to repeat.
create function sourcebound.beta_release(who uuid, rid uuid) returns void
language sql volatile security definer
set search_path = pg_catalog, sourcebound, pg_temp
as $$
    update beta_holds set closed = true where tester = who and request_id = rid
$$;

-- Same signature as before. Capacity set aside by an active turn is not available.
create or replace function sourcebound.beta_allowance(who uuid, call_cap int, token_cap int)
returns table(calls_remaining int, tokens_remaining bigint, shared_exhausted boolean, resets_at text)
language sql stable security definer
set search_path = pg_catalog, sourcebound, pg_temp
as $$
    with clock as (select (statement_timestamp() at time zone 'UTC')::date as today),
    held as (
        select coalesce(sum(calls), 0) as calls,
               coalesce(sum(reserved_tokens), 0) as tokens,
               coalesce(sum(calls) filter (where tester = who), 0) as own_calls,
               coalesce(sum(reserved_tokens) filter (where tester = who), 0) as own_tokens
        from beta_holds cross join clock
        where day = today and not closed and expires_at > statement_timestamp()
    )
    select greatest(t.call_limit - coalesce(u.calls, 0) - held.own_calls, 0)::int,
           greatest(t.token_limit - coalesce(u.reserved_tokens, 0) - held.own_tokens, 0)::bigint,
           coalesce(d.calls, 0) + held.calls >= call_cap
               or coalesce(d.reserved_tokens, 0) + held.tokens >= token_cap,
           to_char(clock.today + 1, 'YYYY-MM-DD') || 'T00:00:00Z'
    from beta_testers t cross join clock cross join held
    left join beta_usage u on u.tester=t.id and u.day=clock.today
    left join daily_usage d on d.day=clock.today
    where t.id=who and t.revoked_at is null and t.expires_at > statement_timestamp()
$$;

revoke execute on function
    sourcebound.beta_admit(uuid, uuid, int, int, int, int, int, int, int),
    sourcebound.beta_charge(uuid, uuid, int, int, int, int),
    sourcebound.beta_release(uuid, uuid) from public;
grant execute on function
    sourcebound.beta_admit(uuid, uuid, int, int, int, int, int, int, int),
    sourcebound.beta_charge(uuid, uuid, int, int, int, int),
    sourcebound.beta_release(uuid, uuid) to sourcebound_api;
