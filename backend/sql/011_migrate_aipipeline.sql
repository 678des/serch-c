-- 実際のスキーマ(articles.id = bigint、テーブル名 = profile)に合わせた修正
-- Supabase の SQL Editor で上から順に実行する

-- 1. profile に通知用の列を追加
alter table profile
  add column if not exists line_user_id text,                       -- LINEのpush先
  add column if not exists daily_limit  int not null default 5;     -- 1日の通知上限

-- 2. article_id を articles.id(bigint)に合わせる
alter table user_articles       alter column article_id type bigint;
alter table user_article_scores alter column article_id type bigint;

-- 3. 未採点の記事を取る関数を作り直す(戻り値の id を bigint にする)
drop function if exists unjudged_for_user(uuid, int, int);

create function unjudged_for_user(p_user uuid, p_days int default 3, p_limit int default 100)
returns table (id bigint, title text, summary text, url text)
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

-- 4. 自分のLINEユーザーIDを入れる(後でやってもよい。DRY_RUNなら不要)
-- update profile set line_user_id = 'Uxxxxxxxx...' where id = '<自分のprofile.id>';