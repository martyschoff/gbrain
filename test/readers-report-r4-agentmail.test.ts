import { describe, it, expect, beforeEach, afterEach } from 'bun:test';
import * as fs from 'node:fs';
import * as path from 'node:path';
import * as os from 'node:os';
import { loadAgentMailKey, KeyError, type KeyDeps } from '../scripts/readers-report/agentmail-key.ts';
import { AgentMailSender } from '../scripts/readers-report/agentmail-sender.ts';
import type { Message, Sender, SendResult } from '../scripts/readers-report/sender.ts';

describe('loadAgentMailKey – N3/N4 key file checks', () => {
  let tmpDir: string;

  beforeEach(() => {
    tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'agentmail-test-'));
  });

  afterEach(() => {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  });

  it('env var wins and skips file entirely', () => {
    const key = loadAgentMailKey('/nonexistent/path', {
      env: { AGENTMAIL_API_KEY: '  env-key-value  ' },
    });
    expect(key).toBe('env-key-value');
  });

  it('symlink detected via injected stat (isSymbolicLink true)', () => {
    const fakeKeyFile = path.join(tmpDir, 'fake-key');
    expect(() =>
      loadAgentMailKey(fakeKeyFile, {
        env: {},
        stat: () => ({ mode: 0o600, uid: process.getuid!(), isFile: () => true, isSymbolicLink: () => true }),
      }),
    ).toThrow(KeyError);

    try {
      loadAgentMailKey(fakeKeyFile, {
        env: {},
        stat: () => ({ mode: 0o600, uid: process.getuid!(), isFile: () => true, isSymbolicLink: () => true }),
      });
    } catch (e: unknown) {
      expect((e as Error).message).toBe('key file is a symlink');
    }
  });

  it('symlink detected on real filesystem', () => {
    const realFile = path.join(tmpDir, 'real-key');
    fs.writeFileSync(realFile, 'real-key-content', { mode: 0o600 });
    const linkPath = path.join(tmpDir, 'link-key');
    fs.symlinkSync(realFile, linkPath);

    try {
      loadAgentMailKey(linkPath, { env: {} });
      expect(true).toBe(false); // should not reach
    } catch (e: unknown) {
      expect(e).toBeInstanceOf(KeyError);
      expect((e as Error).message).toBe('key file is a symlink');
    }
  });

  it('ENOENT from stat -> key file missing', () => {
    const fakeKeyFile = path.join(tmpDir, 'nonexistent');
    try {
      loadAgentMailKey(fakeKeyFile, { env: {} });
      expect(true).toBe(false);
    } catch (e: unknown) {
      expect(e).toBeInstanceOf(KeyError);
      expect((e as Error).message).toBe('key file missing');
      expect((e as Error).message).not.toContain(fakeKeyFile);
    }
  });

  it('EACCES from stat -> key file unreadable', () => {
    const fakeKeyFile = path.join(tmpDir, 'restricted');
    const eaccesErr = Object.assign(new Error('EACCES: permission denied'), { code: 'EACCES' });
    expect(() =>
      loadAgentMailKey(fakeKeyFile, {
        env: {},
        stat: () => { throw eaccesErr; },
      }),
    ).toThrow('key file unreadable');
  });

  it('EPERM from stat -> key file unreadable', () => {
    const fakeKeyFile = path.join(tmpDir, 'restricted');
    const epermErr = Object.assign(new Error('EPERM: operation not permitted'), { code: 'EPERM' });
    expect(() =>
      loadAgentMailKey(fakeKeyFile, {
        env: {},
        stat: () => { throw epermErr; },
      }),
    ).toThrow('key file unreadable');
  });

  it('read error EACCES -> key file unreadable', () => {
    const fakeKeyFile = path.join(tmpDir, 'restricted');
    const eaccesErr = Object.assign(new Error('EACCES'), { code: 'EACCES' });
    expect(() =>
      loadAgentMailKey(fakeKeyFile, {
        env: {},
        stat: () => ({ mode: 0o600, uid: process.getuid!(), isFile: () => true, isSymbolicLink: () => false }),
        readFile: () => { throw eaccesErr; },
      }),
    ).toThrow('key file unreadable');
  });

  it('read error ENOENT -> key file missing', () => {
    const fakeKeyFile = path.join(tmpDir, 'vanishing');
    const enoentErr = Object.assign(new Error('ENOENT'), { code: 'ENOENT' });
    expect(() =>
      loadAgentMailKey(fakeKeyFile, {
        env: {},
        stat: () => ({ mode: 0o600, uid: process.getuid!(), isFile: () => true, isSymbolicLink: () => false }),
        readFile: () => { throw enoentErr; },
      }),
    ).toThrow('key file missing');
  });

  it('empty file after trim -> key file is empty', () => {
    const fakeKeyFile = path.join(tmpDir, 'empty-key');
    expect(() =>
      loadAgentMailKey(fakeKeyFile, {
        env: {},
        stat: () => ({ mode: 0o600, uid: process.getuid!(), isFile: () => true, isSymbolicLink: () => false }),
        readFile: () => '   \n  ',
      }),
    ).toThrow('key file is empty');
  });

  it('mode 0644 -> key file mode must be 0600', () => {
    const fakeKeyFile = path.join(tmpDir, 'bad-mode');
    try {
      loadAgentMailKey(fakeKeyFile, {
        env: {},
        stat: () => ({ mode: 0o644, uid: 0, isFile: () => true, isSymbolicLink: () => false }),
      });
      expect(true).toBe(false);
    } catch (e: unknown) {
      expect(e).toBeInstanceOf(KeyError);
      expect((e as Error).message).toBe('key file mode must be 0600');
    }
  });

  it('wrong uid -> key file owner mismatch', () => {
    const fakeKeyFile = path.join(tmpDir, 'wrong-owner');
    try {
      loadAgentMailKey(fakeKeyFile, {
        env: {},
        uid: 1000,
        stat: () => ({ mode: 0o600, uid: 9999, isFile: () => true, isSymbolicLink: () => false }),
      });
      expect(true).toBe(false);
    } catch (e: unknown) {
      expect(e).toBeInstanceOf(KeyError);
      expect((e as Error).message).toBe('key file owner mismatch');
    }
  });

  it('not a regular file -> key file is not a regular file', () => {
    const fakeKeyFile = path.join(tmpDir, 'dir-key');
    try {
      loadAgentMailKey(fakeKeyFile, {
        env: {},
        stat: () => ({ mode: 0o600, uid: process.getuid!(), isFile: () => false, isSymbolicLink: () => false }),
      });
      expect(true).toBe(false);
    } catch (e: unknown) {
      expect(e).toBeInstanceOf(KeyError);
      expect((e as Error).message).toBe('key file is not a regular file');
    }
  });

  it('error messages contain no path and no key value', () => {
    const secretKey = 'super-secret-api-key-12345';
    const fakeKeyFile = path.join(tmpDir, 'secret-path-key');

    // ENOENT
    try {
      loadAgentMailKey(fakeKeyFile, { env: {} });
    } catch (e: unknown) {
      expect((e as Error).message).not.toContain(fakeKeyFile);
      expect((e as Error).message).not.toContain(secretKey);
    }

    // mode mismatch
    try {
      loadAgentMailKey(fakeKeyFile, {
        env: {},
        stat: () => ({ mode: 0o644, uid: 0, isFile: () => true, isSymbolicLink: () => false }),
      });
    } catch (e: unknown) {
      expect((e as Error).message).not.toContain(fakeKeyFile);
      expect((e as Error).message).not.toContain(secretKey);
    }
  });
});

