import { describe, it, expect, beforeEach, afterEach } from 'bun:test';
import * as fs from 'node:fs';
import * as path from 'node:path';
import * as os from 'node:os';
import { loadAgentMailKey, KeyError } from '../scripts/readers-report/agentmail-key';
import { AgentMailSender, type AgentMailDeps } from '../scripts/readers-report/agentmail-sender';
import type { Message, SendResult, Sender } from '../scripts/readers-report/sender';

const FAKE_KEY = 'fake-key-ZZ-1234567890';
const FAKE_INBOX_ID = 'test-inbox-abc';
const FAKE_RECIPIENT = 'to-recipient@example.com';

function makeMessage(overrides?: Partial<Message>): Message {
  return {
    from: 'sender-inbox@example.com',
    to: [FAKE_RECIPIENT],
    subject: 'Test Subject',
    html: '<p>Hello</p>',
    text: 'Hello',
    date: new Date('2024-06-15T12:00:00Z'),
    ...overrides,
  };
}

describe('loadAgentMailKey', () => {
  let tmpDir: string;

  beforeEach(() => {
    tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'agentmail-key-test-'));
  });

  afterEach(() => {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  });

  it('env wins over file', () => {
    const keyFile = path.join(tmpDir, 'key');
    fs.writeFileSync(keyFile, 'file-key-value\n', { mode: 0o600 });

    const result = loadAgentMailKey(keyFile, {
      env: { AGENTMAIL_API_KEY: '  env-key-value  ' },
      uid: process.getuid?.() ?? 0,
    });
    expect(result).toBe('env-key-value');
  });

  it('file used when env absent', () => {
    const keyFile = path.join(tmpDir, 'key');
    fs.writeFileSync(keyFile, FAKE_KEY + '\n', { mode: 0o600 });

    const result = loadAgentMailKey(keyFile, {
      env: {},
      uid: process.getuid?.() ?? 0,
    });
    expect(result).toBe(FAKE_KEY);
  });

  it('file mode 0600 accepted', () => {
    const keyFile = path.join(tmpDir, 'key');
    fs.writeFileSync(keyFile, FAKE_KEY, { mode: 0o600 });

    const result = loadAgentMailKey(keyFile, {
      env: {},
      uid: process.getuid?.() ?? 0,
    });
    expect(result).toBe(FAKE_KEY);
  });

  it('file mode 0640 refused', () => {
    const keyFile = path.join(tmpDir, 'key');
    fs.writeFileSync(keyFile, FAKE_KEY, { mode: 0o640 });

    expect(() => loadAgentMailKey(keyFile, {
      env: {},
      uid: process.getuid?.() ?? 0,
    })).toThrow(KeyError);
  });

  it('file mode 0644 refused', () => {
    const keyFile = path.join(tmpDir, 'key');
    fs.writeFileSync(keyFile, FAKE_KEY, { mode: 0o644 });

    expect(() => loadAgentMailKey(keyFile, {
      env: {},
      uid: process.getuid?.() ?? 0,
    })).toThrow(KeyError);
  });

  it('file mode 0400 refused', () => {
    const keyFile = path.join(tmpDir, 'key');
    fs.writeFileSync(keyFile, FAKE_KEY, { mode: 0o400 });

    expect(() => loadAgentMailKey(keyFile, {
      env: {},
      uid: process.getuid?.() ?? 0,
    })).toThrow(KeyError);
  });

  it('wrong owner refused', () => {
    const keyFile = path.join(tmpDir, 'key');
    fs.writeFileSync(keyFile, FAKE_KEY, { mode: 0o600 });

    expect(() => loadAgentMailKey(keyFile, {
      env: {},
      uid: 99999,
    })).toThrow(KeyError);
  });

  it('missing file refused', () => {
    expect(() => loadAgentMailKey(path.join(tmpDir, 'nonexistent'), {
      env: {},
      uid: process.getuid?.() ?? 0,
    })).toThrow(KeyError);
  });

  it('directory refused', () => {
    const dirPath = path.join(tmpDir, 'subdir');
    fs.mkdirSync(dirPath, { mode: 0o600 });

    expect(() => loadAgentMailKey(dirPath, {
      env: {},
      uid: process.getuid?.() ?? 0,
    })).toThrow(KeyError);
  });

  it('empty file refused', () => {
    const keyFile = path.join(tmpDir, 'key');
    fs.writeFileSync(keyFile, '   \n  ', { mode: 0o600 });

    expect(() => loadAgentMailKey(keyFile, {
      env: {},
      uid: process.getuid?.() ?? 0,
    })).toThrow(KeyError);
  });

  it('error messages never contain the fake key', () => {
    // Simulate an underlying error that includes the key in its message
    const keyFile = path.join(tmpDir, 'key');
    fs.writeFileSync(keyFile, FAKE_KEY, { mode: 0o644 });

    try {
      loadAgentMailKey(keyFile, { env: {}, uid: process.getuid?.() ?? 0 });
      expect(true).toBe(false); // should not reach
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : String(err);
      expect(msg).not.toContain(FAKE_KEY);
    }
  });
});

