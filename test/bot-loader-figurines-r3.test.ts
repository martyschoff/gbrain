import {
  mkdirSync,
  mkdtempSync,
  readFileSync,
  writeFileSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { expect, test } from 'bun:test';
import { loadConfig } from '../scripts/bot-loader/config.ts';
import type { BrainClient } from '../scripts/bot-loader/gbrain-client.ts';
import {
  FIGURINES_DIR,
  classifyFigurinesRel,
  parseFigurinesManifest,
  planExportRoots,
} from '../scripts/bot-loader/multi-account.ts';
import { sha256 } from '../scripts/bot-loader/render.ts';
import { runLoader } from '../scripts/bot-loader/run.ts';
import type { LoaderConfig } from '../scripts/bot-loader/config.ts';

const STAMP = '2026-11-12T02:00:00-05:00';

function temp(prefix: string): string {
  return mkdtempSync(join(tmpdir(), prefix));
}

function write(path: string, text: string | Buffer): void {
  mkdirSync(join(path, '..'), { recursive: true });
  writeFileSync(path, text);
}

function fakeBrain(): { brain: BrainClient; puts: { source: string; slug: string; file: string; text: string }[] } {
  const puts: { source: string; slug: string; file: string; text: string }[] = [];
  const brain: BrainClient = {
    async ensureSource() { return { ok: true }; },
    async putPage(source, slug, file) {
      puts.push({ source, slug, file, text: readFileSync(file, 'utf8') });
      return { ok: true, pending: false };
    },
    async counts() { return { sources: {}, bots: {}, via: 'pages written by the loader (manifest)' }; },
  };
  return { brain, puts };
}

function writeBot(dir: string, account: string, bot: string, files: Record<string, string>): void {
  const listed: Record<string, { size: number; sha256: string }> = {};
  for (const [rel, text] of Object.entries(files)) {
    write(join(dir, rel), text);
    const buf = Buffer.from(text);
    listed[rel] = { size: buf.length, sha256: sha256(buf) };
  }
  write(join(dir, 'manifest.json'), JSON.stringify({
    version: 1, bot_name: 'Bot A', bot_id: bot, account, exported_at: STAMP, files: listed,
  }) + '\n');
}

function configFor(home: string, share: string, roots: Record<string, unknown>[]): LoaderConfig {
  mkdirSync(join(share, 'empty-alpha'), { recursive: true });
  const path = join(home, 'config.json');
  writeFileSync(path, JSON.stringify({
    share_root: share,
    state_path: join(home, 'state.json'),
    summary_path: join(home, 'summary.txt'),
    lock_path: join(home, 'run.lock'),
    host_env: join(home, 'host.env'),
    gbrain_bin: '/usr/bin/gbrain',
    max_bytes: 100000,
    box_export_dir: join(share, 'unused-box'),
    groups: [{
      id: 'personal',
      source: 'personal',
      target_root: join(share, 'personal-pages'),
      ensure_source: false,
      forbid_git: false,
      bots: [{ id: 'alpha', inputs: [{ path: join(share, 'empty-alpha'), required: false }] }],
    }],
    export_roots: roots,
  }));
  writeFileSync(join(home, 'host.env'), 'GBRAIN_EXPECTED_HOST=test-host\n');
  return loadConfig(path, home);
}

function roots(share: string): Record<string, unknown>[] {
  return [
    { account: 'account-a', path: join(share, 'drops', '_box-export'), source: 'account-a', target_root: join(share, 'pages-a') },
  ];
}

function buildFigurinesManifest(
  designs: Record<string, Record<string, { size: number; sha256: string }>>,
  overrides?: Record<string, unknown>,
): Record<string, unknown> {
  let fileCount = 0;
  let byteCount = 0;
  for (const d of Object.values(designs)) {
    for (const f of Object.values(d)) {
      fileCount++;
      byteCount += f.size;
    }
  }
  const wrapped = Object.fromEntries(Object.entries(designs).map(([name, files]) => [name, { files }]));
  const base: Record<string, unknown> = { version: 1, designs: wrapped, file_count: fileCount, byte_count: byteCount };
  return { ...base, ...overrides };
}

function writeFigurines(
  figDir: string,
  files: Record<string, string>,
  manifestOverride?: Record<string, unknown>,
): void {
  const designs: Record<string, Record<string, { size: number; sha256: string }>> = {};
  for (const [key, text] of Object.entries(files)) {
    const slash = key.indexOf('/');
    const design = key.slice(0, slash);
    const rel = key.slice(slash + 1);
    write(join(figDir, design, rel), text);
    const buf = Buffer.from(text);
    if (!designs[design]) designs[design] = {};
    designs[design]![rel] = { size: buf.length, sha256: sha256(buf) };
  }
  const manifest = buildFigurinesManifest(designs, manifestOverride);
  write(join(figDir, 'manifest.json'), JSON.stringify(manifest) + '\n');
}

function planFigurines(share: string, opts?: { maxBytes?: number; recheck?: (dir: string) => void }) {
  const rootPath = join(share, 'drops', '_box-export');
  const exportRoots = [{
    account: 'account-a',
    path: rootPath,
    source: 'account-a',
    targetRoot: join(share, 'pages-a'),
    ensureSource: false,
  }];
  const planOpts = {
    maxBytes: opts?.maxBytes ?? 100000,
    now: new Date('2026-11-12T12:00:00Z'),
    maxAgeHours: 48,
    ...(opts?.recheck ? { recheck: opts.recheck } : {}),
  };
  return planExportRoots(exportRoots as any, planOpts as any)[0]!;
}

function figBot(result: ReturnType<typeof planFigurines>) {
  return result.bots.find((b: any) => b.summary.id === 'account-a/figurines');
}

function allWarnings(result: ReturnType<typeof planFigurines>): string[] {
  return [...result.warnings];
}

// ---- Test (a): Depth boundary, both code paths ----

test('depth boundary: 5 dirs ok, 6 dirs bad via planExportRoots', () => {
  // 5 directories under design -> 1 page
  {
    const home = temp('gbrain-r3-depth5-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { 'alpha-lamp/1/2/3/4/5/a.md': '# Deep\n' });
    const result = planFigurines(share);
    const bot = figBot(result);
    expect(bot).toBeDefined();
    expect(bot!.pages).toHaveLength(1);
  }
  // 6 directories under design -> bad manifest, 0 pages
  {
    const home = temp('gbrain-r3-depth6-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { 'alpha-lamp/1/2/3/4/5/6/a.md': '# Deep\n' });
    const result = planFigurines(share);
    const w = allWarnings(result);
    expect(w.some((s) => s.includes('bad manifest'))).toBe(true);
    const bot = figBot(result);
    expect(bot?.pages ?? []).toHaveLength(0);
  }
});

test('depth boundary: classifyFigurinesRel returns ok/bad', () => {
  expect(classifyFigurinesRel('alpha-lamp/1/2/3/4/5/a.md')).toBe('ok');
  expect(classifyFigurinesRel('alpha-lamp/1/2/3/4/5/6/a.md')).toBe('bad');
  expect(classifyFigurinesRel('alpha-lamp/1/2/3/4/a.md')).toBe('ok');
  expect(classifyFigurinesRel('alpha-lamp/1/2/3/4/5/6/7/a.md')).toBe('bad');
});

test('depth boundary: parseFigurinesManifest ok/bad for 5 and 6 dirs', () => {
  const r5 = parseFigurinesManifest(Buffer.from(JSON.stringify({
    version: 1,
    designs: { 'alpha-lamp': { files: { '1/2/3/4/5/a.md': { size: 1, sha256: 'a'.repeat(64) } } } },
    file_count: 1,
    byte_count: 1,
  })));
  expect(r5.ok).toBe(true);

  const r6 = parseFigurinesManifest(Buffer.from(JSON.stringify({
    version: 1,
    designs: { 'alpha-lamp': { files: { '1/2/3/4/5/6/a.md': { size: 1, sha256: 'a'.repeat(64) } } } },
    file_count: 1,
    byte_count: 1,
  })));
  expect(r6.ok).toBe(false);
  if (!r6.ok) expect(r6.reason).toBe('bad manifest');
});

// ---- Test (b): File-slug check ----

test('file-slug: invalid names _.md, -.md, " .md", ".. .md", _.txt, -.json give bad manifest', () => {
  const badNames = ['_.md', '-.md', ' .md', '.. .md', '_.txt', '-.json'];
  for (const name of badNames) {
    const home = temp('gbrain-r3-slug-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { [`alpha-lamp/${name}`]: 'content\n' });
    const result = planFigurines(share);
    const w = allWarnings(result);
    expect(w.some((s) => s.includes('export account-a/figurines: bad manifest'))).toBe(true);
    const bot = figBot(result);
    expect(bot?.pages ?? []).toHaveLength(0);

    // Also via parseFigurinesManifest directly
    const r = parseFigurinesManifest(Buffer.from(JSON.stringify({
      version: 1,
      designs: { 'alpha-lamp': { files: { [name]: { size: 1, sha256: 'a'.repeat(64) } } } },
      file_count: 1,
      byte_count: 1,
    })));
    expect(r.ok).toBe(false);
    if (!r.ok) expect(r.reason).toBe('bad manifest');
  }
});

test('file-slug: valid names ..a.md, .a.md, a..md load 1 page each', () => {
  const validNames = ['..a.md', '.a.md', 'a..md'];
  for (const name of validNames) {
    const home = temp('gbrain-r3-slug-ok-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { [`alpha-lamp/${name}`]: '# Content\n' });
    const result = planFigurines(share);
    const bot = figBot(result);
    expect(bot).toBeDefined();
    expect(bot!.pages).toHaveLength(1);
  }
});

// ---- Test (c): Collision sort order ----

test('collision sort: B.md and b.txt — B.md wins (ASCII sort)', () => {
  const home = temp('gbrain-r3-collide1-');
  const share = join(home, 'share');
  const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
  writeFigurines(figDir, {
    'alpha-lamp/B.md': '# B uppercase\n',
    'alpha-lamp/b.txt': 'b lowercase\n',
  });
  const result = planFigurines(share);
  const bot = figBot(result);
  expect(bot).toBeDefined();
  expect(bot!.pages).toHaveLength(1);
  expect(bot!.pages[0]!.relativePosix).toBe('alpha-lamp/B.md');
  const w = allWarnings(result);
  expect(w.some((s) => s.includes('slug collision alpha-lamp/b.txt'))).toBe(true);
});

test('collision sort: a.md, a.txt, a.json — a.json wins, two collision warnings', () => {
  const home = temp('gbrain-r3-collide2-');
  const share = join(home, 'share');
  const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
  writeFigurines(figDir, {
    'alpha-lamp/a.md': '# A md\n',
    'alpha-lamp/a.txt': 'A txt\n',
    'alpha-lamp/a.json': 'A json\n',
  });
  const result = planFigurines(share);
  const bot = figBot(result);
  expect(bot).toBeDefined();
  expect(bot!.pages).toHaveLength(1);
  expect(bot!.pages[0]!.relativePosix).toBe('alpha-lamp/a.json');
  const w = allWarnings(result);
  const collisionWarnings = w.filter((s) => s.includes('slug collision'));
  expect(collisionWarnings).toHaveLength(2);
});

test('collision sort: reverse insertion order gives same winner', () => {
  const home = temp('gbrain-r3-collide3-');
  const share = join(home, 'share');
  const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
  // Write in reverse order: a.json last in object literal
  writeFigurines(figDir, {
    'alpha-lamp/a.txt': 'A txt\n',
    'alpha-lamp/a.md': '# A md\n',
    'alpha-lamp/a.json': 'A json\n',
  });
  const result = planFigurines(share);
  const bot = figBot(result);
  expect(bot).toBeDefined();
  expect(bot!.pages).toHaveLength(1);
  expect(bot!.pages[0]!.relativePosix).toBe('alpha-lamp/a.json');
  const w = allWarnings(result);
  const collisionWarnings = w.filter((s) => s.includes('slug collision'));
  expect(collisionWarnings).toHaveLength(2);
});
