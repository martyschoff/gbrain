-- Read-only export of serve's request log for the readers weekly report.
-- Covers 14 days so the report can compare with the previous week.
-- Selects no params and no error_message; connection comes from the environment only.
-- This file is the human-readable counterpart of SERVE_EXPORT_SQL in serve-export.ts
-- (which uses $1/$2 parameters instead of now()).

BEGIN READ ONLY;

SELECT created_at, agent_name, token_name, operation, status
FROM mcp_request_log
WHERE created_at >= now() - interval '14 days'
  AND created_at < now()
ORDER BY created_at;

ROLLBACK;
