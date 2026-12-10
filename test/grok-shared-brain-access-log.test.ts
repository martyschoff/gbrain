import { describe, it, expect } from 'bun:test';
import { safeSlug, safeSources, knownSourcesOf, describeMcpAccess, formatAccessLine } from '../scripts/grok-shared-brain/access-log.ts';
import type { FunnelConfig } from '../scripts/grok-shared-brain/tokens.ts';

describe('safeSlug', () => {
  it('returns undefined for non-string input', () => {
    expect(safeSlug(42)).toBeUndefined();
    expect(safeSlug(null)).toBeUndefined();
    expect(safeSlug(undefined)).toBeUndefined();
    expect(safeSlug([])).toBeUndefined();
  });

  it('returns undefined for empty or whitespace-only strings', () => {
    expect(safeSlug('')).toBeUndefined();
    expect(safeSlug('   ')).toBeUndefined();
  });

  it('accepts a valid slug', () => {
    expect(safeSlug('people/jane-doe')).toBe('people/jane-doe');
    expect(safeSlug('projects/example-project')).toBe('projects/example-project');
  });

  it('trims whitespace', () => {
    expect(safeSlug('  people/jane-doe  ')).toBe('people/jane-doe');
  });

  it('strips #anchor suffix', () => {
    expect(safeSlug('people/jane-doe#L12')).toBe('people/jane-doe');
    expect(safeSlug('people/jane-doe#')).toBe('people/jane-doe');
  });

  it('returns undefined when slug contains spaces', () => {
    expect(safeSlug('tell me a secret')).toBeUndefined();
  });

  it('returns undefined when slug contains newlines', () => {
    expect(safeSlug('people/jane\ndoe')).toBeUndefined();
  });

  it('returns undefined when slug exceeds 200 characters', () => {
    const long = 'a'.repeat(201);
    expect(safeSlug(long)).toBeUndefined();
  });

  it('accepts a slug of exactly 200 characters', () => {
    const exact = 'a'.repeat(200);
    expect(safeSlug(exact)).toBe(exact);
  });

  it('returns undefined when only anchor remains after stripping', () => {
    expect(safeSlug('#L12')).toBeUndefined();
  });
});

describe('safeSources', () => {
  const known = new Set(['personal', 'business', 'shared']);

  it('returns empty array for non-object input', () => {
    expect(safeSources(null, known)).toEqual([]);
    expect(safeSources('string', known)).toEqual([]);
    expect(safeSources([], known)).toEqual([]);
  });

  it('extracts a known source from source key', () => {
    expect(safeSources({ source: 'personal' }, known)).toEqual(['personal']);
  });

  it('extracts a known source from source_id key', () => {
    expect(safeSources({ source_id: 'business' }, known)).toEqual(['business']);
  });

  it('extracts a known source from sourceId key', () => {
    expect(safeSources({ sourceId: 'shared' }, known)).toEqual(['shared']);
  });

  it('omits unknown source names', () => {
    expect(safeSources({ source: 'unknown-source' }, known)).toEqual([]);
  });

  it('deduplicates sources', () => {
    expect(safeSources({ source: 'personal', source_id: 'personal' }, known)).toEqual(['personal']);
  });

  it('handles array values for source keys', () => {
    expect(safeSources({ source: ['personal', 'business'] }, known)).toEqual(['personal', 'business']);
  });

  it('handles sources array key', () => {
    expect(safeSources({ sources: ['personal', 'shared'] }, known)).toEqual(['personal', 'shared']);
  });

  it('ignores nested source keys', () => {
    expect(safeSources({ nested: { source: 'personal' } }, known)).toEqual([]);
  });
});

