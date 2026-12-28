-- Invitations are issued only by an operator. No names, questions or model output.
create table sourcebound.beta_testers (
    id uuid primary key default gen_random_uuid(),
    label text unique not null check (label ~ '^[a-z0-9-]{1,32}$'),
    token_hash text unique not null check (token_hash ~ '^[0-9a-f]{64}$'),
    call_limit int not null check (call_limit > 0),
    token_limit int not null check (token_limit > 0),
    expires_at timestamptz not null,
    revoked_at timestamptz
);

create table sourcebound.beta_usage (
    tester uuid references sourcebound.beta_testers not null,
    day date not null,
    calls int not null,
    reserved_tokens bigint not null,
    primary key (tester, day)
);

create table sourcebound.beta_responses (
    request_id uuid primary key,
    tester uuid references sourcebound.beta_testers not null,
    completed_at timestamptz not null default now(),
    outcome text not null check (outcome in (
        'answered','abstained','clarification','quota','grader',
        'generation','citation','timeout','unavailable'
    )),
    total_ms int not null check (total_ms >= 0),
    first_claim_ms int check (first_claim_ms between 0 and total_ms),
    citations int not null check (citations >= 0),
    helpful boolean,
    supported boolean,
    check (supported is null or (outcome = 'answered' and citations > 0))
);
create index beta_completed on sourcebound.beta_responses (completed_at);
alter table sourcebound.beta_testers enable row level security;
alter table sourcebound.beta_usage enable row level security;
alter table sourcebound.beta_responses enable row level security;
revoke all on sourcebound.beta_testers, sourcebound.beta_usage, sourcebound.beta_responses
    from public, sourcebound_api;

create function sourcebound.beta_auth(code_hash text) returns uuid
language sql stable security definer set search_path = pg_catalog, sourcebound, pg_temp
as $$
    select id from beta_testers
    where token_hash = code_hash and revoked_at is null and expires_at > statement_timestamp()
$$;

-- Serialize reservations for one tester. Both counters commit together, including
-- when a provider subsequently fails. Refusal must increment neither counter.
create function sourcebound.beta_reserve(who uuid, call_cap int, token_cap int, cost int)
returns boolean language plpgsql volatile security definer
set search_path = pg_catalog, sourcebound, pg_temp
as $$
declare
    today date := (now() at time zone 'UTC')::date;
    limits beta_testers%rowtype;
    used beta_usage%rowtype;
begin
    select * into limits from beta_testers where id = who for update;
    if not found or limits.revoked_at is not null or limits.expires_at <= clock_timestamp()
       or cost is null or cost <= 0 then return false; end if;

    select * into used from beta_usage where tester = who and day = today;
    if coalesce(used.calls, 0) >= limits.call_limit
        or coalesce(used.reserved_tokens, 0) + cost > limits.token_limit
    then return false; end if;
    if not reserve_call(call_cap, token_cap, cost) then return false; end if;

    insert into beta_usage as u (tester, day, calls, reserved_tokens)
    values (who, today, 1, cost)
    on conflict (tester, day) do update
        set calls = u.calls + 1, reserved_tokens = u.reserved_tokens + cost;
    return true;
end $$;

create function sourcebound.beta_record(who uuid, rid uuid, result text, elapsed int,
                                        first_ms int, refs int)
returns void language sql volatile security definer
set search_path = pg_catalog, sourcebound, pg_temp
as $$
    insert into beta_responses (tester, request_id, outcome, total_ms, first_claim_ms, citations)
    values (who, rid, result, elapsed, first_ms, refs)
$$;

-- Updating a vote cannot increase the response count. Other testers' IDs and
-- unknown IDs behave identically. Only answered turns have assessable citations.
create function sourcebound.beta_feedback(who uuid, rid uuid, vote boolean, support boolean)
returns boolean language sql volatile security definer
set search_path = pg_catalog, sourcebound, pg_temp
as $$
    with saved as (
        update beta_responses r set helpful = vote, supported = support
        from beta_testers t
        where r.request_id = rid and r.tester = who and t.id = who
          and t.revoked_at is null and t.expires_at > statement_timestamp()
          and r.outcome in ('answered','abstained','clarification')
          and (support is null or (r.outcome = 'answered' and r.citations > 0))
        returning 1
    ) select exists(select from saved)
$$;

revoke execute on function sourcebound.beta_auth, sourcebound.beta_reserve,
    sourcebound.beta_record, sourcebound.beta_feedback from public;
grant execute on function sourcebound.beta_auth, sourcebound.beta_reserve,
    sourcebound.beta_record, sourcebound.beta_feedback to sourcebound_api;
