/**
 * Gate log parser.
 *
 * Gate lines look like: `METHOD PATH client=NAME status=NNN` optionally
 * followed by space-separated `ts=<ISO UTC>`, `op=read|write`, `tool=<name>`,
 * `slug=<slug>`, `source=<a,b>`.
 *
 * Only parsed fields are ever kept or returned; no raw text is retained.
 * Parsing never throws.
 */

import type { GateEvent, GateParseResult, Op } from './types.ts';

/** Maximum accepted line length (chars). Longer lines are ignored. */
const MAX_LINE_CHARS = 4000;

/** Identifier shape for tool/slug. */
const IDENT_RE = /^[A-Za-z0-9][A-Za-z0-9._\/:-]{0,199}$/;

/** Identifier shape for each source name. */
const SOURCE_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;

/** Valid gate methods. */
const METHODS: ReadonlySet<string> = new Set(['GET', 'POST', 'PUT', 'DELETE', 'HEAD', 'OPTIONS']);

/** Valid operations. */
const OPS: ReadonlySet<string> = new Set(['read', 'write']);

/**
 * Parse one gate line.
 *
 * Returns:
 * - a `GateEvent` when the line is a valid prefix carrying `ts=`;
 * - `'undated'` when the line is a valid prefix but has no `ts=`;
 * - `null` when the line is not a valid prefix (startup line, garbage, etc.).
 */
export function parseGateLine(line: string): GateEvent | 'undated' | null {
  // Blank lines are not parsed at all.
  if (line.trim() === '') return null;

  // Oversized lines are ignored outright.
  if (line.length > MAX_LINE_CHARS) return null;

  // Strip CRLF / trailing whitespace.
  const cleaned = line.replace(/\r\n/g, '\n').trimEnd();
  if (cleaned === '') return null;

  // Split on whitespace (handles extra spaces).
  const tokens = cleaned.split(/\s+/).filter((t) => t !== '');
  if (tokens.length < 3) return null;

  const method = tokens[0];
  const path = tokens[1];
  if (!METHODS.has(method)) return null;
  if (!isValidPath(path)) return null;

  // Parse the key=value fields.
  let client: string | null = null;
  let status: number | null = null;
  let tsMs: number | null = null;
  let op: Op | undefined;
  let tool: string | undefined;
  let slug: string | undefined;
  const sources: string[] = [];

  for (let i = 2; i < tokens.length; i++) {
    const token = tokens[i];
    const eq = token.indexOf('=');
    if (eq === -1) continue; // unknown key: ignore
    const key = token.slice(0, eq);
    const value = token.slice(eq + 1);

    switch (key) {
      case 'client':
        client = value;
        break;
      case 'status':
        if (/^\d+$/.test(value)) status = Number(value);
        break;
      case 'ts':
        tsMs = parseIsoMs(value);
        break;
      case 'op':
        if (OPS.has(value)) op = value as Op;
        break;
      case 'tool':
        if (IDENT_RE.test(value)) tool = value;
        break;
      case 'slug':
        if (IDENT_RE.test(value)) slug = value;
        break;
      case 'source':
        for (const part of value.split(',')) {
          if (SOURCE_RE.test(part)) sources.push(part);
        }
        break;
      default:
        // unknown keys are ignored
        break;
    }
  }

  // A valid prefix must carry client= and status=.
  if (client === null || status === null) return null;
  if (tsMs === null) return 'undated';

  return {
    tsMs,
    method,
    path,
    client,
    status,
    op,
    tool,
    slug,
    sources,
  };
}

/** Path shape: starts with / followed by safe characters (no spaces). */
function isValidPath(path: string): boolean {
  return /^\/[A-Za-z0-9._~\/%:@!$&'()*+,;=-]*$/.test(path);
}

/** Parse an ISO timestamp into epoch ms; null when it is not an ISO date. */
function parseIsoMs(value: string): number | null {
  // Must look like an ISO date/time string.
  if (!/^\d{4}-\d{2}-\d{2}(T|\s)\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})?$/.test(value)) {
    return null;
  }
  const ms = Date.parse(value);
  if (Number.isNaN(ms)) return null;
  return ms;
}

/**
 * Parse a whole gate log file.
 *
 * Counts:
 * - `undatedLines`: valid-prefix lines with no `ts=` (never in events);
 * - `ignoredLines`: non-prefix lines (garbage, startup lines), excluding blanks.
 */
export function parseGateLog(text: string): GateParseResult {
  const lines = text.split(/\n/);
  let undatedLines = 0;
  let ignoredLines = 0;
  const events: GateEvent[] = [];

  for (const line of lines) {
    const result = parseGateLine(line);
    if (result === null) {
      // Blank lines are not counted; everything else that is not a valid
      // prefix is counted as ignored.
      if (line.trim() !== '') ignoredLines++;
      continue;
    }
    if (result === 'undated') {
      undatedLines++;
      continue;
    }
    events.push(result);
  }

  return { events, undatedLines, ignoredLines };
}

/**
 * Merge several rotated gate log files and sort the merged events by tsMs.
 */
export function parseGateFiles(texts: string[]): GateParseResult {
  let undatedLines = 0;
  let ignoredLines = 0;
  const events: GateEvent[] = [];

  for (const text of texts) {
    const parsed = parseGateLog(text);
    undatedLines += parsed.undatedLines;
    ignoredLines += parsed.ignoredLines;
    for (const event of parsed.events) events.push(event);
  }

  events.sort((a, b) => a.tsMs - b.tsMs);
  return { events, undatedLines, ignoredLines };
}
