/**
 * CLI: Export serve mcp_request_log rows as JSON Lines to stdout.
 *
 * Usage:
 *   bun scripts/readers-report/cli-serve-export.ts [--days 14] [--now ISO_UTC]
 *
 * Connection: set GBRAIN_READERS_DB env var to either:
 *   - A postgres:// or postgresql:// URL (uses Bun.SQL)
 *   - A PGLite data directory path, optionally prefixed with "pglite:"
 *
 * PGLite read-only caution:
 *   PGLite opens its data directory read-write at the file level even inside
 *   a READ ONLY transaction. The read-only guarantee for PGLite is the
 *   transaction itself (BEGIN READ ONLY prevents writes at the SQL level).
 *   The operator should point GBRAIN_READERS_DB at a directory they control.
 *   Do NOT open the running brain's live data directory from a second process
 *   — this can cause data corruption or lock contention.
 */

import {
  exportServeRows,
  toJsonLines,
  type SqlRunner,
  type ExportRow,
} from './serve-export.ts';

function parseArgs(argv: string[]): { days: number; nowMs: number } {
  let days = 14;
  let nowMs = Date.now();

  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--days' && i + 1 < argv.length) {
      days = parseInt(argv[++i], 10);
      if (isNaN(days) || days <= 0) {
        process.stderr.write('serve-export: --days must be a positive integer\n');
        process.exit(2);
      }
    } else if (argv[i] === '--now' && i + 1 < argv.length) {
      const parsed = Date.parse(argv[++i]);
      if (isNaN(parsed)) {
        process.stderr.write('serve-export: --now must be a valid ISO-8601 timestamp\n');
        process.exit(2);
      }
      nowMs = parsed;
    }
  }

  return { days, nowMs };
}

async function main(): Promise<void> {
  const { days, nowMs } = parseArgs(process.argv.slice(2));

  const dbEnv = process.env.GBRAIN_READERS_DB;
  if (!dbEnv) {
    process.stderr.write('serve-export: GBRAIN_READERS_DB is not set\n');
    process.exit(2);
  }

  let runner: SqlRunner;

  if (dbEnv.startsWith('postgres://') || dbEnv.startsWith('postgresql://')) {
    const { SQL } = await import('bun');
    const sql = new SQL(dbEnv);
    runner = {
      exec: (s: string) => sql.unsafe(s).then(() => {}),
      close: () => sql.close(),
      query: <T = Record<string, unknown>>(s: string, params?: unknown[]) =>
        sql.unsafe(s, params as never[]).then((rows: T[]) => ({ rows })),
    };
  } else {
    const { PGlite } = await import('@electric-sql/pglite');
    const dirPath = dbEnv.startsWith('pglite:') ? dbEnv.slice(7) : dbEnv;
    const pglite = new PGlite(dirPath);
    runner = {
      exec: (s: string) => pglite.exec(s).then(() => {}),
      close: () => pglite.close(),
      query: <T = Record<string, unknown>>(s: string, params?: unknown[]) =>
        pglite.query<T>(s, params as never[]).then((res) => ({ rows: res.rows as T[] })),
    };
  }

  const startMs = nowMs - days * 24 * 60 * 60 * 1000;
  const rows: ExportRow[] = await exportServeRows(runner, { startMs, endMs: nowMs });
  process.stdout.write(toJsonLines(rows));
  await runner.close?.();
  process.exit(0);
}

if (import.meta.main) {
  main().catch((err: unknown) => {
    const name = err instanceof Error ? err.constructor.name : 'Error';
    process.stderr.write(`serve-export: failed (${name})\n`);
    process.exit(1);
  });
}