describe('AgentMailSender', () => {
  let tmpDir: string;
  let fallbackDir: string;

  beforeEach(() => {
    tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'agentmail-sender-test-'));
    fallbackDir = fs.mkdtempSync(path.join(os.tmpdir(), 'agentmail-fallback-test-'));
  });

  afterEach(() => {
    fs.rmSync(tmpDir, { recursive: true, force: true });
    fs.rmSync(fallbackDir, { recursive: true, force: true });
  });

  function writeKeyFile(mode: number = 0o600): string {
    const keyFile = path.join(tmpDir, 'api-key');
    fs.writeFileSync(keyFile, FAKE_KEY, { mode });
    return keyFile;
  }

  it('successful send returns kind agentmail', async () => {
    const keyFile = writeKeyFile();
    const message = makeMessage();
    const stderrLines: string[] = [];

    let capturedUrl = '';
    let capturedMethod = '';
    let capturedHeaders: Record<string, string> = {};
    let capturedBody: Record<string, unknown> = {};

    const mockFetch: AgentMailDeps["fetchImpl"] = async (input, init) => {
      capturedUrl = typeof input === 'string' ? input : (input instanceof URL ? input.toString() : (input as any).url || '');
      capturedMethod = init?.method || '';
      capturedHeaders = (init?.headers || {}) as Record<string, string>;
      capturedBody = JSON.parse(init?.body as string);
      return new Response(JSON.stringify({ message_id: 'msg-123', thread_id: 'thr-456' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    };

    const sender = new AgentMailSender(
      { inboxId: FAKE_INBOX_ID, keyFile, fallbackOutDir: fallbackDir },
      {
        fetchImpl: mockFetch,
        keyDeps: { env: {} },
        stderr: (line) => stderrLines.push(line),
      }
    );

    const result = await sender.send(message);
    expect(result.kind).toBe('agentmail');
    expect(result.detail).toBe('sent');
    expect(result.files).toEqual([]);

    // Verify request details
    expect(capturedMethod).toBe('POST');
    expect(capturedUrl).toContain('/v0/inboxes/');
    expect(capturedUrl).toContain(encodeURIComponent(FAKE_INBOX_ID));
    expect(capturedUrl).toContain('/messages/send');
    expect(capturedHeaders['Authorization']).toBe(`Bearer ${FAKE_KEY}`);
    expect(capturedHeaders['Content-Type']).toBe('application/json');
    expect(capturedBody.to).toEqual([FAKE_RECIPIENT]);
    expect(capturedBody.subject).toBe('Test Subject');
    expect(capturedBody.text).toBe('Hello');
    expect(capturedBody.html).toBe('<p>Hello</p>');
    expect(capturedBody.cc).toBeUndefined();
  });

  it('cc included in body when non-empty', async () => {
    const keyFile = writeKeyFile();
    const message = makeMessage({ cc: ['cc-recipient@example.com'] });

    let capturedBody: Record<string, unknown> = {};

    const mockFetch: AgentMailDeps["fetchImpl"] = async (_input, init) => {
      capturedBody = JSON.parse(init?.body as string);
      return new Response(JSON.stringify({ message_id: 'msg-123', thread_id: 'thr-456' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    };

    const sender = new AgentMailSender(
      { inboxId: FAKE_INBOX_ID, keyFile, fallbackOutDir: fallbackDir },
      {
        fetchImpl: mockFetch,
        keyDeps: { env: {} },
        stderr: () => {},
      }
    );

    const result = await sender.send(message);
    expect(result.kind).toBe('agentmail');
    expect(capturedBody.cc).toEqual(['cc-recipient@example.com']);
  });

  it('401 failure triggers fallback', async () => {
    const keyFile = writeKeyFile();
    const message = makeMessage();
    const stderrLines: string[] = [];

    const mockFetch: AgentMailDeps["fetchImpl"] = async () => {
      return new Response('SENTINEL_BODY_401', { status: 401 });
    };

    const sender = new AgentMailSender(
      { inboxId: FAKE_INBOX_ID, keyFile, fallbackOutDir: fallbackDir },
      {
        fetchImpl: mockFetch,
        keyDeps: { env: {} },
        stderr: (line) => stderrLines.push(line),
      }
    );

    const result = await sender.send(message);
    expect(result.kind).toBe('file-fallback');
    expect(result.files.length).toBe(3);

    // Verify files exist with mode 0600
    for (const f of result.files) {
      const st = fs.statSync(f);
      expect(st.mode & 0o777).toBe(0o600);
    }

    // Verify stderr line
    expect(stderrLines.length).toBe(1);
    expect(stderrLines[0]).toContain('status=401');
    expect(stderrLines[0]).not.toContain(FAKE_KEY);
    expect(stderrLines[0]).not.toContain(FAKE_RECIPIENT);
    expect(stderrLines[0]).not.toContain('SENTINEL_BODY_401');
  });

  it('500 failure triggers fallback', async () => {
    const keyFile = writeKeyFile();
    const message = makeMessage();
    const stderrLines: string[] = [];

    const mockFetch: AgentMailDeps["fetchImpl"] = async () => {
      return new Response('SENTINEL_BODY_500', { status: 500 });
    };

    const sender = new AgentMailSender(
      { inboxId: FAKE_INBOX_ID, keyFile, fallbackOutDir: fallbackDir },
      {
        fetchImpl: mockFetch,
        keyDeps: { env: {} },
        stderr: (line) => stderrLines.push(line),
      }
    );

    const result = await sender.send(message);
    expect(result.kind).toBe('file-fallback');
    expect(result.files.length).toBe(3);
    expect(stderrLines[0]).toContain('status=500');
    expect(stderrLines[0]).not.toContain(FAKE_KEY);
    expect(stderrLines[0]).not.toContain('SENTINEL_BODY_500');
  });

  it('network error triggers fallback', async () => {
    const keyFile = writeKeyFile();
    const message = makeMessage();
    const stderrLines: string[] = [];

    const mockFetch: AgentMailDeps["fetchImpl"] = async () => {
      throw new TypeError('fetch failed');
    };

    const sender = new AgentMailSender(
      { inboxId: FAKE_INBOX_ID, keyFile, fallbackOutDir: fallbackDir },
      {
        fetchImpl: mockFetch,
        keyDeps: { env: {} },
        stderr: (line) => stderrLines.push(line),
      }
    );

    const result = await sender.send(message);
    expect(result.kind).toBe('file-fallback');
    expect(result.files.length).toBe(3);
    expect(stderrLines[0]).toContain('status=none');
    expect(stderrLines[0]).toContain('TypeError');
    expect(stderrLines[0]).not.toContain(FAKE_KEY);
    expect(stderrLines[0]).not.toContain(FAKE_RECIPIENT);
  });

  it('timeout triggers fallback', async () => {
    const keyFile = writeKeyFile();
    const message = makeMessage();
    const stderrLines: string[] = [];

    const mockFetch: AgentMailDeps["fetchImpl"] = async (_input, init) => {
      // Simulate abort by checking signal
      if (init?.signal?.aborted) {
        throw new DOMException('The operation was aborted.', 'AbortError');
      }
      // Wait until aborted
      return new Promise<Response>((_resolve, reject) => {
        if (init?.signal) {
          init.signal.addEventListener('abort', () => {
            reject(new DOMException('The operation was aborted.', 'AbortError'));
          });
        }
      });
    };

    const sender = new AgentMailSender(
      { inboxId: FAKE_INBOX_ID, keyFile, fallbackOutDir: fallbackDir },
      {
        fetchImpl: mockFetch,
        keyDeps: { env: {} },
        stderr: (line) => stderrLines.push(line),
        timeoutMs: 100,
      }
    );

    const result = await sender.send(message);
    expect(result.kind).toBe('file-fallback');
    expect(result.files.length).toBe(3);
    expect(stderrLines[0]).toContain('status=none');
    expect(stderrLines[0]).not.toContain(FAKE_KEY);
  });

  it('key loader error triggers fallback with stderr message', async () => {
    // Use a key file with wrong permissions
    const keyFile = path.join(tmpDir, 'bad-key');
    fs.writeFileSync(keyFile, FAKE_KEY, { mode: 0o644 });
    const message = makeMessage();
    const stderrLines: string[] = [];

    const sender = new AgentMailSender(
      { inboxId: FAKE_INBOX_ID, keyFile, fallbackOutDir: fallbackDir },
      {
        fetchImpl: async () => new Response('', { status: 200 }),
        keyDeps: { env: {}, uid: process.getuid?.() ?? 0 },
        stderr: (line) => stderrLines.push(line),
      }
    );

    const result = await sender.send(message);
    expect(result.kind).toBe('file-fallback');
    expect(result.files.length).toBe(3);
    expect(stderrLines[0]).toContain('key unavailable (key file mode must be 0600)');
    expect(stderrLines[0]).not.toContain(FAKE_KEY);
  });

  it('fallback files have correct extensions', async () => {
    const keyFile = writeKeyFile();
    const message = makeMessage();

    const mockFetch: AgentMailDeps["fetchImpl"] = async () => {
      return new Response('', { status: 500 });
    };

    const sender = new AgentMailSender(
      { inboxId: FAKE_INBOX_ID, keyFile, fallbackOutDir: fallbackDir },
      {
        fetchImpl: mockFetch,
        keyDeps: { env: {} },
        stderr: () => {},
      }
    );

    const result = await sender.send(message);
    expect(result.kind).toBe('file-fallback');
    expect(result.files.length).toBe(3);

    const extensions = result.files.map(f => path.extname(f));
    expect(extensions).toContain('.html');
    expect(extensions).toContain('.txt');
    expect(extensions).toContain('.eml');
  });
});
