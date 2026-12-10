import { describe, it, expect } from 'bun:test';
import { parseConfig, ConfigError } from '../scripts/readers-report/config';
import { buildMime, Message } from '../scripts/readers-report/sender';

function baseRaw(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    gate_logs: ['/var/log/gate.log'],
    serve_rows: { file: '/var/data/rows.csv' },
    to: ['to-recipient@example.com'],
    cc: [],
    from: 'sender-inbox@example.com',
    ...overrides,
  };
}

describe('config to/cc parsing', () => {
  it('parses to and cc from config object', () => {
    const raw = baseRaw({
      to: ['to-recipient@example.com'],
      cc: ['cc-recipient@example.com'],
    });
    const cfg = parseConfig(raw, {});
    expect(cfg.to).toEqual(['to-recipient@example.com']);
    expect(cfg.cc).toEqual(['cc-recipient@example.com']);
  });

  it('legacy recipients maps to to', () => {
    const raw = baseRaw();
    delete raw.to;
    raw.recipients = ['to-recipient@example.com'];
    const cfg = parseConfig(raw, {});
    expect(cfg.to).toEqual(['to-recipient@example.com']);
  });

  it('env GBRAIN_READERS_TO overrides to', () => {
    const raw = baseRaw({ to: ['to-recipient@example.com'] });
    const cfg = parseConfig(raw, { GBRAIN_READERS_TO: 'env-to@example.com' });
    expect(cfg.to).toEqual(['env-to@example.com']);
  });

  it('env GBRAIN_READERS_CC overrides cc', () => {
    const raw = baseRaw({ cc: [] });
    const cfg = parseConfig(raw, { GBRAIN_READERS_CC: 'env-cc@example.com' });
    expect(cfg.cc).toEqual(['env-cc@example.com']);
  });

  it('env GBRAIN_READERS_RECIPIENTS overrides to (legacy)', () => {
    const raw = baseRaw({ to: ['to-recipient@example.com'] });
    const cfg = parseConfig(raw, { GBRAIN_READERS_RECIPIENTS: 'legacy@example.com' });
    expect(cfg.to).toEqual(['legacy@example.com']);
  });

  it('rejects empty to', () => {
    const raw = baseRaw({ to: [] });
    expect(() => parseConfig(raw, {})).toThrow(ConfigError);
  });

  it('rejects to+cc > 5', () => {
    const raw = baseRaw({
      to: ['a@example.com', 'b@example.com', 'c@example.com'],
      cc: ['d@example.com', 'e@example.com', 'f@example.com'],
    });
    expect(() => parseConfig(raw, {})).toThrow(ConfigError);
  });

  it('allows to+cc = 5', () => {
    const raw = baseRaw({
      to: ['a@example.com', 'b@example.com'],
      cc: ['c@example.com', 'd@example.com', 'e@example.com'],
    });
    const cfg = parseConfig(raw, {});
    expect(cfg.to.length + cfg.cc.length).toBe(5);
  });
});

describe('placeholder recipients', () => {
  it('refuses placeholder in cc for agentmail kind', () => {
    const raw = baseRaw({
      to: ['real@mail.test'],
      cc: ['placeholder@example.com'],
      sender: { kind: 'agentmail', inbox_id: 'my-inbox' },
    });
    expect(() => parseConfig(raw, {})).toThrow(ConfigError);
  });

  it('refuses placeholder in to for agentmail kind', () => {
    const raw = baseRaw({
      to: ['placeholder@example.com'],
      cc: [],
      sender: { kind: 'agentmail', inbox_id: 'my-inbox' },
    });
    expect(() => parseConfig(raw, {})).toThrow(ConfigError);
  });

  it('refuses placeholder in cc for command kind', () => {
    const raw = baseRaw({
      to: ['real@mail.test'],
      cc: ['placeholder@example.com'],
      sender: { kind: 'command', command: ['cat'] },
    });
    expect(() => parseConfig(raw, {})).toThrow(ConfigError);
  });

  it('accepts placeholder for file kind', () => {
    const raw = baseRaw({
      to: ['placeholder@example.com'],
      cc: [],
      sender: { kind: 'file' },
    });
    const cfg = parseConfig(raw, {});
    expect(cfg.to).toEqual(['placeholder@example.com']);
  });
});

