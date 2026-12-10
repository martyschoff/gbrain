import { describe, it, expect, beforeEach, afterEach } from 'bun:test';
import { PGlite } from '@electric-sql/pglite';
import { $ } from 'bun';
import { mkdtemp, rm } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import {
  SERVE_EXPORT_SQL,
  BEGIN_READ_ONLY_SQL,
  END_READ_ONLY_SQL,
  assertReadOnlySql,
  exportServeRows,
  toJsonLines,
  type SqlRunner,
  type ExportRow,
} from '../scripts/readers-report/serve-export';

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

const DAY_MS = 24 * 60 * 60 * 1000;

async function createTableAndSeed(
  pglite: PGlite,
  nowMs: number,
): Promise<void> {
  await pglite.exec(`
    CREATE TABLE mcp_request_log (
      id SERIAL PRIMARY KEY,
      token_name TEXT,
      agent_name TEXT,
      operation TEXT NOT NULL,
      latency_ms INTEGER NOT NULL DEFAULT 0,
      status TEXT NOT NULL,
      params TEXT,
      error_message TEXT,
      created_at TIMESTAMPTZ NOT NULL
    )
  `);

  const now = new Date(nowMs);
  const inWindow1 = new Date(nowMs - 3 * DAY_MS).toISOString();
  const inWindow2 = new Date(nowMs - 1 * DAY_MS).toISOString();
  const inWindow3 = new Date(nowMs - 5 * DAY_MS).toISOString();
  const older1 = new Date(nowMs - 10 * DAY_MS).toISOString();
  const older2 = new Date(nowMs - 8 * DAY_MS).toISOString();
  const boundaryStart = new Date(nowMs - 7 * DAY_MS).toISOString();
  const boundaryEnd = new Date(nowMs).toISOString();

  // Rows inside the 7-day window
  await pglite.query(
    `INSERT INTO mcp_request_log (token_name, agent_name, operation, latency_ms, status, params, error_message, created_at)
     VALUES ($1, $2, $3, $4, $5, $6, $7, $8)`,
    ['tok-a', 'agent-x', 'read', 12, 'ok', 'ZZ-QUERY-TEXT', 'ZZ-FACT-BODY', inWindow3],
  );
  await pglite.query(
    `INSERT INTO mcp_request_log (token_name, agent_name, operation, latency_ms, status, params, error_message, created_at)
     VALUES ($1, $2, $3, $4, $5, $6, $7, $8)`,
    ['tok-b', 'agent-y', 'write', 34, 'ok', 'ZZ-QUERY-TEXT', null, inWindow1],
  );
  await pglite.query(
    `INSERT INTO mcp_request_log (token_name, agent_name, operation, latency_ms, status, params, error_message, created_at)
     VALUES ($1, $2, $3, $4, $5, $6, $7, $8)`,
    [null, null, 'delete', 56, 'error', null, 'ZZ-FACT-BODY', inWindow2],
  );

  // Rows outside the window (older)
  await pglite.query(
    `INSERT INTO mcp_request_log (token_name, agent_name, operation, latency_ms, status, params, error_message, created_at)
     VALUES ($1, $2, $3, $4, $5, $6, $7, $8)`,
    ['tok-c', 'agent-z', 'read', 78, 'ok', 'ZZ-QUERY-TEXT', 'ZZ-FACT-BODY', older1],
  );
  await pglite.query(
    `INSERT INTO mcp_request_log (token_name, agent_name, operation, latency_ms, status, params, error_message, created_at)
     VALUES ($1, $2, $3, $4, $5, $6, $7, $8)`,
    ['tok-d', 'agent-w', 'read', 90, 'ok', null, null, older2],
  );

  // Boundary rows: exactly at start (included) and exactly at end (excluded)
  await pglite.query(
    `INSERT INTO mcp_request_log (token_name, agent_name, operation, latency_ms, status, params, error_message, created_at)
     VALUES ($1, $2, $3, $4, $5, $6, $7, $8)`,
    ['tok-e', 'agent-boundary-start', 'read', 1, 'ok', null, null, boundaryStart],
  );
  await pglite.query(
    `INSERT INTO mcp_request_log (token_name, agent_name, operation, latency_ms, status, params, error_message, created_at)
     VALUES ($1, $2, $3, $4, $5, $6, $7, $8)`,
    ['tok-f', 'agent-boundary-end', 'read', 2, 'ok', null, null, boundaryEnd],
  );
}

