import { existsSync, mkdirSync, mkdtempSync, readFileSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, relative } from 'node:path';
import { describe, expect, test } from 'bun:test';
import { loadConfig } from '../scripts/bot-loader/config.ts';
import type { BrainClient } from '../scripts/bot-loader/gbrain-client.ts';
import { planExportRoots } from '../scripts/bot-loader/multi-account.ts';
import { sha256 } from '../scripts/bot-loader/render.ts';
import { runLoader } from '../scripts/bot-loader/run.ts';
import type { LoaderConfig } from '../scripts/bot-loader/config.ts';

const STAMP = '2026-11-12T02:00:00-05:00';
const STALE_STAMP = '2026-10-01T02:00:00-04:00';
const GOLDEN = join(import.meta.dir, 'fixtures', 'bot-loader-figurines', 'bot-plan-baseline.json');

// ── helpers ──────────────────────────────────────────────────────────────────

function temp(prefix: string): string {
  return mkdtempSync(join(tmpdir(), prefix));
}

function write(path: string, text: string): void {
  mkdirSync(join(path, '..'), { recursive: true });
  writeFileSync(path, text);
}

function goodFiles(bot: string): Record<string, string> {
  return {
    'profile.json': `{"id":"${bot}","name":"Bot A"}\n`,
    'memory.md': '# Memory\n\n## 2026-11-12\n\nA fake fact.\n',
    'routines.md': '# Routines\n\n## morning\n\n- schedule: 0 2 * * *\n',
    'skills/daily.md': '# Daily\n\nSay hello.\n',
    'notes/scratch.md': 'A note.\n',
  };
}

function writeBot(
  dir: string,
  account: string,
  bot: string,
  files: Record<string, string>,
  patch?: (m: Record<string, unknown>) => void,
  stamp?: string,
): void {
  const listed: Record<string, { size: number; sha256: string }> = {};
  for (const [rel, text] of Object.entries(files)) {
    write(join(dir, rel), text);
    const buf = Buffer.from(text);
    listed[rel] = { size: buf.length, sha256: sha256(buf) };
  }
  const manifest: Record<string, unknown> = {
    version: 1,
    bot_name: 'Bot A',
    bot_id: bot,
    account,
    exported_at: stamp ?? STAMP,
    files: listed,
  };
  patch?.(manifest);
  write(join(dir, 'manifest.json'), JSON.stringify(manifest) + '\n');
}

function writeFigurines(
  dir: string,
  designs: Record<string, Record<string, string>>,
  patch?: (m: Record<string, unknown>) => void,
): void {
  const designsOut: Record<string, { files: Record<string, { size: number; sha256: string }> }> = {};
  let totalSize = 0;
  let totalCount = 0;
  for (const [design, files] of Object.entries(designs)) {
    const fileMap: Record<string, { size: number; sha256: string }> = {};
    for (const [rel, text] of Object.entries(files)) {
      write(join(dir, design, rel), text);
      const buf = Buffer.from(text);
      fileMap[rel] = { size: buf.length, sha256: sha256(buf) };
      totalSize += buf.length;
      totalCount++;
    }
    designsOut[design] = { files: fileMap };
  }
  const manifest: Record<string, unknown> = {
    version: 1,
    designs: designsOut,
    file_count: totalCount,
    byte_count: totalSize,
  };
  patch?.(manifest);
  write(join(dir, 'manifest.json'), JSON.stringify(manifest) + '\n');
}

// ── buildBots ────────────────────────────────────────────────────────────────

