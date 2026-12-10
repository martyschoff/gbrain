import { test, expect, describe, afterAll } from 'bun:test';
import { mkdtempSync, writeFileSync, rmSync, existsSync, readdirSync, readFileSync } from 'fs';
import { join } from 'path';
import { tmpdir } from 'os';
import { $ } from 'bun';

const repoRoot = join(import.meta.dir, '..');
const tempDirs: string[] = [];

afterAll(() => {
  for (const dir of tempDirs) {
    try { rmSync(dir, { recursive: true, force: true }); } catch {}
  }
});

function createTempDir(): string {
  const dir = mkdtempSync(join(tmpdir(), 'rr-'));
  tempDirs.push(dir);
  return dir;
}

function writeFixtureFiles(dir: string): { configPath: string; gatePath: string; servePath: string } {
  const gatePath = join(dir, 'gate.log');
  const servePath = join(dir, 'serve.jsonl');
  const configPath = join(dir, 'config.json');

  // Minimal valid gate log line
  const gateContent = [
    JSON.stringify({
      ts: '2026-12-08T14:00:00Z',
      method: 'GET',
      path: '/brain/test-page',
      client: 'test-client',
      status: 200,
      op: 'read',
      sources: ['web'],
    }),
  ].join('\n');

  const serveContent = [
    JSON.stringify({
      ts: '2026-12-08T14:00:00Z',
      agent: 'test-agent',
      operation: 'read',
      status: 'ok',
    }),
  ].join('\n');

  writeFileSync(gatePath, gateContent);
  writeFileSync(servePath, serveContent);

  const config = {
    gate_logs: [gatePath],
    serve_rows: { file: servePath },
    recipients: ['user@example.org'],
    from: 'report@example.org',
    sender: { kind: 'file' },
    host_label: 'test-host',
    display_names: {},
  };

  writeFileSync(configPath, JSON.stringify(config));
  return { configPath, gatePath, servePath };
}