function makeRecordingRunner(inner: SqlRunner): {
  runner: SqlRunner;
  statements: string[];
} {
  const statements: string[] = [];
  return {
    statements,
    runner: {
      exec: async (sql: string) => {
        statements.push(sql);
        return inner.exec(sql);
      },
      query: async <T = Record<string, unknown>>(sql: string, params?: unknown[]) => {
        statements.push(sql);
        return inner.query<T>(sql, params);
      },
    },
  };
}

function pgliteRunner(pglite: PGlite): SqlRunner {
  return {
    exec: (s: string) => pglite.exec(s).then(() => {}),
    query: <T = Record<string, unknown>>(s: string, params?: unknown[]) =>
      pglite.query<T>(s, params as never[]).then((res) => ({ rows: res.rows as T[] })),
  };
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

describe('SERVE_EXPORT_SQL', () => {
  it('passes assertReadOnlySql', () => {
    expect(() => assertReadOnlySql(SERVE_EXPORT_SQL)).not.toThrow();
  });

  it('starts with SELECT', () => {
    expect(SERVE_EXPORT_SQL.trimStart().toUpperCase().startsWith('SELECT')).toBe(true);
  });

  it('does not contain INSERT, UPDATE, DELETE, DDL, or COPY TO', () => {
    const upper = SERVE_EXPORT_SQL.toUpperCase();
    expect(upper).not.toMatch(/\bINSERT\b/);
    expect(upper).not.toMatch(/\bUPDATE\b/);
    expect(upper).not.toMatch(/\bDELETE\b/);
    expect(upper).not.toMatch(/\bCREATE\b/);
    expect(upper).not.toMatch(/\bALTER\b/);
    expect(upper).not.toMatch(/\bDROP\b/);
    expect(upper).not.toMatch(/\bTRUNCATE\b/);
    expect(upper).not.toMatch(/\bCOPY\b/);
  });

  it('does not select params or error_message', () => {
    const upper = SERVE_EXPORT_SQL.toUpperCase();
    expect(upper).not.toMatch(/\bPARAMS\b/);
    expect(upper).not.toMatch(/\bERROR_MESSAGE\b/);
  });
});

describe('assertReadOnlySql', () => {
  it('rejects stacked statements: SELECT 1; DELETE FROM x', () => {
    expect(() => assertReadOnlySql('SELECT 1; DELETE FROM x')).toThrow();
  });

  it('rejects WITH x AS (DELETE ...) SELECT', () => {
    expect(() =>
      assertReadOnlySql('WITH x AS (DELETE FROM t RETURNING *) SELECT * FROM x'),
    ).toThrow();
  });

  it('rejects COPY (SELECT 1) TO STDOUT', () => {
    expect(() => assertReadOnlySql('COPY (SELECT 1) TO STDOUT')).toThrow();
  });

  it('rejects CREATE TABLE', () => {
    expect(() => assertReadOnlySql('CREATE TABLE t (id INT)')).toThrow();
  });

  it('rejects SELECT * INTO t FROM x', () => {
    expect(() => assertReadOnlySql('SELECT * INTO t FROM x')).toThrow();
  });

  it('accepts a plain SELECT', () => {
    expect(() => assertReadOnlySql('SELECT 1')).not.toThrow();
  });

  it('accepts SELECT with trailing semicolon', () => {
    expect(() => assertReadOnlySql('SELECT 1;')).not.toThrow();
  });

  it('strips comments before checking', () => {
    expect(() =>
      assertReadOnlySql('-- this is a comment\nSELECT 1'),
    ).not.toThrow();
  });
});

describe('exportServeRows', () => {
  let pglite: PGlite;
  const nowMs = Date.parse('2025-06-15T12:00:00.000Z');

  beforeEach(async () => {
    pglite = new PGlite();
    await createTableAndSeed(pglite, nowMs);
  });

  afterEach(async () => {
    await pglite.close();
  });

  it('returns only rows in the half-open window [start, end)', async () => {
    const startMs = nowMs - 7 * DAY_MS;
    const rows = await exportServeRows(pgliteRunner(pglite), { startMs, endMs: nowMs });

    // Should include: inWindow3 (5d ago), inWindow1 (3d ago), inWindow2 (1d ago), boundaryStart (7d ago)
    // Should exclude: older1 (10d), older2 (8d), boundaryEnd (exactly at end, excluded)
    expect(rows.length).toBe(4);

    // All created_at should be within [startMs, endMs)
    for (const row of rows) {
      const ts = Date.parse(row.created_at);
      expect(ts).toBeGreaterThanOrEqual(startMs);
      expect(ts).toBeLessThan(nowMs);
    }
  });

  it('returns rows ordered by created_at', async () => {
    const startMs = nowMs - 7 * DAY_MS;
    const rows = await exportServeRows(pgliteRunner(pglite), { startMs, endMs: nowMs });

    for (let i = 1; i < rows.length; i++) {
      expect(Date.parse(rows[i].created_at)).toBeGreaterThanOrEqual(
        Date.parse(rows[i - 1].created_at),
      );
    }
  });

  it('output rows have exactly the five expected fields', async () => {
    const startMs = nowMs - 7 * DAY_MS;
    const rows = await exportServeRows(pgliteRunner(pglite), { startMs, endMs: nowMs });

    const expectedKeys = ['created_at', 'agent_name', 'token_name', 'operation', 'status'];
    for (const row of rows) {
      expect(Object.keys(row).sort()).toEqual(expectedKeys.sort());
    }
  });

  it('sentinel strings from params/error_message are absent from output', async () => {
    const startMs = nowMs - 7 * DAY_MS;
    const rows = await exportServeRows(pgliteRunner(pglite), { startMs, endMs: nowMs });
    const jsonl = toJsonLines(rows);

    expect(jsonl).not.toContain('ZZ-QUERY-TEXT');
    expect(jsonl).not.toContain('ZZ-FACT-BODY');
  });

  it('created_at values are ISO-8601 UTC strings', async () => {
    const startMs = nowMs - 7 * DAY_MS;
    const rows = await exportServeRows(pgliteRunner(pglite), { startMs, endMs: nowMs });

    for (const row of rows) {
      expect(row.created_at).toMatch(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/);
    }
  });

  it('agent_name and token_name can be null', async () => {
    const startMs = nowMs - 7 * DAY_MS;
    const rows = await exportServeRows(pgliteRunner(pglite), { startMs, endMs: nowMs });

    const nullTokenRow = rows.find((r) => r.token_name === null);
    expect(nullTokenRow).toBeDefined();
    expect(nullTokenRow!.agent_name).toBeNull();
  });
});

describe('read-only enforcement', () => {
  let pglite: PGlite;
  const nowMs = Date.parse('2025-06-15T12:00:00.000Z');

  beforeEach(async () => {
    pglite = new PGlite();
    await createTableAndSeed(pglite, nowMs);
  });

  afterEach(async () => {
    await pglite.close();
  });

  it('BEGIN READ ONLY sets transaction_read_only to on', async () => {
    const runner = pgliteRunner(pglite);
    await runner.exec(BEGIN_READ_ONLY_SQL);
    const result = await runner.query<{ ro: string }>(
      "SELECT current_setting('transaction_read_only') AS ro",
    );
    expect(result.rows[0].ro).toBe('on');
    await runner.exec(END_READ_ONLY_SQL);
  });

  it('INSERT inside a READ ONLY transaction is refused', async () => {
    const runner = pgliteRunner(pglite);
    await runner.exec(BEGIN_READ_ONLY_SQL);

    let caught = false;
    try {
      await runner.query(
        `INSERT INTO mcp_request_log (operation, latency_ms, status, created_at)
         VALUES ('hack', 0, 'ok', now())`,
      );
    } catch (err: unknown) {
      caught = true;
      const msg = err instanceof Error ? err.message : String(err);
      expect(msg.toLowerCase()).toContain('read-only');
    }

    expect(caught).toBe(true);
    await runner.exec(END_READ_ONLY_SQL);
  });

  it('executes statements in the correct order', async () => {
    const inner = pgliteRunner(pglite);
    const { runner, statements } = makeRecordingRunner(inner);

    const startMs = nowMs - 7 * DAY_MS;
    await exportServeRows(runner, { startMs, endMs: nowMs });

    expect(statements.length).toBe(4);
    expect(statements[0]).toBe(BEGIN_READ_ONLY_SQL);
    expect(statements[1]).toContain('transaction_read_only');
    expect(statements[2]).toContain('SELECT');
    expect(statements[2]).toContain('mcp_request_log');
    expect(statements[3]).toBe(END_READ_ONLY_SQL);
  });
});

describe('toJsonLines', () => {
  it('produces one JSON object per line with trailing newline', () => {
    const rows: ExportRow[] = [
      {
        created_at: '2025-06-10T00:00:00.000Z',
        agent_name: 'a',
        token_name: 't',
        operation: 'read',
        status: 'ok',
      },
      {
        created_at: '2025-06-11T00:00:00.000Z',
        agent_name: null,
        token_name: null,
        operation: 'write',
        status: 'error',
      },
    ];
    const output = toJsonLines(rows);
    const lines = output.split('\n').filter((l) => l.length > 0);
    expect(lines.length).toBe(2);
    expect(output.endsWith('\n')).toBe(true);

    const parsed = JSON.parse(lines[0]);
    expect(Object.keys(parsed).sort()).toEqual(
      ['agent_name', 'created_at', 'operation', 'status', 'token_name'].sort(),
    );
  });

  it('produces empty string with trailing newline for empty input', () => {
    const output = toJsonLines([]);
    expect(output).toBe('\n');
  });
});

describe('CLI', () => {
  let tmpDir: string;

  beforeEach(async () => {
    tmpDir = await mkdtemp(join(tmpdir(), 'serve-export-test-'));
  });

  afterEach(async () => {
    await rm(tmpDir, { recursive: true, force: true });
  });

  it('exits 2 with stderr message when GBRAIN_READERS_DB is not set', async () => {
    const proc = Bun.spawn(
      [process.execPath, 'scripts/readers-report/cli-serve-export.ts'],
      {
        env: { ...process.env, GBRAIN_READERS_DB: '' },
        stdout: 'pipe',
        stderr: 'pipe',
      },
    );
    const exitCode = await proc.exited;
    const stderr = await new Response(proc.stderr).text();

    expect(exitCode).toBe(2);
    expect(stderr).toContain('GBRAIN_READERS_DB is not set');
  });

  it('exits 0 and writes JSONL to stdout with a pglite directory', async () => {
    const nowMs = Date.parse('2025-06-15T12:00:00.000Z');
    const dataDir = join(tmpDir, 'pgdata');

    // Create and seed the database
    const setup = new PGlite(dataDir);
    await createTableAndSeed(setup, nowMs);
    await setup.close();

    const nowIso = new Date(nowMs).toISOString();
    const proc = Bun.spawn(
      [
        process.execPath,
        'scripts/readers-report/cli-serve-export.ts',
        '--days', '7',
        '--now', nowIso,
      ],
      {
        env: { ...process.env, GBRAIN_READERS_DB: `pglite:${dataDir}` },
        stdout: 'pipe',
        stderr: 'pipe',
      },
    );
    const exitCode = await proc.exited;
    const stdout = await new Response(proc.stdout).text();
    const stderr = await new Response(proc.stderr).text();

    expect(exitCode).toBe(0);

    // Parse JSONL output
    const lines = stdout.split('\n').filter((l) => l.length > 0);
    expect(lines.length).toBeGreaterThan(0);

    for (const line of lines) {
      const obj = JSON.parse(line);
      expect(Object.keys(obj).sort()).toEqual(
        ['agent_name', 'created_at', 'operation', 'status', 'token_name'].sort(),
      );
    }

    // stderr must never contain the connection string
    expect(stderr).not.toContain(dataDir);
    expect(stderr).not.toContain('pglite:');
  });

  it('stderr never contains the connection string on success', async () => {
    const nowMs = Date.parse('2025-06-15T12:00:00.000Z');
    const dataDir = join(tmpDir, 'pgdata2');

    const setup = new PGlite(dataDir);
    await createTableAndSeed(setup, nowMs);
    await setup.close();

    const nowIso = new Date(nowMs).toISOString();
    const proc = Bun.spawn(
      [
        process.execPath,
        'scripts/readers-report/cli-serve-export.ts',
        '--days', '7',
        '--now', nowIso,
      ],
      {
        env: { ...process.env, GBRAIN_READERS_DB: `pglite:${dataDir}` },
        stdout: 'pipe',
        stderr: 'pipe',
      },
    );
    await proc.exited;
    const stderr = await new Response(proc.stderr).text();

    // The connection string / path must never appear in stderr
    expect(stderr).not.toContain(dataDir);
    expect(stderr).not.toContain('pglite:');
  });
});
