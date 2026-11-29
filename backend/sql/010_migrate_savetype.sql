INSERT INTO user_articles (user_id, article_id, status, updated_at)
SELECT
  'c502c5ad-a051-4495-87da-e478a6436d9c',
  id,
  CASE save_type
    WHEN 'important' THEN 'important'
    WHEN 'later'     THEN 'hold'
    WHEN 'done'      THEN 'reference'
  END,
  created_at
FROM articles
WHERE save_type IS NOT NULL;

alter table articles
drop column save_type;