describe('knownSourcesOf', () => {
  it('returns empty set for null/undefined config', () => {
    expect(knownSourcesOf(null as any)).toEqual(new Set());
    expect(knownSourcesOf(undefined as any)).toEqual(new Set());
  });

  it('returns empty set when clients is missing', () => {
    expect(knownSourcesOf({} as any)).toEqual(new Set());
  });

  it('unions read and write scopes across all clients', () => {
    const config = {
      clients: {
        personal: { read: ['personal', 'shared'], write: ['personal'] },
        business: { read: ['business', 'shared'], write: ['business'] },
      },
    } as any;
    const result = knownSourcesOf(config);
    expect(result.has('personal')).toBe(true);
    expect(result.has('business')).toBe(true);
    expect(result.has('shared')).toBe(true);
  });
});

describe('describeMcpAccess', () => {
  const known = new Set(['personal', 'business', 'shared']);

  it('returns empty array for invalid JSON', () => {
    expect(describeMcpAccess('not json', known)).toEqual([]);
  });

  it('returns empty array for non-object bodies', () => {
    expect(describeMcpAccess('"string"', known)).toEqual([]);
    expect(describeMcpAccess('42', known)).toEqual([]);
    expect(describeMcpAccess('null', known)).toEqual([]);
  });

  it('never throws on odd input', () => {
    expect(() => describeMcpAccess('', known)).not.toThrow();
    expect(() => describeMcpAccess('{}', known)).not.toThrow();
  });

  it('describes a tools/call with get_page', () => {
    const body = JSON.stringify({
      jsonrpc: '2.0',
      id: 1,
      method: 'tools/call',
      params: { name: 'get_page', arguments: { slug: 'people/jane-doe', source_id: 'personal' } },
    });
    const result = describeMcpAccess(body, known);
    expect(result).toHaveLength(1);
    expect(result[0].op).toBe('read');
    expect(result[0].tool).toBe('get_page');
    expect(result[0].slug).toBe('people/jane-doe');
    expect(result[0].sources).toEqual(['personal']);
  });

  it('describes a tools/call with put_page as write', () => {
    const body = JSON.stringify({
      jsonrpc: '2.0',
      id: 1,
      method: 'tools/call',
      params: { name: 'put_page', arguments: { slug: 'projects/example', source_id: 'personal' } },
    });
    const result = describeMcpAccess(body, known);
    expect(result).toHaveLength(1);
    expect(result[0].op).toBe('write');
    expect(result[0].tool).toBe('put_page');
  });

  it('handles batch arrays', () => {
    const body = JSON.stringify([
      { jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name: 'get_page', arguments: { slug: 'a/b' } } },
      { jsonrpc: '2.0', id: 2, method: 'tools/call', params: { name: 'put_page', arguments: { slug: 'c/d' } } },
    ]);
    const result = describeMcpAccess(body, known);
    expect(result).toHaveLength(2);
  });
});

describe('formatAccessLine', () => {
  const FIXED_MS = 1700000000000;
  const ISO = new Date(FIXED_MS).toISOString();

  it('formats a line without entry as prefix + ts', () => {
    const line = formatAccessLine('GET /mcp client=personal status=200', FIXED_MS);
    expect(line).toBe(`GET /mcp client=personal status=200 ts=${ISO}`);
  });

  it('formats a line with entry including op, tool, slug, source', () => {
    const entry = { op: 'read' as const, tool: 'get_page', slug: 'people/jane-doe', sources: ['personal'] };
    const line = formatAccessLine('POST /mcp client=personal status=200', FIXED_MS, entry);
    expect(line).toBe(`POST /mcp client=personal status=200 ts=${ISO} op=read tool=get_page slug=people/jane-doe source=personal`);
  });

  it('omits slug when not present', () => {
    const entry = { op: 'write' as const, tool: 'put_page', sources: [] };
    const line = formatAccessLine('POST /mcp client=personal status=200', FIXED_MS, entry);
    expect(line).toBe(`POST /mcp client=personal status=200 ts=${ISO} op=write tool=put_page`);
  });

  it('joins multiple sources with comma', () => {
    const entry = { op: 'read' as const, tool: 'get_page', sources: ['personal', 'shared'] };
    const line = formatAccessLine('POST /mcp client=personal status=200', FIXED_MS, entry);
    expect(line).toContain('source=personal,shared');
  });
});