describe('agentmail sender', () => {
  it('requires inbox_id', () => {
    const raw = baseRaw({
      to: ['real@mail.test'],
      sender: { kind: 'agentmail' },
    });
    expect(() => parseConfig(raw, {})).toThrow(ConfigError);
  });

  it('rejects empty inbox_id', () => {
    const raw = baseRaw({
      to: ['real@mail.test'],
      sender: { kind: 'agentmail', inbox_id: '' },
    });
    expect(() => parseConfig(raw, {})).toThrow(ConfigError);
  });

  it('key_file default and tilde expansion', () => {
    const raw = baseRaw({
      to: ['real@mail.test'],
      sender: { kind: 'agentmail', inbox_id: 'my-inbox' },
    });
    const cfg = parseConfig(raw, { HOME: '/home/testuser' });
    expect(cfg.sender.key_file).toBe('/home/testuser/.gbrain/serve/agentmail.key');
  });

  it('custom key_file is expanded', () => {
    const raw = baseRaw({
      to: ['real@mail.test'],
      sender: { kind: 'agentmail', inbox_id: 'my-inbox', key_file: '~/custom/key.pem' },
    });
    const cfg = parseConfig(raw, { HOME: '/home/testuser' });
    expect(cfg.sender.key_file).toBe('/home/testuser/custom/key.pem');
  });

  it('env GBRAIN_READERS_AGENTMAIL_INBOX_ID sets kind to agentmail', () => {
    const raw = baseRaw({ to: ['real@mail.test'] });
    const cfg = parseConfig(raw, {
      GBRAIN_READERS_AGENTMAIL_INBOX_ID: 'env-inbox',
      GBRAIN_READERS_SENDER: 'agentmail',
    });
    expect(cfg.sender.kind).toBe('agentmail');
    expect(cfg.sender.inbox_id).toBe('env-inbox');
  });

  it('env GBRAIN_READERS_AGENTMAIL_API_BASE overrides api_base', () => {
    const raw = baseRaw({
      to: ['real@mail.test'],
      sender: { kind: 'agentmail', inbox_id: 'my-inbox' },
    });
    const cfg = parseConfig(raw, {
      GBRAIN_READERS_AGENTMAIL_API_BASE: 'http://127.0.0.1:8080',
    });
    expect(cfg.sender.api_base).toBe('http://127.0.0.1:8080');
  });

  it('rejects non-https api_base (non 127.0.0.1)', () => {
    const raw = baseRaw({
      to: ['real@mail.test'],
      sender: { kind: 'agentmail', inbox_id: 'my-inbox', api_base: 'http://evil.example.com' },
    });
    expect(() => parseConfig(raw, {})).toThrow(ConfigError);
  });
});

describe('from_name and sign_off', () => {
  it('parses from_name and sign_off', () => {
    const raw = baseRaw({ from_name: 'Sender Name', sign_off: '-- End' });
    const cfg = parseConfig(raw, {});
    expect(cfg.from_name).toBe('Sender Name');
    expect(cfg.sign_off).toBe('-- End');
  });

  it('defaults from_name and sign_off to empty string', () => {
    const raw = baseRaw();
    const cfg = parseConfig(raw, {});
    expect(cfg.from_name).toBe('');
    expect(cfg.sign_off).toBe('');
  });

  it('rejects from_name with newline', () => {
    const raw = baseRaw({ from_name: 'bad\r\nname' });
    expect(() => parseConfig(raw, {})).toThrow(ConfigError);
  });

  it('rejects sign_off with control chars', () => {
    const raw = baseRaw({ sign_off: 'bad\x00sign' });
    expect(() => parseConfig(raw, {})).toThrow(ConfigError);
  });

  it('env GBRAIN_READERS_FROM_NAME overrides', () => {
    const raw = baseRaw();
    const cfg = parseConfig(raw, { GBRAIN_READERS_FROM_NAME: 'Env Name' });
    expect(cfg.from_name).toBe('Env Name');
  });

  it('env GBRAIN_READERS_SIGN_OFF overrides', () => {
    const raw = baseRaw();
    const cfg = parseConfig(raw, { GBRAIN_READERS_SIGN_OFF: 'Env Sign' });
    expect(cfg.sign_off).toBe('Env Sign');
  });
});

describe('secret-key rule', () => {
  it('rejects a password key', () => {
    const raw = baseRaw({ password: 'secret123' });
    expect(() => parseConfig(raw, {})).toThrow(ConfigError);
  });

  it('accepts key_file (not rejected by SECRET_RE)', () => {
    const raw = baseRaw({
      to: ['real@mail.test'],
      sender: { kind: 'agentmail', inbox_id: 'my-inbox', key_file: '/path/to/key' },
    });
    const cfg = parseConfig(raw, { HOME: '/home/testuser' });
    expect(cfg.sender.key_file).toBe('/path/to/key');
  });
});

describe('MIME buildMime', () => {
  const baseMsg: Message = {
    from: 'sender-inbox@example.com',
    to: ['to-recipient@example.com'],
    subject: 'Test Subject',
    html: '<p>Hello</p>',
    text: 'Hello',
    date: new Date('2024-01-15T10:30:00Z'),
  };

  it('Cc header present only when cc given', () => {
    const msg: Message = { ...baseMsg, cc: ['cc-recipient@example.com'] };
    const mime = buildMime(msg, 'seed1');
    expect(mime).toContain('Cc: cc-recipient@example.com');
  });

  it('no Cc header when cc is empty', () => {
    const mime = buildMime(baseMsg, 'seed1');
    expect(mime).not.toContain('Cc:');
  });

  it('no Cc header when cc is undefined', () => {
    const mime = buildMime(baseMsg, 'seed1');
    expect(mime).not.toContain('Cc:');
  });

  it('From with display name', () => {
    const msg: Message = { ...baseMsg, fromName: 'Display Name' };
    const mime = buildMime(msg, 'seed1');
    expect(mime).toContain('From: "Display Name" <sender-inbox@example.com>');
  });

  it('From without display name is plain address', () => {
    const mime = buildMime(baseMsg, 'seed1');
    expect(mime).toContain('From: sender-inbox@example.com');
  });

  it('rejects header injection via fromName with CR/LF', () => {
    const msg: Message = { ...baseMsg, fromName: 'bad\r\nname' };
    expect(() => buildMime(msg, 'seed1')).toThrow();
  });

  it('rejects header injection via fromName with double quote', () => {
    const msg: Message = { ...baseMsg, fromName: 'bad"name' };
    expect(() => buildMime(msg, 'seed1')).toThrow();
  });
});