describe('N1: fallback log order in AgentMailSender', () => {
  let tmpDir: string;

  beforeEach(() => {
    tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'agentmail-sender-test-'));
  });

  afterEach(() => {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  });

  function makeMessage(): Message {
    return {
      from: 'sender@example.com',
      to: ['test@example.com'],
      subject: 'Test',
      text: 'hello',
      html: '<p>hello</p>',
      date: new Date('2024-01-15T12:00:00Z'),
    };
  }

  it('when fallback sender rejects, no stderr line contains "wrote fallback files" and error propagates', async () => {
    const callOrder: string[] = [];
    const stderrLines: string[] = [];

    const failingFallback: Sender = {
      async send(_message: Message): Promise<SendResult> {
        callOrder.push('fallback-send');
        throw new Error('fallback write failed');
      },
    };

    const sender = new AgentMailSender(
      {
        inboxId: 'test-inbox',
        keyFile: path.join(tmpDir, 'nonexistent-key'),
        fallbackOutDir: tmpDir,
      },
      {
        fallback: failingFallback,
        stderr: (line: string) => {
          stderrLines.push(line);
          callOrder.push('stderr');
        },
        keyDeps: { env: {} },
        fetchImpl: (async () => { throw new Error('network error'); }) as any,
      },
    );

    await expect(sender.send(makeMessage())).rejects.toThrow('fallback write failed');

    const wroteFallbackLines = stderrLines.filter((l) => l.includes('wrote fallback files'));
    expect(wroteFallbackLines.length).toBe(0);
  });

  it('when fallback sender succeeds, stderr line contains "wrote fallback files" and is produced after the write', async () => {
    const callOrder: string[] = [];
    const stderrLines: string[] = [];

    const successFallback: Sender = {
      async send(_message: Message): Promise<SendResult> {
        callOrder.push('fallback-send');
        return { kind: 'file-fallback', detail: 'wrote 3 fallback files', files: [] };
      },
    };

    const sender = new AgentMailSender(
      {
        inboxId: 'test-inbox',
        keyFile: path.join(tmpDir, 'nonexistent-key'),
        fallbackOutDir: tmpDir,
      },
      {
        fallback: successFallback,
        stderr: (line: string) => {
          stderrLines.push(line);
          callOrder.push('stderr');
        },
        keyDeps: { env: {} },
        fetchImpl: (async () => { throw new Error('network error'); }) as any,
      },
    );

    const result = await sender.send(makeMessage());
    expect(result.kind).toBe('file-fallback');

    const wroteFallbackLines = stderrLines.filter((l) => l.includes('wrote fallback files'));
    expect(wroteFallbackLines.length).toBeGreaterThan(0);

    // The fallback-send call must appear before the stderr line containing 'wrote fallback files'
    const fallbackIdx = callOrder.indexOf('fallback-send');
    const stderrIdx = callOrder.indexOf('stderr');
    expect(fallbackIdx).toBeLessThan(stderrIdx);
  });
});
