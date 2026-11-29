-- 1. ユーザーが付ける状態(重要/保留/参考)
create table if not exists user_articles (
  user_id    uuid    not null references profile(id) on delete cascade,
  article_id integer not null references articles(id) on delete cascade,
  status     text    not null check (status in ('important', 'hold', 'reference')),
  updated_at timestamptz not null default now(),
  primary key (user_id, article_id)
);
create index if not exists user_articles_user_status_idx on user_articles (user_id, status);

-- 4. RLS (Pythonはservice_roleキーで動かすのでRLSを素通りする。アプリ側用)
alter table user_articles       enable row level security;


drop policy if exists "own user_articles" on user_articles;
create policy "own user_articles" on user_articles
  for all using (user_id = auth.uid()) with check (user_id = auth.uid());


