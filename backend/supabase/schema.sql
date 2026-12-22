-- Tables for the lead desk backend. RLS is on with no policies: only the secret key (server side) can use them.
create table public.runs (
  id bigint generated always as identity primary key,
  status text not null default 'running' check (status in ('running','done','failed')),
  started_at timestamptz not null default now(),
  finished_at timestamptz,
  log jsonb not null default '[]'::jsonb,
  stats jsonb not null default '{}'::jsonb,
  error text
);
create table public.leads (
  id text primary key,
  name_key text not null unique,
  run_id bigint references public.runs(id) on delete set null,
  created_at timestamptz not null default now(),
  data jsonb not null
);
create index leads_created_at_idx on public.leads (created_at desc);
create index leads_run_id_idx on public.leads (run_id);
create table public.seen (
  name_key text primary key,
  reason text,
  at timestamptz not null default now()
);
alter table public.runs enable row level security;
alter table public.leads enable row level security;
alter table public.seen enable row level security;

-- Added with the outreach agent (Session 4). One conversation per lead; the agent's state lives in data.
create table public.outreach (
  lead_id text primary key,  -- the lead itself may live in HubSpot, so no foreign key
  status text not null check (status in ('sending','failed','waiting','needs_you','booked','closed')),
  locked_until timestamptz not null default '1970-01-01T00:00:00Z',  -- one worker per conversation at a time
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  data jsonb not null
);
create index outreach_status_idx on public.outreach (status);
alter table public.outreach enable row level security;

-- What people did with each draft (Session 3): the latest decision per lead. The Learning page and the next drafts use it.
create table public.reviews (
  lead_id text primary key,
  at timestamptz not null,
  data jsonb not null
);
create index reviews_at_idx on public.reviews (at desc);
alter table public.reviews enable row level security;
