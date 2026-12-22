-- Looks for replies every 5 minutes while a conversation is open. It also notices bounces and silence.
-- Nothing to fill in but the address: Supabase makes up the secret, and only the backend can read it.

create extension if not exists pg_cron;
create extension if not exists pg_net;

create table if not exists public.app_secrets (
  name text primary key,
  value text not null
);
alter table public.app_secrets enable row level security;  -- no policies: only the backend's secret key can read it
revoke all on public.app_secrets from anon, authenticated;
insert into public.app_secrets (name, value)
  values ('reply_check', replace(gen_random_uuid()::text || gen_random_uuid()::text, '-', ''))
  on conflict (name) do nothing;

select cron.schedule('lead-desk-reply-check', '*/5 * * * *', $$
  select net.http_post(
    url := 'https://YOUR-BACKEND.vercel.app/inbound/' || s.value,
    headers := '{"content-type": "application/json"}'::jsonb,
    body := '{}'::jsonb,
    timeout_milliseconds := 240000)
  from public.app_secrets s
  where s.name = 'reply_check'
    and exists (select 1 from public.outreach where status in ('waiting', 'booked'));
$$);

-- To stop it: select cron.unschedule('lead-desk-reply-check');
