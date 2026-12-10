import { describe, it, expect, beforeAll, afterAll } from 'bun:test';
import { createServer, type Server } from 'node:http';
import { generateTokens } from '../scripts/grok-shared-brain/tokens.ts';
import { createFunnelGate, listenGate } from '../scripts/grok-shared-brain/gate.ts';

const FIXED_MS = 1700000000000;
const FIXED_ISO = new Date(FIXED_MS).toISOString();

let upstream: Server;
let upstreamPort: number;
let gate: ReturnType<typeof createFunnelGate>;
let gatePort: number;
let logs: string[];
let tokens: ReturnType<typeof generateTokens>;

function startUpstream(): Promise<number> {
  return new Promise(resolve => {
    upstream = createServer((req, res) => {
      req.resume();
      res.writeHead(200, { 'content-type': 'application/json' });
      res.end('{"ok":true}');
    });
    upstream.listen(0, '127.0.0.1', () => {
      const addr = upstream!.address() as any;
      resolve(addr.port);
    });
  });
}

function mcpBody(name: string, args: Record<string, unknown> = {}): string {
  return JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name, arguments: args } });
}

function rpcBody(method: string, params?: Record<string, unknown>): string {
  return JSON.stringify({ jsonrpc: '2.0', id: 1, method, params });
}

async function post(body: string, token?: string): Promise<Response> {
  const headers: Record<string, string> = { 'content-type': 'application/json' };
  if (token) headers['authorization'] = `Bearer ${token}`;
  return fetch(`http://127.0.0.1:${gatePort}/mcp`, { method: 'POST', headers, body });
}

beforeAll(async () => {
  tokens = generateTokens();
  logs = [];
  upstreamPort = await startUpstream();
  gate = createFunnelGate({
    config: tokens.config,
    upstreamBaseUrl: `http://127.0.0.1:${upstreamPort}`,
    now: () => FIXED_MS,
    log: line => logs.push(line),
  });
  gatePort = await listenGate(gate);
});

afterAll(async () => {
  await new Promise<void>(resolve => gate.close(() => resolve()));
  await new Promise<void>(resolve => upstream.close(() => resolve()));
});

