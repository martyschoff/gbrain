/**
 * Serve JSONL parser for the readers weekly report.
 *
 * Parses newline-delimited JSON produced by an export of serve's
 * mcp_request_log. Only the fields declared in `ServeRow` are kept;
 * all other keys (params, error_message, token, …) are silently dropped.
 */

import type { ServeRow, ServeParseResult } from './types.ts';

/* ------------------------------------------------------------------ */
/*  Tool sets                                                            */
/* ------------------------------------------------------------------ */

/** Gate's known-write operations. */
export const WRITE_TOOLS: ReadonlySet<string> = new Set([
  'remember', 'put_page', 'delete_page', 'forget',
  'add_link', 'remove_link', 'capture', 'file_upload',
  'import_file', 'synthesize', 'update_page', 'restore_page',
  'append_page', 'edit_page', 'add_page',
]);

/** Gate's known-read operations. */
export const READ_TOOLS: ReadonlySet<string> = new Set([
  'recall', 'search', 'query', 'get_page', 'list_pages',
  'get_backlinks', 'get_timeline', 'entity', 'context_pack',
  'delta', 'find_pages', 'get_stats', 'whois', 'get_versions',
  'find_trajectory', 'resources/read',
]);

/** Returns true for status values that indicate success. */
export function isSuccessStatus(status: string): boolean {
  return status === 'success'
    || status === 'success_with_warnings'
    || status === 'accepted_pending';
}

/* ------------------------------------------------------------------ */
/*  Parser                                                               */
/* ------------------------------------------------------------------ */

/**
 * Parse a serve JSONL export.
 *
 * Each non-blank line must be valid JSON with:
 * - `created_at`: ISO string or epoch-ms number
 * - `agent_name`: string or null
 * - `token_name`: string or null (used only when agent_name is empty)
 * - `operation`: non-empty string
 * - `status`: string
 *
 * All other keys are ignored and never appear in the output.
 */
export function parseServeRows(text: string): ServeParseResult {
  const lines = text.split('\n');
  const rows: ServeRow[] = [];
  let ignoredLines = 0;

  for (const raw of lines) {
    const trimmed = raw.trim();
    if (trimmed === '') continue; // blank lines are not counted

    let obj: unknown;
    try {
      obj = JSON.parse(trimmed);
    } catch {
      ignoredLines++;
      continue;
    }

    if (obj === null || typeof obj !== 'object' || Array.isArray(obj)) {
      ignoredLines++;
      continue;
    }

    const record = obj as Record<string, unknown>;

    // --- created_at ---
    let tsMs: number | null = null;
    const ca = record['created_at'];
    if (typeof ca === 'number' && Number.isFinite(ca)) {
      tsMs = ca;
    } else if (typeof ca === 'string') {
      const parsed = Date.parse(ca);
      if (!Number.isNaN(parsed)) tsMs = parsed;
    }
    if (tsMs === null) {
      ignoredLines++;
      continue;
    }

    // --- operation ---
    const operation = record['operation'];
    if (typeof operation !== 'string' || operation === '') {
      ignoredLines++;
      continue;
    }

    // --- agent ---
    const agentName = record['agent_name'];
    const tokenName = record['token_name'];
    let agent = '';
    if (typeof agentName === 'string' && agentName !== '') {
      agent = agentName;
    } else if (typeof tokenName === 'string' && tokenName !== '') {
      agent = tokenName;
    } else {
      agent = 'unnamed';
    }

    // --- status ---
    const status = record['status'];
    const statusStr = typeof status === 'string' ? status : '';

    rows.push({ tsMs, agent, operation, status: statusStr });
  }

  return { rows, ignoredLines };
}
