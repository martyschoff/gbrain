import { describe, it, expect, beforeEach, afterEach } from 'bun:test';
import * as fs from 'node:fs';
import * as path from 'node:path';
import * as os from 'node:os';
import { parseConfig, ConfigError } from '../scripts/readers-report/config';
import { loadAgentMailKey, KeyError } from '../scripts/readers-report/agentmail-key';

describe('R6: FIFO non-blocking open, key file size limits, and token-shaped path segments', () => {
  let tmpDir: string;

  beforeEach(() => {
    tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'readers-report-r6-'));
  });

  afterEach(() => {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  });

  const baseConfig = {
    gate_logs: ['/var/log/test.log'],
    to: ['user@mail.test'],
    from: 'sender@example.com',
    from_name: 'Test',
    sign_off: 'Best',
    sender: { kind: 'agentmail', inbox_id: 'test-inbox' },
    host_label: 'test',
    display_names: {},
  };

  // --- Fix 1: FIFO must not hang ---

  it('FIFO is rejected as not a regular file (subprocess with timeout)', () => {
    const fifoPath = path.join(tmpDir, 'fifo-key');

    // Create the FIFO via mkfifo; skip if unavailable (e.g. Windows)
    try {
      Bun.spawnSync(['mkfifo', '-m', '600', fifoPath]);
    } catch {
      // mkfifo not available on this platform - skip
      return;
    }

    const modulePath = path.resolve(import.meta.dir, '../scripts/readers-report/agentmail-key.ts');
    const code = `
      import { loadAgentMailKey } from '${modulePath}';
      try {
        loadAgentMailKey('${fifoPath}', { env: {} });
      } catch (e) {
        console.log(e.message);
      }
    `;

    const result = Bun.spawnSync(['bun', '-e', code], { timeout: 5000 });

    // Assert the subprocess did not time out or get killed by signal
    expect(result.exitedDueToTimeout ?? false).toBe(false);
    expect(result.signalCode ?? null).toBeNull();

    // Assert stdout contains the expected error message
    const stdout = result.stdout.toString();
    expect(stdout).toContain('key file is not a regular file');
  });

  it('key file larger than 65536 bytes is rejected with key file unreadable', () => {
    const bigFile = path.join(tmpDir, 'big-key');
    // Create a file of 65537 bytes (one byte over the limit)
    const buf = Buffer.alloc(65537, 'A');
    fs.writeFileSync(bigFile, buf, { mode: 0o600 });

    try {
      loadAgentMailKey(bigFile, { env: {} });
      expect(true).toBe(false); // should not reach here
    } catch (e: unknown) {
      expect(e).toBeInstanceOf(KeyError);
      expect((e as Error).message).toBe('key file unreadable');
    }
  });

  it('65536-byte key file loads successfully', () => {
    const exactFile = path.join(tmpDir, 'exact-key');
    // Create a file of exactly 65536 bytes
    const buf = Buffer.alloc(65536, 'A');
    fs.writeFileSync(exactFile, buf, { mode: 0o600 });

    const result = loadAgentMailKey(exactFile, { env: {} });
    expect(result.length).toBeGreaterThan(0);
    // The trimmed content should be the full buffer of 'A' characters
    expect(result.trim().length).toBe(65536);
  });

  // --- Fix 2(a): token-shaped prefix segments ---

  it('accepts path segments with am_ or gbft_ prefix but fewer than 16 trailing chars', () => {
    // /etc/am_config.yaml - "am_" + short suffix, no dot in segment -> accepted
    const config = { ...baseConfig, sender: { kind: 'agentmail' as const, inbox_id: 'test-inbox', key_file: '/etc/am_config.yaml' } };
    const result = parseConfig(config, {});
    expect(result.sender.key_file).toBeDefined();

    // /etc/am_settings/key - "am_" + short suffix -> accepted
    const config2 = { ...baseConfig, sender: { kind: 'agentmail' as const, inbox_id: 'test-inbox', key_file: '/etc/am_settings/key' } };
    const result2 = parseConfig(config2, {});
    expect(result2.sender.key_file).toBeDefined();

    // /srv/sk-learn/model.key - "sk-" + short suffix -> accepted
    const config3 = { ...baseConfig, sender: { kind: 'agentmail' as const, inbox_id: 'test-inbox', key_file: '/srv/sk-learn/model.key' } };
    const result3 = parseConfig(config3, {});
    expect(result3.sender.key_file).toBeDefined();

    // /data/gbft_notes/key - "gbft_" + short suffix -> accepted
    const config4 = { ...baseConfig, sender: { kind: 'agentmail' as const, inbox_id: 'test-inbox', key_file: '/data/gbft_notes/key' } };
    const result4 = parseConfig(config4, {});
    expect(result4.sender.key_file).toBeDefined();

    // /etc/am_x/key - "am_" + very short suffix -> accepted
    const config5 = { ...baseConfig, sender: { kind: 'agentmail' as const, inbox_id: 'test-inbox', key_file: '/etc/am_x/key' } };
    const result5 = parseConfig(config5, {});
    expect(result5.sender.key_file).toBeDefined();
  });

  it('rejects path segments with am_ or gbft_ prefix and 16+ trailing chars without dot', () => {
    // /etc/am_<20 chars> -> rejected
    const tokenSeg = 'am_' + 'a'.repeat(20);
    const config = { ...baseConfig, sender: { kind: 'agentmail' as const, inbox_id: 'test-inbox', key_file: `/etc/${tokenSeg}` } };
    try {
      parseConfig(config, {});
      expect(true).toBe(false); // should not reach
    } catch (e: unknown) {
      expect(e).toBeInstanceOf(ConfigError);
      expect((e as Error).message).toBe('sender.key_file must be a file path');
      expect((e as Error).message).not.toContain(tokenSeg);
    }

    // /etc/keys/am_<30 chars> -> rejected
    const tokenSeg2 = 'am_' + 'b'.repeat(30);
    const config2 = { ...baseConfig, sender: { kind: 'agentmail' as const, inbox_id: 'test-inbox', key_file: `/etc/keys/${tokenSeg2}` } };
    try {
      parseConfig(config2, {});
      expect(true).toBe(false);
    } catch (e: unknown) {
      expect(e).toBeInstanceOf(ConfigError);
      expect((e as Error).message).toBe('sender.key_file must be a file path');
      expect((e as Error).message).not.toContain(tokenSeg2);
    }

    // ~/sk-<30 chars>/k -> rejected
    const tokenSeg3 = 'sk-' + 'c'.repeat(30);
    const config3 = { ...baseConfig, sender: { kind: 'agentmail' as const, inbox_id: 'test-inbox', key_file: `~/${tokenSeg3}/k` } };
    try {
      parseConfig(config3, {});
      expect(true).toBe(false);
    } catch (e: unknown) {
      expect(e).toBeInstanceOf(ConfigError);
      expect((e as Error).message).toBe('sender.key_file must be a file path');
      expect((e as Error).message).not.toContain(tokenSeg3);
    }

    // ./x/gbft_<30 chars> -> rejected
    const tokenSeg4 = 'gbft_' + 'd'.repeat(30);
    const config4 = { ...baseConfig, sender: { kind: 'agentmail' as const, inbox_id: 'test-inbox', key_file: `./x/${tokenSeg4}` } };
    try {
      parseConfig(config4, {});
      expect(true).toBe(false);
    } catch (e: unknown) {
      expect(e).toBeInstanceOf(ConfigError);
      expect((e as Error).message).toBe('sender.key_file must be a file path');
      expect((e as Error).message).not.toContain(tokenSeg4);
    }
  });

  // --- Fix 2(b): long-segment UUID and pure-hex exemptions ---

  it('accepts UUID-shaped segment of 36+ chars with letters and digits', () => {
    const uuid = '550e8400-e29b-41d4-a716-446655440000';
    const config = { ...baseConfig, sender: { kind: 'agentmail' as const, inbox_id: 'test-inbox', key_file: `/data/${uuid}/key` } };
    const result = parseConfig(config, {});
    expect(result.sender.key_file).toBeDefined();
  });

  it('accepts pure-hex segment of 32+ chars', () => {
    const hexSeg = '0123456789abcdef0123456789abcdef';
    const config = { ...baseConfig, sender: { kind: 'agentmail' as const, inbox_id: 'test-inbox', key_file: `/data/${hexSeg}/key` } };
    const result = parseConfig(config, {});
    expect(result.sender.key_file).toBeDefined();
  });

  it('rejects long alphanumeric segment with letters outside a-f and digits', () => {
    // /home/user/a1b2c3d4e5f6g7h8i9j0k1l2m3n4o5p6/ - has letters g-z, not pure hex
    const badSeg = 'a1b2c3d4e5f6g7h8i9j0k1l2m3n4o5p6';
    const config = { ...baseConfig, sender: { kind: 'agentmail' as const, inbox_id: 'test-inbox', key_file: `/home/user/${badSeg}/` } };
    try {
      parseConfig(config, {});
      expect(true).toBe(false);
    } catch (e: unknown) {
      expect(e).toBeInstanceOf(ConfigError);
      expect((e as Error).message).toBe('sender.key_file must be a file path');
      expect((e as Error).message).not.toContain(badSeg);
    }

    // xyz/ + 42 alphanumerics with digits -> rejected
    const badSeg2 = 'xyz' + 'a'.repeat(10) + 'b'.repeat(10) + 'c'.repeat(10) + 'd'.repeat(10) + 'e'.repeat(10) + 'f'.repeat(10) + 'g'.repeat(2);
    // That's 3+42 = 45 chars, has letters and digits... let me make a proper one
    const badSeg3 = 'a'.repeat(20) + 'b'.repeat(20) + 'c'.repeat(2);
    // 42 alphanumerics with both letters and digits
    const mixedSeg = 'ab12cd34ef56gh78ij90klmnopqrstuvwxyzab12';
    // That's 42 chars, has letters (a-z) and digits (0-9), not UUID, not pure hex
    const config2 = { ...baseConfig, sender: { kind: 'agentmail' as const, inbox_id: 'test-inbox', key_file: `/xyz/${mixedSeg}` } };
    try {
      parseConfig(config2, {});
      expect(true).toBe(false);
    } catch (e: unknown) {
      expect(e).toBeInstanceOf(ConfigError);
      expect((e as Error).message).toBe('sender.key_file must be a file path');
      expect((e as Error).message).not.toContain(mixedSeg);
    }
  });

  // --- Fix 2(c): base64-like segment with + or = ---

  it('rejects segment of 32+ chars containing + or =', () => {
    const b64Seg = 'a'.repeat(15) + '+' + 'b'.repeat(15) + '=';
    // 32 chars, contains + and =, matches [A-Za-z0-9_\-+/=]{32,}
    const config = { ...baseConfig, sender: { kind: 'agentmail' as const, inbox_id: 'test-inbox', key_file: `/data/${b64Seg}` } };
    try {
      parseConfig(config, {});
      expect(true).toBe(false);
    } catch (e: unknown) {
      expect(e).toBeInstanceOf(ConfigError);
      expect((e as Error).message).toBe('sender.key_file must be a file path');
      expect((e as Error).message).not.toContain(b64Seg);
    }

    // Another variant with just '='
    const b64Seg2 = 'c'.repeat(15) + '=' + 'd'.repeat(17);
    // 32 chars, contains =
    const config2 = { ...baseConfig, sender: { kind: 'agentmail' as const, inbox_id: 'test-inbox', key_file: `/data/${b64Seg2}` } };
    try {
      parseConfig(config2, {});
      expect(true).toBe(false);
    } catch (e: unknown) {
      expect(e).toBeInstanceOf(ConfigError);
      expect((e as Error).message).toBe('sender.key_file must be a file path');
      expect((e as Error).message).not.toContain(b64Seg2);
    }
  });

  it('accepts existing paths that were previously accepted', () => {
    // ~/keys/am.key -> accepted (am_ prefix but only 3 trailing chars, no dot)
    const config1 = { ...baseConfig, sender: { kind: 'agentmail' as const, inbox_id: 'test-inbox', key_file: '~/keys/am.key' } };
    const result1 = parseConfig(config1, {});
    expect(result1.sender.key_file).toBeDefined();

    // ~/.gbrain/serve/agentmail.key -> accepted
    const config2 = { ...baseConfig, sender: { kind: 'agentmail' as const, inbox_id: 'test-inbox', key_file: '~/.gbrain/serve/agentmail.key' } };
    const result2 = parseConfig(config2, {});
    expect(result2.sender.key_file).toBeDefined();

    // /etc/x/am.key -> accepted (am_ prefix but only 3 trailing chars)
    const config3 = { ...baseConfig, sender: { kind: 'agentmail' as const, inbox_id: 'test-inbox', key_file: '/etc/x/am.key' } };
    const result3 = parseConfig(config3, {});
    expect(result3.sender.key_file).toBeDefined();

    // ./am.key -> accepted (am_ prefix but only 3 trailing chars)
    const config4 = { ...baseConfig, sender: { kind: 'agentmail' as const, inbox_id: 'test-inbox', key_file: './am.key' } };
    const result4 = parseConfig(config4, {});
    expect(result4.sender.key_file).toBeDefined();

    // /home/user/some-very-long-directory-name-without-digits/key -> accepted (no digits)
    const config5 = { ...baseConfig, sender: { kind: 'agentmail' as const, inbox_id: 'test-inbox', key_file: '/home/user/some-very-long-directory-name-without-digits/key' } };
    const result5 = parseConfig(config5, {});
    expect(result5.sender.key_file).toBeDefined();

    // ~/.config/gbrain/agentmail-key-file-readers-report.txt -> accepted
    const config6 = { ...baseConfig, sender: { kind: 'agentmail' as const, inbox_id: 'test-inbox', key_file: '~/.config/gbrain/agentmail-key-file-readers-report.txt' } };
    const result6 = parseConfig(config6, {});
    expect(result6.sender.key_file).toBeDefined();
  });
});
