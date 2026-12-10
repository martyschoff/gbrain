**Funnel gate logs page slug, source and timestamp per call, and a standalone weekly readers report reads them.**

### Added
- Gate log lines now end with `ts=` and, per tool call, `op= tool= slug= source=` (slug and known source names only, never query text or bodies).
- `scripts/readers-report/`: weekly HTML/text report (launchd template, file or command sender, no credentials stored). See `docs/grok/shared-brain/readers-report.md`.
- AgentMail API sender (key from env or a 0600 key file, never logged), `to`/`cc` recipients, from name and sign-off, fallback to .html/.txt/.eml files when sending fails; read-only serve-log export (`cli-serve-export.ts`, `serve-export.sql`); "searches don't name a page" note.
- Round-1 QA fixes: "not opened by name" wording with a search caveat, dash for writers with no logged pages, source-share footnote, env vars no longer force the AgentMail sender kind, plus assorted Lows.
