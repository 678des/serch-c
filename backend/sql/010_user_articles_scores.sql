
-- 2. AIの採点結果(低スコアでも必ず行を作る = 判定済みの印)
create table if not exists user_article_scores (
  user_id     uuid    not null references profile(id) on delete cascade,
  article_id  integer not null references articles(id) on delete cascade,
  score       int     not null,
  reason      text,
  notified    boolean not null default false,
  notified_at timestamptz,
  judged_at   timestamptz not null default now(),
  primary key (user_id, article_id)
);
create index if not exists user_scores_notified_idx
  on user_article_scores (user_id, notified_at) where notified;

-- 3. そのユーザーにとって未採点の記事(直近p_days日分)
--    採点済み、または自分で状態を付けた記事は除く
create or replace function unjudged_for_user(p_user uuid, p_days int default 3, p_limit int default 100)
returns table (id int, title text, summary text, url text)
language sql stable as $$
  select a.id, a.title, a.summary, a.url
  from articles a
  where a.created_at > now() - make_interval(days => p_days)
    and not exists (
      select 1 from user_article_scores s
      where s.user_id = p_user and s.article_id = a.id
    )
    and not exists (
      select 1 from user_articles ua
      where ua.user_id = p_user and ua.article_id = a.id
    )
  order by a.created_at desc
  limit p_limit;
$$;

alter table user_article_scores enable row level security;

drop policy if exists "own scores read" on user_article_scores;
create policy "own scores read" on user_article_scores
  for select using (user_id = auth.uid());