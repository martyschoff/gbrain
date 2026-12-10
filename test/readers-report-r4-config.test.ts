import { describe, test, expect } from 'bun:test';
import * as fs from 'node:fs';
import * as path from 'node:path';
import { parseConfig, ConfigError } from '../scripts/readers-report/config.ts';

const BASE_CONFIG = {
  gate_logs: ['/var/log/gate.log'],
  serve_rows: { file: '/var/log/serve.jsonl' },
  to: ['user@mail.test'],
  cc: [],
  from: 'sender@example.com',
  from_name: 'Test',
  sign_off: 'Bye',
  sender: { kind: 'file' as const, out_dir: './out' },
  host_label: 'test-host',
  display_names: {},
};

function agentmailConfig(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    ...BASE_CONFIG,
    sender: {
      kind: 'agentmail',
      inbox_id: 'inbox-123',
      key_file: '/x/y/agentmail.key',
      ...overrides,
    },
  };
}

describe('N5: key_file value validation', () => {
  test('accepts /x/y/agentmail.key', () => {
    const cfg = parseConfig(agentmailConfig({ key_file: '/x/y/agentmail.key' }), {});
    expect(cfg.sender.key_file).toBe('/x/y/agentmail.key');
  });

  test('accepts ~/.gbrain/serve/agentmail.key', () => {
    const cfg = parseConfig(agentmailConfig({ key_file: '~/.gbrain/serve/agentmail.key' }), { HOME: '/home/testuser' });
    expect(cfg.sender.key_file).toBe('/home/testuser/.gbrain/serve/agentmail.key');
  });

  test('rejects key-looking value starting with am_', () => {
    const secret = 'am_1234567890abcdefghijklmnopqrstuvwxyz';
    expect(() => parseConfig(agentmailConfig({ key_file: secret }), {})).toThrow(ConfigError);
    try {
      parseConfig(agentmailConfig({ key_file: secret }), {});
    } catch (e: unknown) {
      expect((e as Error).message).not.toContain(secret);
    }
  });

  test('rejects 40-char alnum string with no slash', () => {
    const secret = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789abcd';
    expect(secret.length).toBe(40);
    expect(() => parseConfig(agentmailConfig({ key_file: secret }), {})).toThrow(ConfigError);
    try {
      parseConfig(agentmailConfig({ key_file: secret }), {});
    } catch (e: unknown) {
      expect((e as Error).message).not.toContain(secret);
    }
  });

  test('rejects key-looking value via env GBRAIN_READERS_AGENTMAIL_KEY_FILE', () => {
    const secret = 'sk-1234567890abcdefghijklmnopqrstuvwxyz';
    expect(() => parseConfig(agentmailConfig({ key_file: '/x/y/agentmail.key' }), {
      GBRAIN_READERS_AGENTMAIL_KEY_FILE: secret,
    })).toThrow(ConfigError);
    try {
      parseConfig(agentmailConfig({ key_file: '/x/y/agentmail.key' }), {
        GBRAIN_READERS_AGENTMAIL_KEY_FILE: secret,
      });
    } catch (e: unknown) {
      expect((e as Error).message).not.toContain(secret);
    }
  });

  test('error message does not contain the value', () => {
    const secret = 'gbft_abcdefghijklmnopqrstuvwx';
    try {
      parseConfig(agentmailConfig({ key_file: secret }), {});
      expect(true).toBe(false); // should have thrown
    } catch (e: unknown) {
      expect(e).toBeInstanceOf(ConfigError);
      expect((e as Error).message).not.toContain(secret);
      expect((e as Error).message).toContain('sender.key_file must be a file path');
    }
  });
});

describe('N6: from_name with double quote', () => {
  test('rejects from_name containing a double quote', () => {
    const cfg = { ...BASE_CONFIG, from_name: 'Bad "Name"' };
    expect(() => parseConfig(cfg, {})).toThrow(ConfigError);
    try {
      parseConfig(cfg, {});
    } catch (e: unknown) {
      expect((e as Error).message).toBe('Invalid characters in field: from_name');
    }
  });

  test('rejects from_name with double quote via env', () => {
    expect(() => parseConfig(BASE_CONFIG, {
      GBRAIN_READERS_FROM_NAME: 'Bad "Name"',
    })).toThrow(ConfigError);
  });

  test('accepts from_name without double quote', () => {
    const cfg = { ...BASE_CONFIG, from_name: 'Good Name' };
    const result = parseConfig(cfg, {});
    expect(result.from_name).toBe('Good Name');
  });
});

describe('N2: default export window 14 days', () => {
  test('cli-serve-export.ts source contains let days = 14', () => {
    const src = fs.readFileSync(
      path.join(import.meta.dir, '..', 'scripts', 'readers-report', 'cli-serve-export.ts'),
      'utf-8',
    );
    expect(src).toContain('let days = 14');
  });
});

describe('N7: stale comment in render.ts', () => {
  test('render.ts does not contain // Unread pages', () => {
    const src = fs.readFileSync(
      path.join(import.meta.dir, '..', 'scripts', 'readers-report', 'render.ts'),
      'utf-8',
    );
    expect(src).not.toContain('// Unread pages');
  });
});