function buildBots(rootDir: string, account: string): void {
  const base = join(rootDir);

  // Two good bots
  writeBot(join(base, 'bot-alpha'), account, 'bot-alpha', goodFiles('bot-alpha'));
  writeBot(join(base, 'bot-beta'), account, 'bot-beta', {
    ...goodFiles('bot-beta'),
    'chat_digest.md': '# Chat\n\n## 2026-11-12\n\nSome digest.\n',
  });

  // SHA mismatch (same length, different content)
  const shaDir = join(base, 'bot-sha');
  const originalMemory = goodFiles('bot-sha')['memory.md'];
  // Tampered content must be exactly the same byte length so only hash differs
  const tamperedMemory = originalMemory.replace('A fake fact.', 'B fake fact.');
  writeBot(shaDir, account, 'bot-sha', { ...goodFiles('bot-sha'), 'memory.md': tamperedMemory });
  // Overwrite memory.md on disk with different content but same length
  writeFileSync(join(shaDir, 'memory.md'), originalMemory);

  // Secret in memory.md
  const secretDir = join(base, 'bot-secret');
  const secretContent = '# Memory\n\n## 2026-11-12\n\n' + 'api_key=' + 'not-a-real-value\n';
  writeBot(secretDir, account, 'bot-secret', {
    ...goodFiles('bot-secret'),
    'memory.md': secretContent,
  });

  // Oversized note (maxBytes=2000, note=3000 bytes)
  const bigDir = join(base, 'bot-big');
  const bigNote = 'x'.repeat(3000);
  writeBot(bigDir, account, 'bot-big', {
    ...goodFiles('bot-big'),
    'notes/big.md': bigNote,
  });

  // Missing listed file
  const missDir = join(base, 'bot-missing');
  writeBot(missDir, account, 'bot-missing', {
    ...goodFiles('bot-missing'),
  });
  // Patch manifest to list notes/gone.md that doesn't exist on disk
  const missManifest = JSON.parse(readFileSync(join(missDir, 'manifest.json'), 'utf8'));
  missManifest.files['notes/gone.md'] = { size: 10, sha256: 'a'.repeat(64) };
  writeFileSync(join(missDir, 'manifest.json'), JSON.stringify(missManifest) + '\n');

  // Stale stamp
  writeBot(join(base, 'bot-stale'), account, 'bot-stale', goodFiles('bot-stale'), undefined, STALE_STAMP);

  // Bad manifest (not JSON)
  const badDir = join(base, 'bot-bad-manifest');
  mkdirSync(badDir, { recursive: true });
  writeFileSync(join(badDir, 'manifest.json'), 'NOT JSON{{{');

  // No manifest at all
  const noManDir = join(base, 'bot-no-manifest');
  mkdirSync(noManDir, { recursive: true });
  write(join(noManDir, 'memory.md'), '# Memory\n\nOrphan.\n');

  // Account-level dirs (silently skipped)
  for (const dir of ['bots', 'email', 'public']) {
    const d = join(base, dir);
    mkdirSync(d, { recursive: true });
    write(join(d, 'readme.txt'), 'account-level\n');
  }

  // Dotted entry
  const hiddenDir = join(base, '.hidden');
  mkdirSync(hiddenDir, { recursive: true });
  write(join(hiddenDir, 'note.md'), 'hidden\n');

  // Plain file at root
  writeFileSync(join(base, 'root-file.txt'), 'root\n');
}

// ── snapshot ─────────────────────────────────────────────────────────────────

type SnapPage = {
  relativePosix: string;
  absolute: string;
  account: string;
  botId: string;
  botName: string;
  source: string;
  targetRoot: string;
  bytesSha256: string;
  byteLength: number;
};

type SnapBot = {
  summary: Record<string, unknown>;
  pages: SnapPage[];
};

type SnapRoot = {
  account: string;
  warnings: string[];
  active: { source: string; bot: string }[];
  bots: SnapBot[];
};

function snapshot(plan: any[], rootDir: string): SnapRoot[] {
  return plan.map((root: any) => ({
    account: root.account,
    warnings: (root.warnings as string[]).map((w: string) => w.replaceAll(rootDir, '<ROOT>')),
    active: root.active,
    bots: (root.bots as any[]).map((bot: any) => ({
      summary: bot.summary,
      pages: (bot.pages as any[]).map((p: any) => ({
        relativePosix: p.relativePosix,
        absolute: relative(rootDir, p.absolute).replaceAll('\\', '/'),
        account: p.account,
        botId: p.botId,
        botName: p.botName,
        source: p.source,
        targetRoot: (p.targetRoot as string).split('/').pop(),
        bytesSha256: sha256(Buffer.from(p.bytes)),
        byteLength: (p.bytes as Uint8Array).byteLength,
      })),
    })),
  }));
}

function planOpts() {
  return { maxBytes: 2000, now: new Date('2026-11-12T12:00:00Z'), maxAgeHours: 48 };
}

