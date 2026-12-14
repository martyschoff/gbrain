import {
  chmodSync,
  existsSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  symlinkSync,
  unlinkSync,
  writeFileSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { expect, test } from 'bun:test';
import { loadConfig } from '../scripts/bot-loader/config.ts';
import type { BrainClient } from '../scripts/bot-loader/gbrain-client.ts';
import { FIGURINES_DIR, parseFigurinesManifest, planExportRoots } from '../scripts/bot-loader/multi-account.ts';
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
      puts.push({ source, slug, file, text: existsSync(file) ? readFileSync(file, 'utf8') : '' });
      return { ok: true, pending: false };
    },
    async counts() { return { sources: {}, bots: {}, via: 'pages written by the loader (manifest)' }; },
  };
  return { brain, puts };
}

function goodBotFiles(bot: string): Record<string, string> {
  return {
    'profile.json': `{"id":"${bot}","name":"Bot A"}\n`,
    'memory.md': '# Memory\n\n## 2026-11-12\n\nA fake fact.\n',
    'routines.md': '# Routines\n\n## morning\n\n- schedule: 0 2 * * *\n- prompt: Summarize the day.\n',
    'skills/daily.md': '# Daily\n\nSay hello.\n',
    'notes/scratch.md': 'A note.\n',
  };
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

async function run(config: LoaderConfig, brain: BrainClient, exportRecheck?: (botDir: string) => void) {
  return runLoader({
    config,
    hostname: 'test-host',
    isMounted: () => true,
    brain,
    now: new Date('2026-11-12T12:00:00Z'),
    ...(exportRecheck ? { exportRecheck } : {}),
  });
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

function allWarnings(result: ReturnType<typeof planFigurines>): string[] {
  const w = [...result.warnings];
  for (const b of result.bots) w.push(...(b.warnings ?? []));
  return w;
}

function figBot(result: ReturnType<typeof planFigurines>) {
  return result.bots.find((b: any) => b.summary.id === 'account-a/figurines');
}

// ---- Test 1: Dot-only / empty slug stems rejected as 'bad manifest' ----

test('dot-only / empty slug stems rejected as bad manifest', async () => {
  // Case: file named "...md"
  {
    const home = temp('gbrain-r2-dot1-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { 'alpha-lamp/...md': 'content\n' });
    const result = planFigurines(share);
    const bot = figBot(result);
    const w = allWarnings(result);
    expect(w.some((s) => s.includes('bad manifest'))).toBe(true);
    expect(bot?.pages ?? []).toHaveLength(0);
  }
  // Case: file named "...txt"
  {
    const home = temp('gbrain-r2-dot2-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { 'alpha-lamp/...txt': 'content\n' });
    const result = planFigurines(share);
    const w = allWarnings(result);
    expect(w.some((s) => s.includes('bad manifest'))).toBe(true);
  }
  // Case: file named "...json"
  {
    const home = temp('gbrain-r2-dot3-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { 'alpha-lamp/...json': 'content\n' });
    const result = planFigurines(share);
    const w = allWarnings(result);
    expect(w.some((s) => s.includes('bad manifest'))).toBe(true);
  }
  // Case: file named ".md" (dot then extension only)
  {
    const home = temp('gbrain-r2-dot4-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { 'alpha-lamp/.md': 'content\n' });
    const result = planFigurines(share);
    const w = allWarnings(result);
    expect(w.some((s) => s.includes('bad manifest'))).toBe(true);
  }
  // Case: file named "a/.md" (subdirectory with .md)
  {
    const home = temp('gbrain-r2-dot5-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { 'alpha-lamp/a/.md': 'content\n' });
    const result = planFigurines(share);
    const w = allWarnings(result);
    expect(w.some((s) => s.includes('bad manifest'))).toBe(true);
  }
  // Case: sub-directory named "..."
  {
    const home = temp('gbrain-r2-dot6-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { 'alpha-lamp/.../a.md': 'content\n' });
    const result = planFigurines(share);
    const w = allWarnings(result);
    expect(w.some((s) => s.includes('bad manifest'))).toBe(true);
  }
  // Case: sub-directory named "-"
  {
    const home = temp('gbrain-r2-dot7-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { 'alpha-lamp/-/a.md': 'content\n' });
    const result = planFigurines(share);
    const w = allWarnings(result);
    expect(w.some((s) => s.includes('bad manifest'))).toBe(true);
  }
  // Via parseFigurinesManifest directly
  {
    const r = parseFigurinesManifest(Buffer.from(JSON.stringify({
      version: 1,
      designs: { 'alpha-lamp': { files: { '...md': { size: 1, sha256: 'a'.repeat(64) } } } },
      file_count: 1,
      byte_count: 1,
    })));
    expect(r.ok).toBe(false);
    if (!r.ok) expect(r.reason).toBe('bad manifest');
  }
  // runLoader with "...md" does not crash, good files of other bots still written
  {
    const home = temp('gbrain-r2-dot8-');
    const share = join(home, 'share');
    const rootPath = join(share, 'drops', '_box-export');
    writeBot(join(rootPath, 'bot-a'), 'account-a', 'bot-a', goodBotFiles('bot-a'));
    writeFigurines(join(rootPath, FIGURINES_DIR), { 'alpha-lamp/...md': 'content\n' });
    const { brain, puts } = fakeBrain();
    const result = await runLoader({
      config: configFor(home, share, roots(share)),
      hostname: 'test-host',
      isMounted: () => true,
      brain,
      now: new Date('2026-11-12T12:00:00Z'),
    });
    // Should not throw; bot-a pages should be written
    expect(result).toBeDefined();
    const botAPuts = puts.filter((p) => p.slug.startsWith('account-a/bot-a/'));
    expect(botAPuts.length).toBeGreaterThan(0);
  }
});

// ---- Test 2: Valid names still work ----

test('valid names still work: .a.md, a.b.md, my file.md, JOB.md', () => {
  const home = temp('gbrain-r2-valid-');
  const share = join(home, 'share');
  const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
  writeFigurines(figDir, {
    'alpha-lamp/.a.md': '# A\n',
    'alpha-lamp/a.b.md': '# AB\n',
    'alpha-lamp/my file.md': '# My File\n',
    'alpha-lamp/JOB.md': '# JOB\n',
  });
  const result = planFigurines(share);
  const bot = figBot(result);
  expect(bot).toBeDefined();
  expect(bot.pages).toHaveLength(4);
  const w = allWarnings(result);
  expect(w.some((s) => s.includes('bad manifest'))).toBe(false);
});

// ---- Test 3: Depth boundary ----

test('depth boundary: 5 dirs accepted, 6 dirs rejected', () => {
  // 5 directories under design: alpha-lamp/1/2/3/4/5/a.md -> accepted
  {
    const home = temp('gbrain-r2-depth5-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { 'alpha-lamp/1/2/3/4/5/a.md': '# Deep\n' });
    const result = planFigurines(share);
    const bot = figBot(result);
    expect(bot).toBeDefined();
    expect(bot.pages).toHaveLength(1);
  }
  // 6 directories under design: alpha-lamp/1/2/3/4/5/6/a.md -> rejected
  {
    const home = temp('gbrain-r2-depth6-');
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

// ---- Test 4: Caps ----

test('caps: 500 files accepted, 501 rejected; 393216 bytes accepted, 393217 rejected', () => {
  // 500 files accepted
  {
    const home = temp('gbrain-r2-cap500-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    const files: Record<string, string> = {};
    for (let i = 0; i < 500; i++) files[`alpha-lamp/f${i}.md`] = 'x';
    writeFigurines(figDir, files);
    const result = planFigurines(share);
    const bot = figBot(result);
    expect(bot).toBeDefined();
    expect(bot.pages).toHaveLength(500);
  }
  // 501 files rejected
  {
    const home = temp('gbrain-r2-cap501-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    const files: Record<string, string> = {};
    for (let i = 0; i < 501; i++) files[`alpha-lamp/f${i}.md`] = 'x';
    writeFigurines(figDir, files);
    const result = planFigurines(share);
    const w = allWarnings(result);
    expect(w.some((s) => s.includes('bad manifest'))).toBe(true);
  }
  // 393216 bytes accepted
  {
    const home = temp('gbrain-r2-capbytes-ok-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    // Create a single file of exactly 393216 bytes
    const files: Record<string, string> = {};
    let left = 393216;
    let n = 0;
    while (left > 0) { const take = Math.min(left, 60000); files['alpha-lamp/big' + n + '.md'] = 'x'.repeat(take); left -= take; n++; }
    writeFigurines(figDir, files);
    const result = planFigurines(share, { maxBytes: 500000 });
    const bot = figBot(result);
    expect(bot).toBeDefined();
    expect(bot.pages).toHaveLength(7);
  }
  // 393217 bytes rejected
  {
    const home = temp('gbrain-r2-capbytes-rej-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    const files: Record<string, string> = {};
    let left = 393217;
    let n = 0;
    while (left > 0) { const take = Math.min(left, 60000); files['alpha-lamp/big' + n + '.md'] = 'x'.repeat(take); left -= take; n++; }
    writeFigurines(figDir, files);
    const result = planFigurines(share, { maxBytes: 500000 });
    const w = allWarnings(result);
    expect(w.some((s) => s.includes('bad manifest'))).toBe(true);
  }
});

// ---- Test 5: Consistency ----

test('consistency checks: file_count and byte_count', () => {
  // file_count smaller than listed -> bad manifest
  {
    const home = temp('gbrain-r2-cons1-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { 'alpha-lamp/a.md': 'hello\n' }, { file_count: 0 });
    const result = planFigurines(share);
    const w = allWarnings(result);
    expect(w.some((s) => s.includes('bad manifest'))).toBe(true);
  }
  // file_count equal -> accepted
  {
    const home = temp('gbrain-r2-cons2-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { 'alpha-lamp/a.md': 'hello\n' });
    const result = planFigurines(share);
    const bot = figBot(result);
    expect(bot?.pages).toHaveLength(1);
  }
  // file_count larger -> accepted (unlisted top-level files counted by exporter)
  {
    const home = temp('gbrain-r2-cons3-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { 'alpha-lamp/a.md': 'hello\n' }, { file_count: 5 });
    const result = planFigurines(share);
    const bot = figBot(result);
    expect(bot?.pages).toHaveLength(1);
  }
  // byte_count smaller than sum -> bad manifest
  {
    const home = temp('gbrain-r2-cons4-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { 'alpha-lamp/a.md': 'hello\n' }, { byte_count: 0 });
    const result = planFigurines(share);
    const w = allWarnings(result);
    expect(w.some((s) => s.includes('bad manifest'))).toBe(true);
  }
  // byte_count equal -> accepted
  {
    const home = temp('gbrain-r2-cons5-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { 'alpha-lamp/a.md': 'hello\n' });
    const result = planFigurines(share);
    const bot = figBot(result);
    expect(bot?.pages).toHaveLength(1);
  }
  // file_count 501 -> bad manifest
  {
    const home = temp('gbrain-r2-cons6-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { 'alpha-lamp/a.md': 'hello\n' }, { file_count: 501 });
    const result = planFigurines(share);
    const w = allWarnings(result);
    expect(w.some((s) => s.includes('bad manifest'))).toBe(true);
  }
  // byte_count 393217 -> bad manifest
  {
    const home = temp('gbrain-r2-cons7-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { 'alpha-lamp/a.md': 'hello\n' }, { byte_count: 393217 });
    const result = planFigurines(share);
    const w = allWarnings(result);
    expect(w.some((s) => s.includes('bad manifest'))).toBe(true);
  }
  // non-integer file_count -> bad manifest
  {
    const home = temp('gbrain-r2-cons8-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { 'alpha-lamp/a.md': 'hello\n' }, { file_count: 1.5 });
    const result = planFigurines(share);
    const w = allWarnings(result);
    expect(w.some((s) => s.includes('bad manifest'))).toBe(true);
  }
});

// ---- Test 6: Extension ----

test('extension: .png, .py, no extension rejected; .MD, .Txt, .JSON accepted', () => {
  // Rejected extensions
  for (const [name, ext] of [['img.png', '.png'], ['run.py', '.py'], ['noext', '']]) {
    const home = temp('gbrain-r2-ext-rej-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { [`alpha-lamp/${name}`]: 'content\n' });
    const result = planFigurines(share);
    const w = allWarnings(result);
    expect(w.some((s) => s.includes('bad manifest'))).toBe(true);
  }
  // Accepted extensions (case-insensitive)
  for (const [name, ext] of [['NOTES.MD', '.MD'], ['notes.Txt', '.Txt'], ['data.JSON', '.JSON']]) {
    const home = temp('gbrain-r2-ext-ok-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { [`alpha-lamp/${name}`]: 'content\n' });
    const result = planFigurines(share);
    const bot = figBot(result);
    expect(bot).toBeDefined();
    expect(bot.pages).toHaveLength(1);
  }
});

// ---- Test 7: sha256 format ----

test('sha256 format: uppercase hex, 63 chars, 65 chars, non-hex rejected; lowercase accepted', () => {
  const badCases: [string, string][] = [
    ['uppercase', 'A'.repeat(64)],
    ['63 chars', 'a'.repeat(63)],
    ['65 chars', 'a'.repeat(65)],
    ['non-hex', 'g'.repeat(64)],
  ];
  for (const [label, hash] of badCases) {
    const r = parseFigurinesManifest(Buffer.from(JSON.stringify({
      version: 1,
      designs: { 'alpha-lamp': { files: { 'f.md': { size: 1, sha256: hash } } } },
      file_count: 1,
      byte_count: 1,
    })));
    expect(r.ok).toBe(false);
    if (!r.ok) expect(r.reason).toBe('bad manifest');
  }
  // Valid lowercase accepted
  const r = parseFigurinesManifest(Buffer.from(JSON.stringify({
    version: 1,
    designs: { 'alpha-lamp': { files: { 'f.md': { size: 1, sha256: 'abcdef1234567890abcdef1234567890abcdef1234567890abcdef1234567890' } } } },
    file_count: 1,
    byte_count: 1,
  })));
  expect(r.ok).toBe(true);
});

// ---- Test 8: Redaction output ----

test('redaction: email address in file is redacted in page output', () => {
  const home = temp('gbrain-r2-redact-');
  const share = join(home, 'share');
  const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
  const email = 'ada' + '@' + 'example.org';
  writeFigurines(figDir, { 'alpha-lamp/contact.md': `Reach me at ${email} for info.\n` });
  const result = planFigurines(share);
  const bot = figBot(result);
  expect(bot).toBeDefined();
  // The page should exist (redacted, not rejected)
  expect(bot.pages.length).toBeGreaterThanOrEqual(1);
  const page = bot.pages[0];
  // The page bytes should NOT contain the original email
  const pageText = page.bytes.toString('utf8');
  expect(pageText).not.toContain(email);
  // Warning should mention 'redacted'
  const w = allWarnings(result);
  expect(w.some((s) => s.includes('redacted'))).toBe(true);
});

// ---- Test 9: Unlisted symlink and unlisted secret-named file ----

test('unlisted symlink inside figurines/ rejects folder; unlisted secret-named file rejects folder', () => {
  // Unlisted symlink
  {
    const home = temp('gbrain-r2-sym-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { 'alpha-lamp/notes.md': 'Notes.\n' });
    // Create a symlink not listed in the manifest
    const realFile = join(home, 'real-target.md');
    writeFileSync(realFile, 'target\n');
    symlinkSync(realFile, join(figDir, 'alpha-lamp', 'unlisted-link.md'));
    const result = planFigurines(share);
    const w = allWarnings(result);
    expect(w.some((s) => s.includes('symlink'))).toBe(true);
    const bot = figBot(result);
    expect(bot?.pages ?? []).toHaveLength(0);
  }
  // Unlisted secret-named file
  {
    const home = temp('gbrain-r2-secret-unlisted-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { 'alpha-lamp/notes.md': 'Notes.\n' });
    // Create a secret-named file not in the manifest
    write(join(figDir, 'alpha-lamp', 'api-token.txt'), 'secret stuff\n');
    const result = planFigurines(share);
    const w = allWarnings(result);
    expect(w.some((s) => s.includes('secret rejected'))).toBe(true);
    const bot = figBot(result);
    expect(bot?.pages ?? []).toHaveLength(0);
  }
});

// ---- Test 10: Sort order / collision ----

test('sort order / collision: B.md and b.txt collide, sorted-first key paged', () => {
  const home = temp('gbrain-r2-collide-');
  const share = join(home, 'share');
  const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
  writeFigurines(figDir, {
    'alpha-lamp/B.md': '# B uppercase\n',
    'alpha-lamp/b.txt': 'b lowercase\n',
  });
  const result = planFigurines(share);
  const bot = figBot(result);
  expect(bot).toBeDefined();
  // In ASCII sort, 'B' (0x42) < 'b' (0x62), so B.md comes first
  expect(bot.pages).toHaveLength(1);
  expect(bot.pages[0].relativePosix).toBe('alpha-lamp/B.md');
  expect(bot.summary.skipped).toBe(1);
  const w = allWarnings(result);
  expect(w.some((s) => s.includes('slug collision'))).toBe(true);
});

// ---- Test 11: Same file name in two designs ----

test('same file name in two designs: both paged, no collision', () => {
  const home = temp('gbrain-r2-twodesign-');
  const share = join(home, 'share');
  const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
  writeFigurines(figDir, {
    'alpha-lamp/readme.md': '# Alpha readme\n',
    'beta-stand/readme.md': '# Beta readme\n',
  });
  const result = planFigurines(share);
  const bot = figBot(result);
  expect(bot).toBeDefined();
  expect(bot.pages).toHaveLength(2);
  const w = allWarnings(result);
  expect(w.some((s) => s.includes('slug collision'))).toBe(false);
});

// ---- Test 12: Secret inside a hash-mismatched file ----

test('secret inside hash-mismatched file: folder rejected with hash mismatch and secret rejected', () => {
  const home = temp('gbrain-r2-hashsecret-');
  const share = join(home, 'share');
  const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
  // Write original file and manifest
  writeFigurines(figDir, { 'alpha-lamp/notes.md': 'Original content that is long enough to be padded.\n' });
  // Overwrite with same-length content containing a fake secret
  const secretContent = 'harmless padding line\n' + 'api_key=' + 'not-a-real-value';
  // Ensure same length as original
  const original = 'Original content that is long enough to be padded.\n';
  const padded = secretContent.padEnd(original.length, ' ');
  writeFileSync(join(figDir, 'alpha-lamp', 'notes.md'), padded);
  const result = planFigurines(share);
  const w = allWarnings(result);
  expect(w.some((s) => s.includes('hash mismatch'))).toBe(true);
  expect(w.some((s) => s.includes('secret rejected'))).toBe(true);
  const bot = figBot(result);
  expect(bot?.pages ?? []).toHaveLength(0);
});

// ---- Test 13: Unreadable file ----

test('unreadable file: chmod 000 gives unreadable warning; symlink gives symlink warning', () => {
  if (process.getuid?.() === 0) return; // skip if root
  // Unreadable file
  {
    const home = temp('gbrain-r2-unread-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { 'alpha-lamp/notes.md': 'Notes.\n' });
    const filePath = join(figDir, 'alpha-lamp', 'notes.md');
    try {
      chmodSync(filePath, 0o000);
      const result = planFigurines(share);
      const w = allWarnings(result);
      expect(w.some((s) => s.includes('unreadable'))).toBe(true);
      expect(w.some((s) => s.includes('symlink'))).toBe(false);
      const bot = figBot(result);
      expect(bot?.pages ?? []).toHaveLength(0);
    } finally {
      chmodSync(filePath, 0o644);
    }
  }
  // Symlink in place of a listed file
  {
    const home = temp('gbrain-r2-symlisted-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { 'alpha-lamp/notes.md': 'Notes.\n' });
    const realFile = join(home, 'real-notes.md');
    writeFileSync(realFile, 'Notes.\n');
    unlinkSync(join(figDir, 'alpha-lamp', 'notes.md'));
    symlinkSync(realFile, join(figDir, 'alpha-lamp', 'notes.md'));
    const result = planFigurines(share);
    const w = allWarnings(result);
    expect(w.some((s) => s.includes('symlink'))).toBe(true);
    const bot = figBot(result);
    expect(bot?.pages ?? []).toHaveLength(0);
  }
});

// ---- Test 14: Token-shaped name ----

test('token-shaped name: file and directory with ghp_ prefix rejected as secret', () => {
  const tokenName = 'ghp_' + 'A'.repeat(36) + '.md';
  // File named with token shape
  {
    const home = temp('gbrain-r2-token-file-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { [`alpha-lamp/${tokenName}`]: 'content\n' });
    const result = planFigurines(share);
    const w = allWarnings(result);
    expect(w.some((s) => s.includes('secret rejected'))).toBe(true);
    const bot = figBot(result);
    expect(bot?.pages ?? []).toHaveLength(0);
  }
  // Directory named with token shape
  {
    const home = temp('gbrain-r2-token-dir-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { [`alpha-lamp/${tokenName}/inner.md`]: 'content\n' });
    const result = planFigurines(share);
    const w = allWarnings(result);
    expect(w.some((s) => s.includes('secret rejected'))).toBe(true);
    const bot = figBot(result);
    expect(bot?.pages ?? []).toHaveLength(0);
  }
});

// ---- Test 15: Invalid UTF-8 content ----

test('invalid UTF-8 content: file skipped with rejected invalid utf-8, other files still paged', () => {
  const home = temp('gbrain-r2-utf8-');
  const share = join(home, 'share');
  const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
  // Write a valid file
  writeFigurines(figDir, { 'alpha-lamp/good.md': '# Good\n' });
  // Write an invalid UTF-8 file with correct manifest entry
  const badBytes = Buffer.from([0x61, 0xff, 0xfe, 0x0a]);
  write(join(figDir, 'alpha-lamp', 'bad.md'), badBytes);
  // Rebuild manifest to include both files
  const designs: Record<string, Record<string, { size: number; sha256: string }>> = {
    'alpha-lamp': {
      'good.md': { size: Buffer.from('# Good\n').length, sha256: sha256(Buffer.from('# Good\n')) },
      'bad.md': { size: badBytes.length, sha256: sha256(badBytes) },
    },
  };
  const manifest = buildFigurinesManifest(designs);
  write(join(figDir, 'manifest.json'), JSON.stringify(manifest) + '\n');

  const result = planFigurines(share);
  const bot = figBot(result);
  expect(bot).toBeDefined();
  // The good file should be paged
  expect(bot.pages).toHaveLength(1);
  expect(bot.pages[0].relativePosix).toBe('alpha-lamp/good.md');
  const w = allWarnings(result);
  expect(w.some((s) => s.includes('rejected invalid utf-8'))).toBe(true);
});

// ---- Test 16: Collision key equals final slug for names with dots in the middle ----

test('collision with dots in middle: a.b.md and a.b.txt collide', () => {
  const home = temp('gbrain-r2-dotcollide-');
  const share = join(home, 'share');
  const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
  writeFigurines(figDir, {
    'alpha-lamp/a.b.md': '# AB md\n',
    'alpha-lamp/a.b.txt': 'AB txt\n',
  });
  const result = planFigurines(share);
  const bot = figBot(result);
  expect(bot).toBeDefined();
  expect(bot.pages).toHaveLength(1);
  expect(bot.summary.skipped).toBe(1);
  const w = allWarnings(result);
  expect(w.some((s) => s.includes('slug collision'))).toBe(true);
});
