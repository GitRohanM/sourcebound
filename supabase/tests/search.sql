-- Sourcebound | PostgreSQL keyword regression checks
-- Run as one read-only statement in psql or the Supabase SQL editor.
-- No tables, credentials, vector extension, network or model calls are needed.
-- The first three match columns illustrate earlier alternatives. Only literal_pass
-- is an assertion. Each fixture requests one literal. This does not benchmark RAG.
-- In the application, extract tokens once at ingestion, store text[] with a GIN
-- index, and bind the query tokens as a parameter. Keep prose search separate.
WITH examples(id, needle, passage, expected) AS (
  VALUES
    ( 1, 'response_model_exclude_unset', '@app.get("/", response_model_exclude_unset=True)', true),
    ( 2, 'response_model_exclude_unset', 'response model exclude unset', false),
    ( 3, 'response_model_exclude_unset', 'Set the response status code.', false),
    ( 4, 'response_model_exclude_unset', 'response_model_exclude_unset_extra', false),
    ( 5, '--reload', 'uvicorn main:app --reload', true),
    ( 6, '--reload', 'Reload the browser.', false),
    ( 7, '--reload', 'uvicorn main:app --reload-dir src', false),
    ( 8, 'use_cache=False', 'Depends(get_value, use_cache = False)', true),
    ( 9, 'use_cache=False', 'Depends(get_value, use_cache=True)', false),
    (10, 'use_cache=False', 'You can use cache. False alarms happen.', false),
    (11, 'X-Accel-Buffering', 'Header x-accel-buffering: no', true),
    (12, 'X-Accel-Buffering', 'X Accel Buffering', false),
    (13, 'RequestValidationError', 'handler(exc: RequestValidationError)', true),
    (14, 'RequestValidationError', 'CustomRequestValidationError', false),
    (15, 'use_cache', 'Depends(get_value, use_cache=False)', true),
    (16, '', 'This query contains no identifier.', false)
),
-- Minimal grammar for these fixtures. Extract complete words before filtering
-- so that a longer variable or flag never counts as an exact match.
-- Preserve the original source separately for display. Lowercase only for search.
tokens AS (
  SELECT e.*,
    ARRAY(
      SELECT DISTINCT term
      FROM regexp_matches(
        e.passage,
        '(--[A-Za-z][A-Za-z0-9_-]*|[A-Za-z_][A-Za-z0-9_]*(?:-[A-Za-z0-9_]+)*)(?:[[:blank:]]*=[[:blank:]]*([A-Za-z0-9_]+))?',
        'g'
      ) AS r(parts)
      CROSS JOIN LATERAL (
        VALUES (lower(parts[1])), (lower(parts[1] || '=' || parts[2]))
      ) AS v(term)
      WHERE term IS NOT NULL
        AND (parts[1] ~ '[_-]|[a-z][A-Z]' OR parts[2] IS NOT NULL)
      ORDER BY term
    ) AS symbols
  FROM examples e
),
checks AS (
  SELECT id, needle, passage, expected,
    to_tsvector('english', passage) @@ websearch_to_tsquery('english', needle) AS web_match,
    to_tsvector('simple', passage) @@ plainto_tsquery('simple', needle) AS simple_match,
    to_tsvector('english', passage) @@
      replace(plainto_tsquery('english', needle)::text, ' & ', ' | ')::tsquery AS broad_or_match,
    needle <> '' AND symbols && ARRAY[lower(regexp_replace(needle, '[[:blank:]]*=[[:blank:]]*', '=', 'g'))] AS literal_match
  FROM tokens
)
SELECT id, needle, passage, expected, web_match, simple_match, broad_or_match,
       literal_match, literal_match = expected AS literal_pass,
       count(*) FILTER (WHERE literal_match IS DISTINCT FROM expected) OVER () AS total_literal_failures
FROM checks
ORDER BY id;
