import { existsSync, mkdirSync, mkdtempSync, readFileSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { describe, expect, test } from 'bun:test';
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

function write(path: string, text: string): void {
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

// ---- figurines helpers ----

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

function setupFigurines(
  share: string,
  files: Record<string, string>,
  manifestOverride?: Record<string, unknown>,
): { home: string; figDir: string } {
  const home = temp('gbrain-fig-');
  const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
  writeFigurines(figDir, files, manifestOverride);
  return { home, figDir };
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

// ---- tests ----

describe('figurines source', () => {
  test('valid folder with 2 designs and subfolder', () => {
    const home = temp('gbrain-fig-valid-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, {
      'alpha-lamp/exports/JOB.md': '# JOB\n\nA fake job.\n',
      'alpha-lamp/notes.txt': 'Some notes.\n',
      'alpha-lamp/spec.json': '{"key":"value"}\n',
      'beta-stand/readme.md': '# Readme\n\nBeta stand.\n',
    });

    const result = planFigurines(share);
    const bot = result.bots.find((b: any) => b.summary.id === 'account-a/figurines');
    expect(bot).toBeDefined();
    expect(bot.summary.id).toBe('account-a/figurines');
    expect(bot.pages).toHaveLength(4);
    expect(result.warnings).toHaveLength(0);

    for (const page of bot.pages) {
      expect(page.botId).toBe('figurines');
      expect(page.botName).toBe('figurines');
      expect(page.account).toBe('account-a');
    }

    const relPosixes = bot.pages.map((p: any) => p.relativePosix).sort();
    expect(relPosixes).toEqual([
      'alpha-lamp/exports/JOB.md',
      'alpha-lamp/notes.txt',
      'alpha-lamp/spec.json',
      'beta-stand/readme.md',
    ]);

    for (const page of bot.pages) {
      const buf = readFileSync(page.absolute);
      expect(page.bytes).toEqual(buf);
    }

    expect(result.active).toContainEqual({ source: 'account-a', bot: 'account-a/figurines' });
  });

  test('end-to-end with runLoader and fakeBrain', async () => {
    const home = temp('gbrain-fig-e2e-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, {
      'alpha-lamp/exports/JOB.md': '# JOB\n\nA fake job for e2e.\n',
    });

    const { brain, puts } = fakeBrain();
    const result = await run(configFor(home, share, roots(share)), brain);
    expect(result.exitCode).toBe(0);

    const figPut = puts.find((p) => p.slug === 'account-a/figurines/alpha-lamp/exports/job');
    expect(figPut).toBeDefined();
    expect(figPut!.text).toContain('A fake job for e2e.');
    expect(figPut!.text).toContain('bot: "figurines"');
    expect(result.summaryText).toContain('figurines');
  });

  test('empty design files {} is accepted', () => {
    const home = temp('gbrain-fig-empty-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    const manifest = buildFigurinesManifest({ 'empty-design': {} });
    write(join(figDir, 'manifest.json'), JSON.stringify(manifest) + '\n');

    const result = planFigurines(share);
    const bot = result.bots.find((b: any) => b.summary.id === 'account-a/figurines');
    expect(bot).toBeDefined();
    expect(bot.pages).toHaveLength(0);
    expect(result.warnings).toHaveLength(0);
  });

  test('manifest rejections yield bad manifest warning', () => {
    const cases: [string, Record<string, unknown>][] = [
      ['extra top-level key', { exported_at: STAMP }],
      ['missing byte_count', { byte_count: undefined }],
      ['version 2', { version: 2 }],
      ['designs is an array', { designs: [] }],
      ['design name .hidden', { designs: { '.hidden': { files: {} } } }],
      ['design name a/b', { designs: { 'a/b': { files: {} } } }],
      ['design name 65 chars', { designs: { ['a'.repeat(65)]: { files: {} } } }],
      ['design value extra key', { designs: { 'good-name': { files: {}, extra: 1 } } }],
      ['entry extra key', { designs: { 'good-name': { files: { 'f.md': { size: 1, sha256: 'a'.repeat(64), extra: 1 } } } } }],
      ['sha256 uppercase', { designs: { 'good-name': { files: { 'f.md': { size: 1, sha256: 'A'.repeat(64) } } } } }],
      ['sha256 short', { designs: { 'good-name': { files: { 'f.md': { size: 1, sha256: 'abc' } } } } }],
      ['negative size', { designs: { 'good-name': { files: { 'f.md': { size: -1, sha256: 'a'.repeat(64) } } } } }],
      ['float size', { designs: { 'good-name': { files: { 'f.md': { size: 1.5, sha256: 'a'.repeat(64) } } } } }],
      ['file_count smaller than listed', {
        designs: { 'good-name': { files: { 'f.md': { size: 5, sha256: 'a'.repeat(64) } } } },
        file_count: 0,
      }],
      ['byte_count smaller than sum', {
        designs: { 'good-name': { files: { 'f.md': { size: 10, sha256: 'a'.repeat(64) } } } },
        byte_count: 5,
      }],
      ['501 listed files', (() => {
        const files: Record<string, { size: number; sha256: string }> = {};
        for (let i = 0; i < 501; i++) files[`f${i}.md`] = { size: 1, sha256: 'a'.repeat(64) };
        return { designs: { 'good-name': { files } } };
      })()],
      ['listed bytes over 393216', (() => {
        const files: Record<string, { size: number; sha256: string }> = {};
        for (let i = 0; i < 100; i++) files[`f${i}.md`] = { size: 4000, sha256: 'a'.repeat(64) };
        return { designs: { 'good-name': { files } } };
      })()],
      ['rel extension .png', { designs: { 'good-name': { files: { 'image.png': { size: 1, sha256: 'a'.repeat(64) } } } } }],
      ['rel extension .py', { designs: { 'good-name': { files: { 'script.py': { size: 1, sha256: 'a'.repeat(64) } } } } }],
      ['rel no extension', { designs: { 'good-name': { files: { 'noext': { size: 1, sha256: 'a'.repeat(64) } } } } }],
      ['rel component with ;', { designs: { 'good-name': { files: { 'bad;name.md': { size: 1, sha256: 'a'.repeat(64) } } } } }],
      ['rel component with "', { designs: { 'good-name': { files: { 'bad"name.md': { size: 1, sha256: 'a'.repeat(64) } } } } }],
      ['rel component with *', { designs: { 'good-name': { files: { 'bad*name.md': { size: 1, sha256: 'a'.repeat(64) } } } } }],
      ['depth 7', { designs: { 'good-name': { files: { 'a/b/c/d/e/f/g.md': { size: 1, sha256: 'a'.repeat(64) } } } } }],
    ];

    for (const [label, override] of cases) {
      const home = temp('gbrain-fig-rej-');
      const share = join(home, 'share');
      const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
      const manifest = buildFigurinesManifest({}, override);
      // Remove undefined keys
      for (const k of Object.keys(manifest)) {
        if (manifest[k] === undefined) delete manifest[k];
      }
      write(join(figDir, 'manifest.json'), JSON.stringify(manifest) + '\n');

      const result = planFigurines(share);
      const bot = result.bots.find((b: any) => b.summary.id === 'account-a/figurines');
      const allWarnings = [...result.warnings, ...(bot?.warnings ?? [])];
      const hasBadManifest = allWarnings.some((w: string) => w.includes('bad manifest'));
      expect(hasBadManifest).toBe(true);
      if (bot) expect(bot.pages).toHaveLength(0);
    }
  });

  test('depth 6 is accepted', () => {
    const home = temp('gbrain-fig-depth6-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, {
      'good-name/a/b/c/d/e/f.md': '# Deep\n\nSix levels.\n',
    });

    const result = planFigurines(share);
    const bot = result.bots.find((b: any) => b.summary.id === 'account-a/figurines');
    expect(bot).toBeDefined();
    expect(bot.pages).toHaveLength(1);
    expect(result.warnings).toHaveLength(0);
  });

  test('path escape cases via parseFigurinesManifest', () => {
    // design '..' is a bad design name -> 'bad manifest'
    const r1 = parseFigurinesManifest(Buffer.from(JSON.stringify({
      version: 1,
      designs: { '..': { files: { 'x.md': { size: 1, sha256: 'a'.repeat(64) } } } },
      file_count: 1,
      byte_count: 1,
    })));
    expect(r1.ok).toBe(false);
    if (!r1.ok) expect(r1.reason).toBe('bad manifest');

    // rel with '..' component -> 'path escape'
    const r2 = parseFigurinesManifest(Buffer.from(JSON.stringify({
      version: 1,
      designs: { 'good-name': { files: { '../x.md': { size: 1, sha256: 'a'.repeat(64) } } } },
      file_count: 1,
      byte_count: 1,
    })));
    expect(r2.ok).toBe(false);
    if (!r2.ok) expect(r2.reason).toBe('path escape');

    // rel with '.' component -> 'path escape'
    const r3 = parseFigurinesManifest(Buffer.from(JSON.stringify({
      version: 1,
      designs: { 'good-name': { files: { './x.md': { size: 1, sha256: 'a'.repeat(64) } } } },
      file_count: 1,
      byte_count: 1,
    })));
    expect(r3.ok).toBe(false);
    if (!r3.ok) expect(r3.reason).toBe('path escape');

    // rel with empty component (double slash) -> 'path escape'
    const r4 = parseFigurinesManifest(Buffer.from(JSON.stringify({
      version: 1,
      designs: { 'good-name': { files: { 'a//b.md': { size: 1, sha256: 'a'.repeat(64) } } } },
      file_count: 1,
      byte_count: 1,
    })));
    expect(r4.ok).toBe(false);
    if (!r4.ok) expect(r4.reason).toBe('path escape');

    // rel with leading slash -> 'path escape'
    const r5 = parseFigurinesManifest(Buffer.from(JSON.stringify({
      version: 1,
      designs: { 'good-name': { files: { '/x.md': { size: 1, sha256: 'a'.repeat(64) } } } },
      file_count: 1,
      byte_count: 1,
    })));
    expect(r5.ok).toBe(false);
    if (!r5.ok) expect(r5.reason).toBe('path escape');

    // rel with backslash -> 'path escape'
    const r6 = parseFigurinesManifest(Buffer.from(JSON.stringify({
      version: 1,
      designs: { 'good-name': { files: { 'a\\b.md': { size: 1, sha256: 'a'.repeat(64) } } } },
      file_count: 1,
      byte_count: 1,
    })));
    expect(r6.ok).toBe(false);
    if (!r6.ok) expect(r6.reason).toBe('path escape');

    // rel with NUL -> 'path escape'
    const r7 = parseFigurinesManifest(Buffer.from(JSON.stringify({
      version: 1,
      designs: { 'good-name': { files: { 'a\x00b.md': { size: 1, sha256: 'a'.repeat(64) } } } },
      file_count: 1,
      byte_count: 1,
    })));
    expect(r7.ok).toBe(false);
    if (!r7.ok) expect(r7.reason).toBe('path escape');
  });

  test('sha256 mismatch rejects the whole folder', () => {
    const home = temp('gbrain-fig-hash-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { 'alpha-lamp/notes.md': 'Original content.\n' });
    // Overwrite file with different content
    writeFileSync(join(figDir, 'alpha-lamp', 'notes.md'), 'Changed  content.\n');

    const result = planFigurines(share);
    const bot = result.bots.find((b: any) => b.summary.id === 'account-a/figurines');
    const allWarnings = [...result.warnings, ...(bot?.warnings ?? [])];
    expect(allWarnings.some((w: string) => w.includes('hash mismatch'))).toBe(true);
    if (bot) expect(bot.pages).toHaveLength(0);
  });

  test('size mismatch rejects the whole folder', () => {
    const home = temp('gbrain-fig-size-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    // Write file, then patch manifest to have wrong size
    write(join(figDir, 'alpha-lamp', 'notes.md'), 'Content here.\n');
    const buf = Buffer.from('Content here.\n');
    const manifest = buildFigurinesManifest({
      'alpha-lamp': { 'notes.md': { size: buf.length + 10, sha256: sha256(buf) } },
    });
    write(join(figDir, 'manifest.json'), JSON.stringify(manifest) + '\n');

    const result = planFigurines(share);
    const bot = result.bots.find((b: any) => b.summary.id === 'account-a/figurines');
    const allWarnings = [...result.warnings, ...(bot?.warnings ?? [])];
    expect(allWarnings.some((w: string) => w.includes('size mismatch'))).toBe(true);
    if (bot) expect(bot.pages).toHaveLength(0);
  });

  test('listed file missing from disk', () => {
    const home = temp('gbrain-fig-missing-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, {
      'alpha-lamp/notes.md': 'Notes.\n',
      'alpha-lamp/extra.md': 'Extra.\n',
    });
    // Remove one file
    const { unlinkSync } = require('node:fs');
    unlinkSync(join(figDir, 'alpha-lamp', 'notes.md'));

    const result = planFigurines(share);
    const bot = result.bots.find((b: any) => b.summary.id === 'account-a/figurines');
    const allWarnings = [...result.warnings, ...(bot?.warnings ?? [])];
    expect(allWarnings.some((w: string) => w.includes('missing'))).toBe(true);
    // The other file should still be paged
    if (bot) expect(bot.pages.length).toBeGreaterThanOrEqual(1);
  });

  test('binary file skipped with rejected binary', () => {
    const home = temp('gbrain-fig-binary-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    const binaryContent = Buffer.from([0x48, 0x00, 0x65, 0x6c, 0x6c, 0x6f]); // "H\0ello"
    write(join(figDir, 'alpha-lamp', 'data.md'), binaryContent);
    const manifest = buildFigurinesManifest({
      'alpha-lamp': { 'data.md': { size: binaryContent.length, sha256: sha256(binaryContent) } },
    });
    write(join(figDir, 'manifest.json'), JSON.stringify(manifest) + '\n');

    const result = planFigurines(share);
    const bot = result.bots.find((b: any) => b.summary.id === 'account-a/figurines');
    const allWarnings = [...result.warnings, ...(bot?.warnings ?? [])];
    expect(allWarnings.some((w: string) => w.includes('rejected binary'))).toBe(true);
    if (bot) expect(bot.pages).toHaveLength(0);
  });

  test('oversized file skipped', () => {
    const home = temp('gbrain-fig-oversize-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    const bigText = 'x'.repeat(200);
    writeFigurines(figDir, { 'alpha-lamp/big.md': bigText });

    const result = planFigurines(share, { maxBytes: 100 });
    const bot = result.bots.find((b: any) => b.summary.id === 'account-a/figurines');
    const allWarnings = [...result.warnings, ...(bot?.warnings ?? [])];
    expect(allWarnings.some((w: string) => w.includes('oversized'))).toBe(true);
    if (bot) expect(bot.pages).toHaveLength(0);
  });

  test('unlisted extra file on disk ignored with warning', () => {
    const home = temp('gbrain-fig-unlisted-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { 'alpha-lamp/notes.md': 'Notes.\n' });
    // Add an extra file not in the manifest
    write(join(figDir, 'alpha-lamp', 'stray.md'), 'Stray.\n');

    const result = planFigurines(share);
    const bot = result.bots.find((b: any) => b.summary.id === 'account-a/figurines');
    const allWarnings = [...result.warnings, ...(bot?.warnings ?? [])];
    expect(allWarnings.some((w: string) => w.includes('ignored unlisted 1'))).toBe(true);
    if (bot) expect(bot.pages).toHaveLength(1);
  });

  test('manifest changed during recheck', () => {
    const home = temp('gbrain-fig-recheck-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { 'alpha-lamp/notes.md': 'Notes.\n' });

    const result = planFigurines(share, {
      recheck: (dir: string) => {
        // Rewrite manifest with different content
        write(join(dir, 'manifest.json'), JSON.stringify({
          version: 1, designs: {}, file_count: 0, byte_count: 0,
        }) + '\n');
      },
    });
    const bot = result.bots.find((b: any) => b.summary.id === 'account-a/figurines');
    const allWarnings = [...result.warnings, ...(bot?.warnings ?? [])];
    expect(allWarnings.some((w: string) => w.includes('manifest changed'))).toBe(true);
  });

  test('secret in file content rejects the whole folder', () => {
    const home = temp('gbrain-fig-secret-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    const secretText = 'api_key=' + 'not-a-real-value';
    writeFigurines(figDir, { 'alpha-lamp/creds.md': secretText });

    const result = planFigurines(share);
    const bot = result.bots.find((b: any) => b.summary.id === 'account-a/figurines');
    const allWarnings = [...result.warnings, ...(bot?.warnings ?? [])];
    expect(allWarnings.some((w: string) => w.includes('secret rejected'))).toBe(true);
    if (bot) expect(bot.pages).toHaveLength(0);
  });

  test('secret-named file rejects the folder', () => {
    const home = temp('gbrain-fig-secretname-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { 'alpha-lamp/api-token.md': 'Some content.\n' });

    const result = planFigurines(share);
    const bot = result.bots.find((b: any) => b.summary.id === 'account-a/figurines');
    const allWarnings = [...result.warnings, ...(bot?.warnings ?? [])];
    expect(allWarnings.some((w: string) => w.includes('secret rejected'))).toBe(true);
    if (bot) expect(bot.pages).toHaveLength(0);
  });

  test('symlinked figurines directory', () => {
    const home = temp('gbrain-fig-symlink-dir-');
    const share = join(home, 'share');
    const rootPath = join(share, 'drops', '_box-export');
    const realDir = join(home, 'real-fig');
    mkdirSync(realDir, { recursive: true });
    writeFigurines(realDir, { 'alpha-lamp/notes.md': 'Notes.\n' });
    mkdirSync(rootPath, { recursive: true });
    symlinkSync(realDir, join(rootPath, FIGURINES_DIR));

    const result = planFigurines(share);
    const allWarnings = [...result.warnings];
    for (const b of result.bots) allWarnings.push(...(b.warnings ?? []));
    expect(allWarnings.some((w: string) => w.includes('symlink'))).toBe(true);
    const bot = result.bots.find((b: any) => b.summary.id === 'account-a/figurines');
    if (bot) expect(bot.pages).toHaveLength(0);
  });

  test('symlinked file inside figurines', () => {
    const home = temp('gbrain-fig-symlink-file-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { 'alpha-lamp/notes.md': 'Notes.\n' });
    // Replace a file with a symlink
    const realFile = join(home, 'real-notes.md');
    writeFileSync(realFile, 'Notes.\n');
    const { unlinkSync } = require('node:fs');
    unlinkSync(join(figDir, 'alpha-lamp', 'notes.md'));
    symlinkSync(realFile, join(figDir, 'alpha-lamp', 'notes.md'));

    const result = planFigurines(share);
    const bot = result.bots.find((b: any) => b.summary.id === 'account-a/figurines');
    const allWarnings = [...result.warnings, ...(bot?.warnings ?? [])];
    expect(allWarnings.some((w: string) => w.includes('symlink'))).toBe(true);
    if (bot) expect(bot.pages).toHaveLength(0);
  });

  test('symlinked manifest.json', () => {
    const home = temp('gbrain-fig-symlink-manifest-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { 'alpha-lamp/notes.md': 'Notes.\n' });
    const realManifest = join(home, 'real-manifest.json');
    writeFileSync(realManifest, readFileSync(join(figDir, 'manifest.json')));
    const { unlinkSync } = require('node:fs');
    unlinkSync(join(figDir, 'manifest.json'));
    symlinkSync(realManifest, join(figDir, 'manifest.json'));

    const result = planFigurines(share);
    const bot = result.bots.find((b: any) => b.summary.id === 'account-a/figurines');
    const allWarnings = [...result.warnings, ...(bot?.warnings ?? [])];
    expect(allWarnings.some((w: string) => w.includes('symlink'))).toBe(true);
    if (bot) expect(bot.pages).toHaveLength(0);
  });

  test('missing manifest.json in figurines/', () => {
    const home = temp('gbrain-fig-nomanifest-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    mkdirSync(figDir, { recursive: true });
    // No manifest.json

    const result = planFigurines(share);
    const bot = result.bots.find((b: any) => b.summary.id === 'account-a/figurines');
    const allWarnings = [...result.warnings, ...(bot?.warnings ?? [])];
    expect(allWarnings.some((w: string) => w.includes('bad manifest'))).toBe(true);
    if (bot) expect(bot.pages).toHaveLength(0);
  });

  test('slug collision: JOB.md and JOB.json in one design', () => {
    const home = temp('gbrain-fig-collision-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, {
      'alpha-lamp/JOB.md': '# JOB md\n',
      'alpha-lamp/JOB.json': '{"job":true}\n',
    });

    const result = planFigurines(share);
    const bot = result.bots.find((b: any) => b.summary.id === 'account-a/figurines');
    expect(bot).toBeDefined();
    // First (sorted) should be paged, second skipped
    expect(bot.pages).toHaveLength(1);
    expect(bot.summary.skipped).toBe(1);
    const allWarnings = [...result.warnings, ...(bot?.warnings ?? [])];
    expect(allWarnings.some((w: string) => w.includes('slug collision'))).toBe(true);
  });

  test('bot folder still ingested normally when figurines/ is present and broken', () => {
    const home = temp('gbrain-fig-bot-ok-');
    const share = join(home, 'share');
    const rootPath = join(share, 'drops', '_box-export');
    // Write a good bot
    writeBot(join(rootPath, 'bot-a'), 'account-a', 'bot-a', goodBotFiles('bot-a'));
    // Write a broken figurines folder (no manifest)
    mkdirSync(join(rootPath, FIGURINES_DIR), { recursive: true });

    const result = planFigurines(share);
    const botA = result.bots.find((b: any) => b.summary.id === 'account-a/bot-a');
    expect(botA).toBeDefined();
    expect(botA.pages.length).toBeGreaterThan(0);
    // Figurines should have a warning but bot should be fine
    const figBot = result.bots.find((b: any) => b.summary.id === 'account-a/figurines');
    const figWarnings = [...result.warnings, ...(figBot?.warnings ?? [])];
    expect(figWarnings.some((w: string) => w.includes('bad manifest'))).toBe(true);
  });

  test('extension .MD (upper case) is accepted', () => {
    const home = temp('gbrain-fig-upperext-');
    const share = join(home, 'share');
    const figDir = join(share, 'drops', '_box-export', FIGURINES_DIR);
    writeFigurines(figDir, { 'alpha-lamp/NOTES.MD': '# Notes\n\nUpper case ext.\n' });

    const result = planFigurines(share);
    const bot = result.bots.find((b: any) => b.summary.id === 'account-a/figurines');
    expect(bot).toBeDefined();
    expect(bot.pages).toHaveLength(1);
    expect(result.warnings).toHaveLength(0);
  });
});
