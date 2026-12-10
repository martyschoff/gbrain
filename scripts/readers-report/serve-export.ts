export const SERVE_EXPORT_SQL: string =
  'SELECT created_at, agent_name, token_name, operation, status\n' +
  'FROM mcp_request_log\n' +
  'WHERE created_at >= $1 AND created_at < $2\n' +
  'ORDER BY created_at';

export const BEGIN_READ_ONLY_SQL = 'BEGIN READ ONLY';
export const END_READ_ONLY_SQL = 'ROLLBACK';

const FORBIDDEN_WORDS = [
  'INSERT', 'UPDATE', 'DELETE', 'MERGE', 'TRUNCATE', 'CREATE', 'ALTER',
  'DROP', 'GRANT', 'REVOKE', 'COPY', 'VACUUM', 'ANALYZE', 'REFRESH',
  'CALL', 'DO', 'INTO', 'SET', 'LOCK',
];

export function assertReadOnlySql(sql: string): void {
  // Strip single-line comments
  let stripped = sql.replace(/--[^\n]*/g, ' ');
  // Strip multi-line comments
  stripped = stripped.replace(/\/\*[\s\S]*?\*\//g, ' ');
  // Remove optional trailing semicolons (allow whitespace before)
  stripped = stripped.replace(/;\s*$/, '');
  // No stacked statements: no semicolons remaining
  if (stripped.includes(';')) {
    throw new Error('assertReadOnlySql: stacked statements are not allowed');
  }
  const trimmed = stripped.trim();
  if (!trimmed.toUpperCase().startsWith('SELECT')) {
    throw new Error('assertReadOnlySql: statement must start with SELECT');
  }
  const upper = trimmed.toUpperCase();
  for (const word of FORBIDDEN_WORDS) {
    const re = new RegExp(`\\b${word}\\b`);
    if (re.test(upper)) {
      throw new Error(`assertReadOnlySql: forbidden keyword "${word}" found`);
    }
  }
}

export interface SqlRunner {
  exec(sql: string): Promise<void>;
  close?: () => Promise<void>;
  query<T = Record<string, unknown>>(
    sql: string,
    params?: unknown[],
  ): Promise<{ rows: T[] }>;
}

export interface ExportRow {
  created_at: string;
  agent_name: string | null;
  token_name: string | null;
  operation: string;
  status: string;
}

export async function exportServeRows(
  runner: SqlRunner,
  window: { startMs: number; endMs: number },
): Promise<ExportRow[]> {
  assertReadOnlySql(SERVE_EXPORT_SQL);

  const startIso = new Date(window.startMs).toISOString();
  const endIso = new Date(window.endMs).toISOString();

  try {
    await runner.exec(BEGIN_READ_ONLY_SQL);

    const roResult = await runner.query<{ ro: string }>(
      "SELECT current_setting('transaction_read_only') AS ro",
    );
    const roValue = roResult.rows[0]?.ro;
    if (roValue !== 'on') {
      throw new Error(
        `Transaction is not read-only (transaction_read_only=${roValue})`,
      );
    }

    const result = await runner.query<Record<string, unknown>>(
      SERVE_EXPORT_SQL,
      [startIso, endIso],
    );

    return result.rows.map((row) => ({
      created_at:
        row.created_at instanceof Date
          ? row.created_at.toISOString()
          : String(row.created_at),
      agent_name:
        row.agent_name != null ? String(row.agent_name) : null,
      token_name:
        row.token_name != null ? String(row.token_name) : null,
      operation: String(row.operation),
      status: String(row.status),
    }));
  } finally {
    await runner.exec(END_READ_ONLY_SQL);
  }
}

export function toJsonLines(rows: ExportRow[]): string {
  return rows.map((row) => JSON.stringify(row)).join('\n') + '\n';
}