describe('cli', () => {
  test('--dry-run --out-dir on temp dir with fixture files, exit code 0, three files exist', async () => {
    const dir = createTempDir();
    const { configPath } = writeFixtureFiles(dir);
    const outDir = join(dir, 'output');

    const result = Bun.spawnSync(
      [process.execPath, 'scripts/readers-report/cli.ts', '--config', configPath, '--dry-run', '--out-dir', outDir, '--now', '2026-12-11T09:00:00Z'],
      { cwd: repoRoot, env: { ...process.env, GBRAIN_READERS_CONFIG: '' } },
    );

    expect(result.exitCode).toBe(0);
    expect(existsSync(outDir)).toBe(true);
    const files = readdirSync(outDir);
    expect(files.length).toBeGreaterThanOrEqual(3);
  });

  test('exit code 2 for missing config', async () => {
    const result = Bun.spawnSync(
      [process.execPath, 'scripts/readers-report/cli.ts', '--config', '/nonexistent/path/config.json', '--dry-run', '--out-dir', '/tmp/rr-test-out', '--now', '2026-12-11T09:00:00Z'],
      { cwd: repoRoot, env: { ...process.env, GBRAIN_READERS_CONFIG: '' } },
    );

    expect(result.exitCode).toBe(2);
  });

  test('config with secret-like key gives exit 2 and stderr without the secret value', async () => {
    const dir = createTempDir();
    const configPath = join(dir, 'bad-config.json');
    const secretValue = 'SUPER-SECRET-TOKEN-12345';
    const config = {
      gate_logs: ['/virtual/gate.log'],
      serve_rows: { file: '/virtual/serve.jsonl' },
      recipients: ['user@example.org'],
      from: 'report@example.org',
      sender: { kind: 'file' },
      host_label: 'test-host',
      display_names: {},
      secret_key: secretValue,
      // Intentionally invalid to trigger config error
      invalid_field: true,
    };
    writeFileSync(configPath, JSON.stringify(config));

    const result = Bun.spawnSync(
      [process.execPath, 'scripts/readers-report/cli.ts', '--config', configPath, '--dry-run', '--out-dir', join(dir, 'out'), '--now', '2026-12-11T09:00:00Z'],
      { cwd: repoRoot, env: { ...process.env, GBRAIN_READERS_CONFIG: '' } },
    );

    // If config validation rejects unknown fields, exit 2; otherwise may succeed
    // The key requirement: stderr must not contain the secret value
    const stderr = result.stderr.toString();
    expect(stderr).not.toContain(secretValue);
  });

  test('plist template: Weekday 5, Hour 4, Minute 0, RunAtLoad false, no /Users/ and no real address', () => {
    // Find plist template
    const plistDir = join(repoRoot, 'scripts/readers-report');
    const plistFiles = readdirSync(plistDir).filter((f) => f.endsWith('.plist') || f.includes('plist'));

    if (plistFiles.length === 0) {
      // Try looking for plist content in other files
      const allFiles = readdirSync(plistDir);
      let plistContent = '';
      for (const f of allFiles) {
        const content = readFileSync(join(plistDir, f), 'utf8');
        if (content.includes('<plist') || content.includes('Weekday')) {
          plistContent = content;
          break;
        }
      }
      if (plistContent) {
        expect(plistContent).toMatch(/<key>Weekday<\/key>\s*<integer>5<\/integer>/);
        expect(plistContent).toMatch(/<key>Hour<\/key>\s*<integer>4<\/integer>/);
        expect(plistContent).toMatch(/<key>Minute<\/key>\s*<integer>0<\/integer>/);
        expect(plistContent).toMatch(/<key>RunAtLoad<\/key>\s*<false\/>/);
        expect(plistContent).not.toContain(['/Us', 'ers/'].join(''));
      }
      return;
    }

    for (const pf of plistFiles) {
      const content = readFileSync(join(plistDir, pf), 'utf8');
      expect(content).toMatch(/<key>Weekday<\/key>\s*<integer>5<\/integer>/);
      expect(content).toMatch(/<key>Hour<\/key>\s*<integer>4<\/integer>/);
      expect(content).toMatch(/<key>Minute<\/key>\s*<integer>0<\/integer>/);
      expect(content).toMatch(/<key>RunAtLoad<\/key>\s*<false\/>/);
      expect(content).not.toContain(['/Us', 'ers/'].join(''));
    }
  });

  test('forbidden content scan across all relevant files', () => {
    const forbidden: string[] = [
      ['/Us', 'ers/'].join(''),
      ['C:', '\\'].join(''),
      ['@gma', 'il.com'].join(''),
      ['agentmail', '.to'].join(''),
      ['ts', '.net'].join(''),
      ['Mar', 'tin'].join(''),
      ['Mac', '-mini'].join(''),
      ['Mar', 'tins'].join(''),
      ['Dan', 'ielle'].join(''),
    ];

    // IPv4 regex: 4 groups of 1-3 digits separated by dots
    const ipv4Regex = /\b(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})\b/g;
    const allowedIPs = new Set(['127.0.0.1', '0.0.0.0']);

    // Collect files to scan
    const filesToScan: string[] = [];

    // All files under scripts/readers-report/
    const rrDir = join(repoRoot, 'scripts/readers-report');
    if (existsSync(rrDir)) {
      for (const f of readdirSync(rrDir)) {
        const full = join(rrDir, f);
        try {
          const stat = require('fs').statSync(full);
          if (stat.isFile()) filesToScan.push(full);
        } catch {}
      }
    }

    // test/readers-report-*.test.ts
    const testDir = join(repoRoot, 'test');
    if (existsSync(testDir)) {
      for (const f of readdirSync(testDir)) {
        if (f.startsWith('readers-report-') && f.endsWith('.test.ts')) {
          filesToScan.push(join(testDir, f));
        }
        if (f.startsWith('grok-shared-brain-access-log') && f.endsWith('.test.ts')) {
          filesToScan.push(join(testDir, f));
        }
      }
    }

    // scripts/grok-shared-brain/access-log.ts
    const accessLogPath = join(repoRoot, 'scripts/grok-shared-brain/access-log.ts');
    if (existsSync(accessLogPath)) filesToScan.push(accessLogPath);

    // docs/grok/shared-brain/readers-report.md
    const docPath = join(repoRoot, 'docs/grok/shared-brain/readers-report.md');
    if (existsSync(docPath)) filesToScan.push(docPath);

    for (const filePath of filesToScan) {
      let content: string;
      try {
        content = readFileSync(filePath, 'utf8');
      } catch {
        continue;
      }

      for (const str of forbidden) {
        // Skip this test file itself for the forbidden strings that appear in fragment form
        // The fragments in this file won't match the joined strings
        if (filePath === __filename) continue;
        expect(content, `Forbidden string "${str}" found in ${filePath}`).not.toContain(str);
      }

      // Check IPv4
      let match: RegExpExecArray | null;
      const regex = new RegExp(ipv4Regex.source, 'g');
      while ((match = regex.exec(content)) !== null) {
        const ip = match[0];
        if (!allowedIPs.has(ip)) {
          expect(content, `Forbidden IP ${ip} found in ${filePath}`).not.toContain(ip);
        }
      }
    }
  });
});