function filterFigurines(snap: SnapRoot[]): SnapRoot[] {
  return snap.map((r) => ({
    ...r,
    warnings: r.warnings.filter((w) => !w.startsWith(`export ${r.account}/figurines`)),
    active: r.active.filter((a) => !a.bot.endsWith('/figurines')),
    bots: r.bots.filter((b) => !(b.summary as any)?.id?.endsWith('/figurines')),
  }));
}

function hasFigurinesEntries(snap: SnapRoot[], account: string): boolean {
  return snap.some(
    (r) =>
      r.account === account &&
      (r.bots.some((b) => (b.summary as any)?.id?.endsWith('/figurines')) ||
        r.active.some((a) => a.bot.endsWith('/figurines'))),
  );
}

function figurinesWarnings(snap: SnapRoot[], account: string): string[] {
  return snap.flatMap((r) =>
    r.account === account ? r.warnings.filter((w) => w.startsWith(`export ${account}/figurines`)) : [],
  );
}

function figurinesPages(snap: SnapRoot[], account: string): SnapPage[] {
  return snap.flatMap((r) =>
    r.account === account
      ? r.bots.filter((b) => (b.summary as any)?.id?.endsWith('/figurines')).flatMap((b) => b.pages)
      : [],
  );
}

// ── config helpers (copied from existing test) ───────────────────────────────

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

function configFor(home: string, share: string, exportRoots: Record<string, unknown>[]): LoaderConfig {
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
    export_roots: exportRoots,
  }));
  writeFileSync(join(home, 'host.env'), 'GBRAIN_EXPECTED_HOST=test-host\n');
  return loadConfig(path, home);
}

function roots(share: string): Record<string, unknown>[] {
  return [
    { account: 'account-a', path: join(share, 'drops', '_box-export'), source: 'account-a', target_root: join(share, 'pages-a') },
  ];
}

// ── golden baseline ──────────────────────────────────────────────────────────

function ensureBaseline(snap: SnapRoot[]): void {
  if (process.env.UPDATE_BASELINE === '1') {
    mkdirSync(join(GOLDEN, '..'), { recursive: true });
    writeFileSync(GOLDEN, JSON.stringify(snap, null, 2) + '\n');
    return;
  }
  if (!existsSync(GOLDEN)) {
    throw new Error(
      `Baseline golden file missing: ${GOLDEN}\n` +
      'Run with UPDATE_BASELINE=1 to generate it.',
    );
  }
}

function readBaseline(): SnapRoot[] {
  return JSON.parse(readFileSync(GOLDEN, 'utf8'));
}

// ── tests ────────────────────────────────────────────────────────────────────

