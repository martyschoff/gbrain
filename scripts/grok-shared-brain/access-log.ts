/**
 * Per-request access fields appended to the Funnel gate log line.
 *
 * Privacy is the whole point of this file. Only three things are ever taken
 * from a request body:
 *   - the tool name, and only when it is a known read tool or a known write
 *     tool (so the value is always one of a fixed, safe set),
 *   - a page slug, trimmed, with any `#anchor` suffix cut, and only when the
 *     remainder matches a strict path-ish pattern,
 *   - source names, and only when the gate config already grants them.
 *
 * Query text, page content, titles, headers, and every other argument are never
 * read here. `redactSecrets` still wraps the finished line in the gate, so a
 * slug that happens to contain a bearer or a `gbft_` token is redacted as
 * before.
 */
import { isKnownWrite, READ_TOOLS } from './mcp-policy.ts';
import type { FunnelConfig } from './tokens.ts';

export type AccessOp = 'read' | 'write';

export interface AccessEntry {
  op: AccessOp;
  tool: string;
  slug?: string;
  sources: string[];
}

/** Top-level argument keys that may carry a single source name. */
const SOURCE_KEYS = ['source', 'source_id', 'sourceId'] as const;

/** A slug is a short path-ish token: no spaces, no newlines, no punctuation. */
const SLUG_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._\/-]{0,199}$/;

const EPOCH_STAMP = '1970-01-01T00:00:00.000Z';

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/**
 * Accept a slug only when it is a string that still looks like a page slug after
 * trimming and after cutting everything from the first `#`. Anything else is
 * dropped; there is no placeholder, the field is simply omitted.
 */
export function safeSlug(raw: unknown): string | undefined {
  if (typeof raw !== 'string') return undefined;
  const trimmed = raw.trim();
  if (trimmed.length === 0) return undefined;
  const hash = trimmed.indexOf('#');
  const cut = (hash === -1 ? trimmed : trimmed.slice(0, hash)).trim();
  if (cut.length === 0) return undefined;
  if (!SLUG_PATTERN.test(cut)) return undefined;
  return cut;
}

/**
 * Read only the top-level keys of the arguments (or params) object. A value is
 * kept only when the gate config grants it, so an unknown or nested source name
 * never reaches the log. Duplicates collapse, first-seen order is kept.
 */
export function safeSources(raw: unknown, knownSources: ReadonlySet<string>): string[] {
  const found: string[] = [];
  if (!isPlainObject(raw)) return found;
  const keep = (value: unknown) => {
    if (typeof value !== 'string') return;
    if (!knownSources.has(value)) return;
    if (found.includes(value)) return;
    found.push(value);
  };
  for (const key of SOURCE_KEYS) {
    const value = raw[key];
    if (typeof value === 'string') {
      keep(value);
      continue;
    }
    if (Array.isArray(value)) {
      for (const item of value) keep(item);
    }
  }
  const sources = raw['sources'];
  if (Array.isArray(sources)) {
    for (const item of sources) keep(item);
  }
  return found;
}

/** Union of every client's read and write scopes. This is the only allow list. */
export function knownSourcesOf(config: FunnelConfig): Set<string> {
  const known = new Set<string>();
  const clients = config?.clients;
  if (!clients || typeof clients !== 'object') return known;
  for (const record of Object.values(clients)) {
    if (!record) continue;
    for (const source of record.read ?? []) known.add(source);
    for (const source of record.write ?? []) known.add(source);
  }
  return known;
}

function isoStamp(nowMs: number): string {
  const value = typeof nowMs === 'number' && Number.isFinite(nowMs) ? nowMs : 0;
  try {
    return new Date(value).toISOString();
  } catch {
    return EPOCH_STAMP;
  }
}

/**
 * Describe the calls in an MCP body that already passed policy. Never throws:
 * invalid JSON, a non-object body, or an odd shape yields an empty list.
 */
export function describeMcpAccess(body: string, knownSources: ReadonlySet<string>): AccessEntry[] {
  let parsed: unknown;
  try {
    parsed = JSON.parse(typeof body === 'string' ? body : '');
  } catch {
    return [];
  }
  const messages = Array.isArray(parsed) ? parsed : [parsed];
  const entries: AccessEntry[] = [];
  for (const message of messages) {
    if (!isPlainObject(message)) continue;
    const method = message['method'];
    if (typeof method !== 'string') continue;
    const params = message['params'];
    if (method === 'resources/read') {
      // No slug is derived for a resource read: the URI is not a page slug.
      entries.push({ op: 'read', tool: 'resources/read', sources: safeSources(params, knownSources) });
      continue;
    }
    if (method !== 'tools/call') continue;
    if (!isPlainObject(params)) continue;
    const name = params['name'];
    if (typeof name !== 'string' || name.length === 0) continue;
    const op: AccessOp | undefined = READ_TOOLS.has(name) ? 'read' : isKnownWrite(name) ? 'write' : undefined;
    if (op === undefined) continue;
    const args = params['arguments'];
    const argumentsObject = isPlainObject(args) ? args : undefined;
    const entry: AccessEntry = { op, tool: name, sources: safeSources(argumentsObject, knownSources) };
    const slug = safeSlug(argumentsObject ? argumentsObject['slug'] : undefined);
    if (slug !== undefined) entry.slug = slug;
    entries.push(entry);
  }
  return entries;
}

/** `prefix ts=...` plus, for one call, ` op=.. tool=.. [slug=..] [source=..]`. */
export function formatAccessLine(prefix: string, nowMs: number, entry?: AccessEntry): string {
  let line = `${prefix} ts=${isoStamp(nowMs)}`;
  if (!entry) return line;
  line += ` op=${entry.op} tool=${entry.tool}`;
  if (typeof entry.slug === 'string' && entry.slug.length > 0) line += ` slug=${entry.slug}`;
  if (entry.sources.length > 0) line += ` source=${entry.sources.join(',')}`;
  return line;
}
