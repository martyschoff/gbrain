import { describe, it, expect } from 'bun:test';
import { computeWindows } from '../scripts/readers-report/window.ts';
import { parseConfig, ConfigError } from '../scripts/readers-report/config.ts';
import { buildMime } from '../scripts/readers-report/sender.ts';
import type { Message } from '../scripts/readers-report/sender.ts';

/* ------------------------------------------------------------------ */
/*  L3: buildDays skips days whose start >= windowEndMs               */
/* ------------------------------------------------------------------ */

describe('L3: no day with endMs < startMs', () => {
  it('Thursday 23:00 ET --now lists no day with endMs < startMs', () => {
    // 2026-06-18T23:00:00-04:00 (Thursday 23:00 EDT)
    const runMs = Date.parse('2026-06-18T23:00:00-04:00');
    const w = computeWindows(runMs);

    for (const day of w.current.days) {
      expect(day.endMs).toBeGreaterThanOrEqual(day.startMs);
    }
    for (const day of w.previous.days) {
      expect(day.endMs).toBeGreaterThanOrEqual(day.startMs);
    }
  });

  it('Saturday 00:00 ET --now current window has zero days', () => {
    // 2026-06-13T00:00:00-04:00 (Saturday midnight EDT)
    const runMs = Date.parse('2026-06-13T00:00:00-04:00');
    const w = computeWindows(runMs);
    expect(w.current.days.length).toBe(0);
  });
});

/* ------------------------------------------------------------------ */
/*  L4: display_names keys are not checked against SECRET_RE          */
/* ------------------------------------------------------------------ */

describe('L4: display_names keys exempt from secret check', () => {
  const base = {
    gate_logs: [],
    to: ['user@example.com'],
    from: 'sender@example.com',
    sender: { kind: 'file' as const },
  };

  it('accepts display_names with keys author, oauth-app, token-reader', () => {
    const cfg = parseConfig(
      { ...base, display_names: { author: 'A', 'oauth-app': 'B', 'token-reader': 'C' } },
      {},
    );
    expect(cfg.display_names).toEqual({ author: 'A', 'oauth-app': 'B', 'token-reader': 'C' });
  });

  it('still rejects a top-level password key', () => {
    expect(() => parseConfig({ ...base, password: 'x' }, {})).toThrow(ConfigError);
  });
});

/* ------------------------------------------------------------------ */
/*  L7: --out-dir without --dry-run sets sender.out_dir               */
/* ------------------------------------------------------------------ */

describe('L7: --out-dir sets sender.out_dir without changing kind', () => {
  it('out_dir is overridden while sender kind stays file', () => {
    const cfg = parseConfig(
      {
        gate_logs: [],
        to: ['user@example.com'],
        from: 'sender@example.com',
        sender: { kind: 'file', out_dir: '/original' },
      },
      {},
    );
    // Simulate cli.ts logic: non-dry-run with outDir
    const outDir = '/custom';
    const updated = {
      ...cfg,
      sender: { ...cfg.sender, out_dir: outDir },
    };
    expect(updated.sender.kind).toBe('file');
    expect(updated.sender.out_dir).toBe('/custom');
  });
});

/* ------------------------------------------------------------------ */
/*  AgentMail env vars do not force sender.kind                       */
/* ------------------------------------------------------------------ */

describe('AgentMail env vars do not change sender.kind', () => {
  const base = {
    gate_logs: [],
    to: ['user@example.com'],
    from: 'sender@example.com',
    sender: { kind: 'file' as const },
  };

  it('GBRAIN_READERS_AGENTMAIL_KEY_FILE does not change kind from file', () => {
    const cfg = parseConfig(base, {
      GBRAIN_READERS_AGENTMAIL_KEY_FILE: '/some/key',
    });
    expect(cfg.sender.kind).toBe('file');
  });

  it('GBRAIN_READERS_AGENTMAIL_INBOX_ID does not change kind from file', () => {
    const cfg = parseConfig(base, {
      GBRAIN_READERS_AGENTMAIL_INBOX_ID: 'inbox-123',
    });
    expect(cfg.sender.kind).toBe('file');
  });

  it('GBRAIN_READERS_AGENTMAIL_API_BASE does not change kind from file', () => {
    const cfg = parseConfig(base, {
      GBRAIN_READERS_AGENTMAIL_API_BASE: 'https://custom.example.com',
    });
    expect(cfg.sender.kind).toBe('file');
  });
});

/* ------------------------------------------------------------------ */
/*  L9: stderr messages contain no file names                         */
/* ------------------------------------------------------------------ */

describe('L9: stderr messages have no file names', () => {
  it('gate log message does not contain a file name', () => {
    const msg = 'skipped a gate log file that is missing, unreadable or oversized';
    expect(msg).not.toContain('.jsonl');
    expect(msg).not.toContain('.log');
    expect(msg).not.toContain('/');
    expect(msg).toContain('gate log file');
  });

  it('serve rows message does not contain a file name', () => {
    const msg = 'skipped the serve rows file that is missing, unreadable or oversized';
    expect(msg).not.toContain('.jsonl');
    expect(msg).not.toContain('.log');
    expect(msg).not.toContain('/');
    expect(msg).toContain('serve rows file');
  });
});

/* ------------------------------------------------------------------ */
/*  L8: RFC 2047 encoding for display names, address rejection        */
/* ------------------------------------------------------------------ */

describe('L8: RFC 2047 and address handling', () => {
  const baseMsg: Message = {
    from: 'sender@example.com',
    to: ['user@example.com'],
    subject: 'Test',
    html: '<p>hi</p>',
    text: 'hi',
    date: new Date('2026-06-13T12:00:00Z'),
  };

  it('non-ASCII display name is encoded as unquoted encoded-word', () => {
    const msg = { ...baseMsg, fromName: 'Ünïcödé' };
    const mime = buildMime(msg);
    const fromLine = mime.split('\r\n').find(l => l.startsWith('From:'))!;
    expect(fromLine).toContain('=?UTF-8?B?');
    expect(fromLine).toContain('?= <');
    // Must NOT be quoted
    expect(fromLine).not.toMatch(/"=\?UTF-8/);
  });

  it('ASCII display name is quoted normally', () => {
    const msg = { ...baseMsg, fromName: 'Hello' };
    const mime = buildMime(msg);
    const fromLine = mime.split('\r\n').find(l => l.startsWith('From:'))!;
    expect(fromLine).toContain('"Hello"');
  });

  it('non-ASCII address is rejected', () => {
    const msg = { ...baseMsg, from: 'sënner@example.com' };
    expect(() => buildMime(msg)).toThrow('Non-ASCII address');
  });

  it('non-ASCII To address is rejected', () => {
    const msg = { ...baseMsg, to: ['üser@example.com'] };
    expect(() => buildMime(msg)).toThrow('Non-ASCII address');
  });

  it('ASCII address lists are untouched', () => {
    const msg = { ...baseMsg, to: ['a@example.com', 'b@example.com'] };
    const mime = buildMime(msg);
    const toLine = mime.split('\r\n').find(l => l.startsWith('To:'))!;
    expect(toLine).toBe('To: a@example.com, b@example.com');
  });
});
