**Funnel gate logs page slug, source and timestamp per call, and a standalone weekly readers report reads them.**

### Added
- Gate log lines now end with `ts=` and, per tool call, `op= tool= slug= source=` (slug and known source names only, never query text or bodies).
- `scripts/readers-report/`: weekly HTML/text report (launchd template, file or command sender, no credentials stored). See `docs/grok/shared-brain/readers-report.md`.
