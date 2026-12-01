-- ============================================================================
-- Shadow · Supabase setup: user profiles
--
-- Run once in your Supabase project:
--   Dashboard → SQL Editor → New query → paste this file → Run.
-- (The first-run setup screen has a "Copy SQL" button for this file.)
-- Safe to run again: every statement is idempotent.
--
-- What it creates
--   * public.profiles          one row per account: username, name, avatar
--   * row level security       a user can read / change only their own row
--   * username_available()     the live username check on sign-up/onboarding
--   * on_auth_user_created     creates the profile row for every new account
--                              (email sign-up and Google/GitHub/Discord)
-- ============================================================================

create table if not exists public.profiles (
  id          uuid primary key references auth.users (id) on delete cascade,
  username    text,
  full_name   text,
  avatar_url  text,
  created_at  timestamptz not null default now(),
  -- 3-20 letters, digits or underscores (the same rule as the dashboard).
  constraint profiles_username_format check (username is null or username ~ '^[A-Za-z0-9_]{3,20}$'),
  constraint profiles_full_name_length check (full_name is null or char_length(full_name) <= 120),
  constraint profiles_avatar_https check (avatar_url is null or (avatar_url ~ '^https://' and char_length(avatar_url) <= 1024))
);

comment on table public.profiles is 'Shadow: one row per account (username, display name, avatar).';

-- Usernames are unique regardless of case: "Sir" and "sir" are the same name.
create unique index if not exists profiles_username_lower_key
  on public.profiles (lower(username))
  where username is not null;

-- ---------------------------------------------------------------------------
-- Row level security: own row only
-- ---------------------------------------------------------------------------

alter table public.profiles enable row level security;

drop policy if exists "profiles_select_own" on public.profiles;
create policy "profiles_select_own" on public.profiles
  for select to authenticated
  using ((select auth.uid()) = id);

-- Normally the trigger below creates the row; onboarding creates it only if
-- the trigger could not (for example an account made before this SQL ran).
drop policy if exists "profiles_insert_own" on public.profiles;
create policy "profiles_insert_own" on public.profiles
  for insert to authenticated
  with check ((select auth.uid()) = id);

drop policy if exists "profiles_update_own" on public.profiles;
create policy "profiles_update_own" on public.profiles
  for update to authenticated
  using ((select auth.uid()) = id)
  with check ((select auth.uid()) = id);

-- Column privileges: signed-out visitors get nothing; signed-in users may
-- write only these columns (never id on update, never created_at).
revoke all on table public.profiles from anon, authenticated;
grant select on table public.profiles to authenticated;
grant insert (id, username, full_name, avatar_url) on table public.profiles to authenticated;
grant update (username, full_name, avatar_url) on table public.profiles to authenticated;

-- ---------------------------------------------------------------------------
-- Username availability (callable before sign-in)
-- ---------------------------------------------------------------------------
-- Returns only true/false. The caller's own current username counts as
-- available, so re-saving it in onboarding works.

create or replace function public.username_available(candidate text)
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select candidate is not null
     and candidate ~ '^[A-Za-z0-9_]{3,20}$'
     and not exists (
       select 1
       from public.profiles p
       where lower(p.username) = lower(candidate)
         and p.id is distinct from auth.uid()
     );
$$;

revoke all on function public.username_available(text) from public;
grant execute on function public.username_available(text) to anon, authenticated;

-- ---------------------------------------------------------------------------
-- Profile row for every new account
-- ---------------------------------------------------------------------------
-- Reads what sign-up sent (username, first/last name) or what the OAuth
-- provider supplied (name, avatar). An invalid or already-taken username is
-- stored as NULL, and the user picks one during onboarding — the account is
-- never blocked.

create or replace function public.handle_new_user()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  meta jsonb := coalesce(new.raw_user_meta_data, '{}'::jsonb);
  wanted text := nullif(trim(meta ->> 'username'), '');
  display_name text := nullif(trim(coalesce(
    nullif(trim(meta ->> 'full_name'), ''),
    nullif(trim(concat_ws(' ', meta ->> 'first_name', meta ->> 'last_name')), ''),
    meta ->> 'name'
  )), '');
  picture text := coalesce(meta ->> 'avatar_url', meta ->> 'picture');
begin
  if wanted is not null and (
       wanted !~ '^[A-Za-z0-9_]{3,20}$'
       or exists (select 1 from public.profiles p where lower(p.username) = lower(wanted))
     ) then
    wanted := null;
  end if;
  if picture is not null and (picture !~ '^https://' or char_length(picture) > 1024) then
    picture := null;
  end if;

  begin
    insert into public.profiles (id, username, full_name, avatar_url)
    values (new.id, wanted, left(display_name, 120), picture)
    on conflict (id) do nothing;
  exception when unique_violation then
    -- Someone took the same username at the same moment: keep the account.
    insert into public.profiles (id, username, full_name, avatar_url)
    values (new.id, null, left(display_name, 120), picture)
    on conflict (id) do nothing;
  end;
  return new;
end;
$$;

revoke all on function public.handle_new_user() from public, anon, authenticated;

drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created
  after insert on auth.users
  for each row execute function public.handle_new_user();