describe('gate access log e2e', () => {
  it('every line has prefix and ts= equal to injected clock ISO', async () => {
    logs = [];
    const res = await post(mcpBody('get_page', { slug: 'people/jane-doe', source_id: 'personal' }), tokens.plaintext.personal);
    await res.text();
    expect(logs.length).toBeGreaterThanOrEqual(1);
    for (const line of logs) {
      expect(line).toContain(`ts=${FIXED_ISO}`);
      expect(line).toMatch(/^(GET|POST) \/mcp client=\S+ status=\d+/);
    }
  });

  it('get_page with slug and source gives one line with op=read tool=get_page slug=... source=...', async () => {
    logs = [];
    const res = await post(mcpBody('get_page', { slug: 'people/jane-doe', source_id: 'personal' }), tokens.plaintext.personal);
    await res.text();
    expect(logs).toHaveLength(1);
    expect(logs[0]).toContain('op=read');
    expect(logs[0]).toContain('tool=get_page');
    expect(logs[0]).toContain('slug=people/jane-doe');
    expect(logs[0]).toContain('source=personal');
  });

  it('put_page gives op=write', async () => {
    logs = [];
    const res = await post(mcpBody('put_page', { slug: 'projects/example-project', source_id: 'personal' }), tokens.plaintext.personal);
    await res.text();
    expect(logs).toHaveLength(1);
    expect(logs[0]).toContain('op=write');
    expect(logs[0]).toContain('tool=put_page');
  });

  it('batch of 3 calls gives 3 lines', async () => {
    logs = [];
    const batch = JSON.stringify([
      { jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name: 'get_page', arguments: { slug: 'a/b' } } },
      { jsonrpc: '2.0', id: 2, method: 'tools/call', params: { name: 'get_page', arguments: { slug: 'c/d' } } },
      { jsonrpc: '2.0', id: 3, method: 'tools/call', params: { name: 'put_page', arguments: { slug: 'e/f', source_id: 'personal' } } },
    ]);
    const res = await post(batch, tokens.plaintext.personal);
    await res.text();
    expect(logs).toHaveLength(3);
    expect(logs.map(l => /slug=(\S+)/.exec(l)?.[1])).toEqual(['a/b', 'c/d', 'e/f']);
    expect(logs.map(l => /op=(\S+)/.exec(l)?.[1])).toEqual(['read', 'read', 'write']);
  });

  it('initialize gives prefix + ts only (no op=)', async () => {
    logs = [];
    const res = await post(rpcBody('initialize', { protocolVersion: '2024-11-05' }), tokens.plaintext.personal);
    await res.text();
    expect(logs).toHaveLength(1);
    expect(logs[0]).toContain(`ts=${FIXED_ISO}`);
    expect(logs[0]).not.toContain('op=');
  });

  it('tools/list gives prefix + ts only', async () => {
    logs = [];
    const res = await post(rpcBody('tools/list'), tokens.plaintext.personal);
    await res.text();
    expect(logs).toHaveLength(1);
    expect(logs[0]).toContain(`ts=${FIXED_ISO}`);
    expect(logs[0]).not.toContain('op=');
  });

  it('401 (no bearer) gives prefix + ts only', async () => {
    logs = [];
    const res = await post(mcpBody('get_page', { slug: 'people/jane-doe' }));
    await res.text();
    expect(logs).toHaveLength(1);
    expect(logs[0]).toContain('status=401');
    expect(logs[0]).toContain(`ts=${FIXED_ISO}`);
    expect(logs[0]).not.toContain('op=');
  });

  it('403 (wrong scope) gives prefix + ts only', async () => {
    logs = [];
    // personal client cannot read business source
    const res = await post(mcpBody('get_page', { slug: 'people/jane-doe', source_id: 'business' }), tokens.plaintext.personal);
    await res.text();
    expect(logs).toHaveLength(1);
    expect(logs[0]).toContain('status=403');
    expect(logs[0]).toContain(`ts=${FIXED_ISO}`);
    expect(logs[0]).not.toContain('op=');
  });

  it('429 rate limit gives prefix + ts only', async () => {
    logs = [];
    // Exhaust rate limit by sending many requests quickly
    const rateLimitGate = createFunnelGate({
      config: tokens.config,
      upstreamBaseUrl: `http://127.0.0.1:${upstreamPort}`,
      now: () => FIXED_MS,
      log: line => logs.push(line),
      rateLimit: { windowMs: 60000, max: 1 },
    });
    const rateLimitPort = await listenGate(rateLimitGate);
    try {
      // First request succeeds
      const res1 = await fetch(`http://127.0.0.1:${rateLimitPort}/mcp`, {
        method: 'POST',
        headers: { 'content-type': 'application/json', 'authorization': `Bearer ${tokens.plaintext.personal}` },
        body: mcpBody('get_page', { slug: 'people/jane-doe' }),
      });
      await res1.text();
      logs = [];
      // Second request is rate limited
      const res2 = await fetch(`http://127.0.0.1:${rateLimitPort}/mcp`, {
        method: 'POST',
        headers: { 'content-type': 'application/json', 'authorization': `Bearer ${tokens.plaintext.personal}` },
        body: mcpBody('get_page', { slug: 'people/jane-doe' }),
      });
      await res2.text();
      expect(logs).toHaveLength(1);
      expect(logs[0]).toContain('status=429');
      expect(logs[0]).toContain(`ts=${FIXED_ISO}`);
      expect(logs[0]).not.toContain('op=');
    } finally {
      await new Promise<void>(resolve => rateLimitGate.close(() => resolve()));
    }
  });

  it('PRIVACY: log never contains secret query text, content, title, extra args, bearer, or authorization', async () => {
    logs = [];
    // Search call with secret query
    const searchBody = mcpBody('search', { query: 'ZZ-SECRET-QUERY-TEXT purple elephant', source_id: 'personal' });
    const res1 = await post(searchBody, tokens.plaintext.personal);
    await res1.text();
    // put_page with secret content
    const putBody = mcpBody('put_page', { slug: 'projects/example', content: 'ZZ-FACT-BODY-TEXT some data', title: 'ZZ-TITLE', note: 'ZZ-EXTRA', source_id: 'personal' });
    const res2 = await post(putBody, tokens.plaintext.personal);
    await res2.text();

    const joined = logs.join('\n');
    expect(joined).not.toContain('ZZ-SECRET-QUERY-TEXT');
    expect(joined).not.toContain('ZZ-FACT-BODY-TEXT');
    expect(joined).not.toContain('ZZ-TITLE');
    expect(joined).not.toContain('ZZ-EXTRA');
    expect(joined).not.toContain(tokens.plaintext.personal);
    expect(joined.toLowerCase()).not.toContain('authorization');
  });

  it('slug sanitisation: spaces produce no slug field', async () => {
    logs = [];
    const res = await post(mcpBody('get_page', { slug: 'tell me a secret', source_id: 'personal' }), tokens.plaintext.personal);
    await res.text();
    expect(logs).toHaveLength(1);
    expect(logs[0]).not.toContain('slug=');
  });

  it('slug sanitisation: newline in slug produces no slug field', async () => {
    logs = [];
    const res = await post(mcpBody('get_page', { slug: 'people/jane\ndoe', source_id: 'personal' }), tokens.plaintext.personal);
    await res.text();
    expect(logs).toHaveLength(1);
    expect(logs[0]).not.toContain('slug=');
    // No log line may contain a newline inside a line
    for (const line of logs) {
      expect(line).not.toMatch(/\n/);
    }
  });

  it('slug sanitisation: 300 chars exceeds pattern, no slug field', async () => {
    logs = [];
    const longSlug = 'a'.repeat(300);
    const res = await post(mcpBody('get_page', { slug: longSlug, source_id: 'personal' }), tokens.plaintext.personal);
    await res.text();
    expect(logs).toHaveLength(1);
    expect(logs[0]).not.toContain('slug=');
  });

  it('slug sanitisation: gbft_ token inside slug is redacted', async () => {
    logs = [];
    const slugWithToken = `people/gbft_${tokens.plaintext.personal.slice(0, 10)}`;
    const res = await post(mcpBody('get_page', { slug: slugWithToken, source_id: 'personal' }), tokens.plaintext.personal);
    await res.text();
    expect(logs).toHaveLength(1);
    // The redactSecrets should have removed the token
    expect(logs[0]).not.toContain(tokens.plaintext.personal);
  });

  it('slug sanitisation: #L12 suffix is stripped', async () => {
    logs = [];
    const res = await post(mcpBody('get_page', { slug: 'people/jane-doe#L12', source_id: 'personal' }), tokens.plaintext.personal);
    await res.text();
    expect(logs).toHaveLength(1);
    expect(logs[0]).toContain('slug=people/jane-doe');
    expect(logs[0]).not.toContain('#L12');
  });

  it('slug sanitisation: nested arguments.options.slug is ignored', async () => {
    logs = [];
    const body = JSON.stringify({
      jsonrpc: '2.0', id: 1, method: 'tools/call',
      params: { name: 'get_page', arguments: { slug: 'people/jane-doe', options: { slug: 'nested/secret' }, source_id: 'personal' } },
    });
    const res = await post(body, tokens.plaintext.personal);
    await res.text();
    expect(logs).toHaveLength(1);
    expect(logs[0]).toContain('slug=people/jane-doe');
    expect(logs[0]).not.toContain('nested/secret');
  });

  it('slug sanitisation: non-string slug => slug field omitted', async () => {
    logs = [];
    const body = JSON.stringify({
      jsonrpc: '2.0', id: 1, method: 'tools/call',
      params: { name: 'get_page', arguments: { slug: 12345, source_id: 'personal' } },
    });
    const res = await post(body, tokens.plaintext.personal);
    await res.text();
    expect(logs).toHaveLength(1);
    expect(logs[0]).not.toContain('slug=');
  });

  it('source sanitisation: unknown source name omitted', async () => {
    logs = [];
    const res = await post(mcpBody('get_page', { slug: 'people/jane-doe', source_id: 'unknown-source' }), tokens.plaintext.personal);
    await res.text();
    expect(logs).toHaveLength(1);
    expect(logs[0]).not.toContain('source=unknown-source');
  });

  it('source sanitisation: two known sources comma-joined', async () => {
    logs = [];
    const body = JSON.stringify({
      jsonrpc: '2.0', id: 1, method: 'tools/call',
      params: { name: 'get_page', arguments: { slug: 'people/jane-doe', source: ['personal', 'shared'] } },
    });
    const res = await post(body, tokens.plaintext.personal);
    await res.text();
    expect(logs).toHaveLength(1);
    expect(logs[0]).toContain('source=personal,shared');
  });

  it('source sanitisation: nested source key ignored', async () => {
    logs = [];
    const body = JSON.stringify({
      jsonrpc: '2.0', id: 1, method: 'tools/call',
      params: { name: 'get_page', arguments: { slug: 'people/jane-doe', nested: { source: 'personal' } } },
    });
    const res = await post(body, tokens.plaintext.personal);
    await res.text();
    expect(logs).toHaveLength(1);
    // No source field since nested.source is not a top-level key
    expect(logs[0]).not.toContain('source=');
  });
});
