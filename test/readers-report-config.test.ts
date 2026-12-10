import { describe, test, expect, beforeEach, afterEach } from 'bun:test';
import * as fs from 'node:fs';
import * as path from 'node:path';
import * as os from 'node:os';
import { loadConfig, parseConfig, ConfigError } from '../scripts/readers-report/config';

describe('config', () => {
  let tmpDir: string;

  beforeEach(() => {
    tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'gbrain-config-test-'));
  });

  afterEach(() => {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  });

  test('valid minimal config', () => {
    const raw = {
      gate_logs: ['/var/log/gate1.log'],
      serve_rows: { file: '/var/log/serve.jsonl' },
      recipients: ['user@example.com'],
      from: 'noreply@example.com',
      sender: { kind: 'file', out_dir: './out' },
      host_label: 'Test Host',
      display_names: { 'client1': 'Client One' },
    };
    const env = { HOME: '/home/test' };
    const config = parseConfig(raw, env);
    expect(config.gate_logs).toEqual(['/var/log/gate1.log']);
    expect(config.recipients).toEqual(['user@example.com']);
    expect(config.from).toBe('noreply@example.com');
    expect(config.sender.kind).toBe('file');
    expect(config.host_label).toBe('Test Host');
    expect(config.display_names).toEqual({ 'client1': 'Client One' });
  });

  test('env overrides win over file', () => {
    const raw = {
      gate_logs: [],
      recipients: ['old@example.com'],
      from: 'old@example.com',
      sender: { kind: 'file' },
      host_label: '',
      display_names: {},
    };
    const env = {
      GBRAIN_READERS_RECIPIENTS: 'new@mail.test,another@mail.test',
      GBRAIN_READERS_FROM: 'newfrom@example.com',
      GBRAIN_READERS_SENDER: 'command',
      GBRAIN_READERS_SENDER_COMMAND: '["sendmail","-t"]',
      GBRAIN_READERS_OUT_DIR: '/custom/out',
    };
    const config = parseConfig(raw, env);
    expect(config.recipients).toEqual(['new@mail.test', 'another@mail.test']);
    expect(config.from).toBe('newfrom@example.com');
    expect(config.sender.kind).toBe('command');
    expect(config.sender.command).toEqual(['sendmail', '-t']);
    expect(config.sender.out_dir).toBe('/custom/out');
  });

  test('secret-like key rejected at depth 2', () => {
    const raw = {
      gate_logs: [],
      recipients: ['user@example.com'],
      from: 'from@example.com',
      sender: { kind: 'file', nested: { api_key: 'sk-12345' } },
      host_label: '',
      display_names: {},
    };
    expect(() => parseConfig(raw, {})).toThrow(ConfigError);
    try {
      parseConfig(raw, {});
    } catch (e: any) {
      expect(e.message).toContain('api_key');
      expect(e.message).not.toContain('sk-12345');
    }
  });

  test('secret-like key rejected: password', () => {
    const raw = {
      gate_logs: [],
      recipients: ['user@example.com'],
      from: 'from@example.com',
      sender: { kind: 'file', password: 'hunter2' },
      host_label: '',
      display_names: {},
    };
    expect(() => parseConfig(raw, {})).toThrow(ConfigError);
    try {
      parseConfig(raw, {});
    } catch (e: any) {
      expect(e.message).toContain('password');
      expect(e.message).not.toContain('hunter2');
    }
  });

  test('secret-like key rejected: token', () => {
    const raw = {
      gate_logs: [],
      recipients: ['user@example.com'],
      from: 'from@example.com',
      sender: { kind: 'file', deep: { nested: { token: 'abc' } } },
      host_label: '',
      display_names: {},
    };
    expect(() => parseConfig(raw, {})).toThrow(ConfigError);
  });

  test('bad recipients rejected', () => {
    const raw = {
      gate_logs: [],
      recipients: ['not-an-email'],
      from: 'from@example.com',
      sender: { kind: 'file' },
      host_label: '',
      display_names: {},
    };
    expect(() => parseConfig(raw, {})).toThrow(ConfigError);
  });

  test('> 5 recipients rejected', () => {
    const raw = {
      gate_logs: [],
      recipients: ['a@b.com', 'c@d.com', 'e@f.com', 'g@h.com', 'i@j.com', 'k@l.com'],
      from: 'from@example.com',
      sender: { kind: 'file' },
      host_label: '',
      display_names: {},
    };
    expect(() => parseConfig(raw, {})).toThrow(ConfigError);
  });

  test('placeholder recipients refused for kind command', () => {
    const raw = {
      gate_logs: [],
      recipients: ['user@example.com'],
      from: 'from@example.com',
      sender: { kind: 'command', command: ['sendmail', '-t'] },
      host_label: '',
      display_names: {},
    };
    // example.com is a placeholder domain, should be refused for command sender
    expect(() => parseConfig(raw, {})).toThrow(ConfigError);
  });

  test('placeholder recipients accepted for kind file', () => {
    const raw = {
      gate_logs: [],
      recipients: ['user@example.com'],
      from: 'from@example.com',
      sender: { kind: 'file' },
      host_label: '',
      display_names: {},
    };
    const config = parseConfig(raw, {});
    expect(config.recipients).toEqual(['user@example.com']);
  });

  test('.invalid recipients refused for command sender', () => {
    const raw = {
      gate_logs: [],
      recipients: ['user@foo.invalid'],
      from: 'from@example.com',
      sender: { kind: 'command', command: ['sendmail', '-t'] },
      host_label: '',
      display_names: {},
    };
    expect(() => parseConfig(raw, {})).toThrow(ConfigError);
  });

  test('command must be an argv array', () => {
    const raw = {
      gate_logs: [],
      recipients: ['real@domain.com'],
      from: 'from@example.com',
      sender: { kind: 'command', command: 'sendmail -t' },
      host_label: '',
      display_names: {},
    };
    expect(() => parseConfig(raw, {})).toThrow(ConfigError);
  });

  test('exactly one of serve_rows.file/command', () => {
    const raw = {
      gate_logs: [],
      recipients: ['user@example.com'],
      from: 'from@example.com',
      sender: { kind: 'file' },
      host_label: '',
      display_names: {},
      serve_rows: { file: '/a.jsonl', command: ['cat', '/b.jsonl'] },
    };
    expect(() => parseConfig(raw, {})).toThrow(ConfigError);
  });

  test('serve_rows absent is ok', () => {
    const raw = {
      gate_logs: [],
      recipients: ['user@example.com'],
      from: 'from@example.com',
      sender: { kind: 'file' },
      host_label: '',
      display_names: {},
    };
    const config = parseConfig(raw, {});
    expect(config.serve_rows).toEqual({});
  });

  test('~/ expansion with HOME', () => {
    const raw = {
      gate_logs: ['~/logs/gate.log'],
      recipients: ['user@example.com'],
      from: 'from@example.com',
      sender: { kind: 'file', out_dir: '~/output' },
      host_label: '',
      display_names: {},
      serve_rows: { file: '~/data/rows.jsonl' },
    };
    const env = { HOME: '/home/myuser' };
    const config = parseConfig(raw, env);
    expect(config.gate_logs[0]).toBe(path.join('/home/myuser', 'logs/gate.log'));
    expect(config.sender.out_dir).toBe(path.join('/home/myuser', 'output'));
    expect(config.serve_rows.file).toBe(path.join('/home/myuser', 'data/rows.jsonl'));
  });

  test('~/ not expanded when HOME not set', () => {
    const raw = {
      gate_logs: ['~/logs/gate.log'],
      recipients: ['user@example.com'],
      from: 'from@example.com',
      sender: { kind: 'file' },
      host_label: '',
      display_names: {},
    };
    const config = parseConfig(raw, {});
    expect(config.gate_logs[0]).toBe('~/logs/gate.log');
  });

  test('loadConfig reads from file', () => {
    const configPath = path.join(tmpDir, 'config.json');
    const raw = {
      gate_logs: ['/var/log/gate.log'],
      recipients: ['user@example.com'],
      from: 'from@example.com',
      sender: { kind: 'file' },
      host_label: 'Test',
      display_names: {},
    };
    fs.writeFileSync(configPath, JSON.stringify(raw));
    const config = loadConfig(configPath, {});
    expect(config.recipients).toEqual(['user@example.com']);
  });

  test('loadConfig throws on invalid JSON', () => {
    const configPath = path.join(tmpDir, 'config.json');
    fs.writeFileSync(configPath, 'not json{{{');
    expect(() => loadConfig(configPath, {})).toThrow(ConfigError);
  });
});
