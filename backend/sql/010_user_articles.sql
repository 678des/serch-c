create table user_articles(
    user_id uuid not null references profile(id) on delete cascade,
    article_id uuid not null references articles(id) on delete cascade,
    status text not null check (status in ('important','hold','reference')),
    updated_at timestamptz not null default now(),
    primary key (user_id,article_id)
);
create index on user_articles (user_id,status);