describe('figurines differential', () => {
  test('bot plan without figurines matches the pre-change baseline', () => {
    const rootDir = temp('fig-diff-base-');
    buildBots(rootDir, 'account-a');

    const plan = planExportRoots(
      [{ account: 'account-a', path: rootDir, source: 'account-a', targetRoot: '/tmp/pages-a', ensureSource: false }],
      planOpts(),
    );
    const snap = snapshot(plan, rootDir);

    ensureBaseline(snap);
    const baseline = readBaseline();
    expect(snap).toEqual(baseline);
  });

  test('adding a valid figurines folder leaves the bot plan identical', () => {
    const rootDir = temp('fig-diff-valid-');
    buildBots(rootDir, 'account-a');

    // Add valid figurines
    writeFigurines(join(rootDir, 'figurines'), {
      'alpha-lamp': {
        'design.md': '# Alpha Lamp\n\nA lamp design.\n',
        'specs/notes.txt': 'Some specs.\n',
      },
      'beta-stand': {
        'readme.md': '# Beta Stand\n\nA stand design.\n',
      },
    });

    const plan = planExportRoots(
      [{ account: 'account-a', path: rootDir, source: 'account-a', targetRoot: '/tmp/pages-a', ensureSource: false }],
      planOpts(),
    );
    const snap = snapshot(plan, rootDir);
    const filtered = filterFigurines(snap);
    const baseline = readBaseline();

    expect(filtered).toEqual(baseline);
    expect(hasFigurinesEntries(snap, 'account-a')).toBe(true);
    expect(figurinesPages(snap, 'account-a').length).toBeGreaterThan(0);
  });

  test('adding a broken figurines folder leaves bots identical and still warns', () => {
    const rootDir = temp('fig-diff-broken-');
    buildBots(rootDir, 'account-a');

    // Bad manifest (not JSON)
    const figDir = join(rootDir, 'figurines');
    mkdirSync(figDir, { recursive: true });
    writeFileSync(join(figDir, 'manifest.json'), 'NOT JSON{{{');

    const plan = planExportRoots(
      [{ account: 'account-a', path: rootDir, source: 'account-a', targetRoot: '/tmp/pages-a', ensureSource: false }],
      planOpts(),
    );
    const snap = snapshot(plan, rootDir);
    const filtered = filterFigurines(snap);
    const baseline = readBaseline();

    expect(filtered).toEqual(baseline);
    // Should have figurines-related warnings
    const figWarns = figurinesWarnings(snap, 'account-a');
    expect(figWarns.length).toBeGreaterThan(0);
    // No figurines pages
    expect(figurinesPages(snap, 'account-a')).toHaveLength(0);
  });

  test('runLoader output for bots is identical with and without figurines/', async () => {
    // Without figurines
    const home1 = temp('fig-diff-run1-');
    const share1 = join(home1, 'share');
    const root1 = join(share1, 'drops', '_box-export');
    mkdirSync(root1, { recursive: true });
    buildBots(root1, 'account-a');

    const cfg1 = configFor(home1, share1, roots(share1));
    const { brain: brain1, puts: puts1 } = fakeBrain();
    const res1 = await runLoader({
      config: cfg1,
      hostname: 'test-host',
      isMounted: () => true,
      brain: brain1,
      now: new Date('2026-11-12T12:00:00Z'),
    });

    // With figurines
    const home2 = temp('fig-diff-run2-');
    const share2 = join(home2, 'share');
    const root2 = join(share2, 'drops', '_box-export');
    mkdirSync(root2, { recursive: true });
    buildBots(root2, 'account-a');
    writeFigurines(join(root2, 'figurines'), {
      'gamma-gadget': {
        'info.md': '# Gamma\n\nA gadget.\n',
      },
    });

    const cfg2 = configFor(home2, share2, roots(share2));
    const { brain: brain2, puts: puts2 } = fakeBrain();
    const res2 = await runLoader({
      config: cfg2,
      hostname: 'test-host',
      isMounted: () => true,
      brain: brain2,
      now: new Date('2026-11-12T12:00:00Z'),
    });

    // Bot puts (non-figurines) should be identical
    const botPuts1 = puts1.filter((p) => !p.slug.includes('/figurines/'));
    const botPuts2 = puts2.filter((p) => !p.slug.includes('/figurines/'));
    expect(botPuts2.map((p) => ({ slug: p.slug, source: p.source, text: p.text })))
      .toEqual(botPuts1.map((p) => ({ slug: p.slug, source: p.source, text: p.text })));

    // With-figurines run has extra figurines puts
    const figPuts = puts2.filter((p) => p.slug.startsWith('account-a/figurines/'));
    expect(figPuts.length).toBeGreaterThan(0);

    // Exit codes match
    expect(res2.exitCode).toBe(res1.exitCode);
  });

  test('a figurines folder never changes how a directory named like a bot is handled', () => {
    const rootDir = temp('fig-diff-singular-');
    buildBots(rootDir, 'account-a');

    // A bot folder named 'figurine' (singular) — valid bot
    writeBot(join(rootDir, 'figurine'), 'account-a', 'figurine', goodFiles('figurine'));

    // Also add a real figurines folder
    writeFigurines(join(rootDir, 'figurines'), {
      'delta-doodad': {
        'readme.md': '# Delta\n\nA doodad.\n',
      },
    });

    const plan = planExportRoots(
      [{ account: 'account-a', path: rootDir, source: 'account-a', targetRoot: '/tmp/pages-a', ensureSource: false }],
      planOpts(),
    );
    const snap = snapshot(plan, rootDir);

    // The 'figurine' bot should be present as a bot (not filtered as figurines)
    const figBot = snap[0]!.bots.find((b) => (b.summary as any)?.id === 'account-a/figurine');
    expect(figBot).toBeDefined();
    expect(figBot!.pages.length).toBeGreaterThan(0);

    // The figurines folder should also be planned separately
    const figFolder = snap[0]!.bots.find((b) => (b.summary as any)?.id === 'account-a/figurines');
    expect(figFolder).toBeDefined();
  });
});
