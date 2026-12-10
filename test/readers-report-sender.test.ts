import { describe, test, expect, beforeEach, afterEach } from 'bun:test';
import * as fs from 'node:fs';
import * as path from 'node:path';
import * as os from 'node:os';
import { buildMime, createSender, SendError, type Message } from '../scripts/readers-report/sender';

describe('sender', () => {
  let tmpDir: string;

  beforeEach(() => {
    tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'gbrain-sender-test-'));
  });

  afterEach(() => {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  });

  function makeMessage(overrides?: Partial<Message>): Message {
    return {
      from: 'sender@example.com',
      to: ['recipient@example.com'],
      subject: 'Weekly Report',
      html: '<h1>Hello</h1><p>World</p>',
      text: 'Hello\nWorld',
      date: new Date('2024-01-15T12:00:00Z'),
      ...overrides,
    };
  }

  describe('buildMime', () => {
    test('has CRLF line endings', () => {
      const msg = makeMessage();
      const mime = buildMime(msg);
      expect(mime).toContain('\r\n');
      // Should not have bare LF (not preceded by CR)
      const bareLF = mime.match(/(?<!\r)\n/g);
      expect(bareLF).toBeNull();
    });

    test('has both text and html parts', () => {
      const msg = makeMessage();
      const mime = buildMime(msg);
      expect(mime).toContain('text/plain');
      expect(mime).toContain('text/html');
    });

    test('decodes back to original html and text', () => {
      const msg = makeMessage();
      const mime = buildMime(msg);
      // Extract base64 parts and decode
      const lines = mime.split('\r\n');
      const parts: string[] = [];
      let currentPart: string[] = [];
      let inBody = false;
      let contentType = '';

      for (const line of lines) {
        if (line.startsWith('Content-Type: text/')) {
          contentType = line;
          inBody = true;
          currentPart = [];
        } else if (line.startsWith('--') && inBody && currentPart.length > 0) {
          parts.push(currentPart.join(''));
          currentPart = [];
          inBody = false;
        } else if (inBody && line !== '' && !line.startsWith('Content-Transfer-Encoding:')) {
          currentPart.push(line);
        }
      }
      if (currentPart.length > 0) parts.push(currentPart.join(''));

      // Find text and html parts
      expect(parts.length).toBeGreaterThanOrEqual(2);

      // Decode base64 parts
      const decoded = parts.map(p => Buffer.from(p, 'base64').toString('utf-8'));
      expect(decoded).toContainEqual(msg.text);
      expect(decoded).toContainEqual(msg.html);
    });

    test('encoded subject for en dash', () => {
      const msg = makeMessage({ subject: 'Weekly Report \u2013 Summary' });
      const mime = buildMime(msg);
      expect(mime).toContain('=?UTF-8?B?');
      expect(mime).toContain('?=');
      // The raw en dash should not appear in headers
      const headerSection = mime.split('\r\n\r\n')[0];
      expect(headerSection).not.toContain('\u2013');
    });

    test('header injection throws', () => {
      const msg = makeMessage({ subject: 'Test\r\nBcc: evil@attacker.com' });
      expect(() => buildMime(msg)).toThrow();
    });

    test('header injection via from throws', () => {
      const msg = makeMessage({ from: 'test\r\nX-Injected: yes' });
      expect(() => buildMime(msg)).toThrow();
    });

    test('deterministic with a seed', () => {
      const msg = makeMessage();
      const mime1 = buildMime(msg, 'my-seed');
      const mime2 = buildMime(msg, 'my-seed');
      expect(mime1).toBe(mime2);
    });

    test('different seeds produce different boundaries', () => {
      const msg = makeMessage();
      const mime1 = buildMime(msg, 'seed-a');
      const mime2 = buildMime(msg, 'seed-b');
      expect(mime1).not.toBe(mime2);
    });
  });

  describe('FileSender', () => {
    test('writes three files with mode 0600', async () => {
      const outDir = path.join(tmpDir, 'output');
      const sender = createSender({ kind: 'file', out_dir: outDir });
      const msg = makeMessage();
      const result = await sender.send(msg);

      expect(result.kind).toBe('file');
      expect(result.detail).toBe('wrote 3 files');
      expect(result.files.length).toBe(3);

      for (const f of result.files) {
        expect(fs.existsSync(f)).toBe(true);
        const stat = fs.statSync(f);
        // mode 0600
        expect(stat.mode & 0o777).toBe(0o600);
      }
    });

    test('html content equals input', async () => {
      const outDir = path.join(tmpDir, 'output2');
      const sender = createSender({ kind: 'file', out_dir: outDir });
      const msg = makeMessage({ html: '<p>Test content</p>' });
      const result = await sender.send(msg);

      const htmlFile = result.files.find(f => f.endsWith('.html'))!;
      const content = fs.readFileSync(htmlFile, 'utf-8');
      expect(content).toBe(msg.html);
    });

    test('running twice overwrites without error', async () => {
      const outDir = path.join(tmpDir, 'output3');
      const sender = createSender({ kind: 'file', out_dir: outDir });
      const msg = makeMessage();

      const result1 = await sender.send(msg);
      const result2 = await sender.send(msg);

      expect(result1.files.length).toBe(3);
      expect(result2.files.length).toBe(3);
      // Same paths
      expect(result1.files).toEqual(result2.files);
    });

    test('creates out_dir with mode 0700', async () => {
      const outDir = path.join(tmpDir, 'newdir', 'sub');
      const sender = createSender({ kind: 'file', out_dir: outDir });
      const msg = makeMessage();
      await sender.send(msg);

      const stat = fs.statSync(outDir);
      expect(stat.mode & 0o777).toBe(0o700);
    });
  });

  describe('CommandSender', () => {
    test('MIME message reaches stdin', async () => {
      const outFile = path.join(tmpDir, 'received.eml');
      const scriptPath = path.join(tmpDir, 'capture.sh');
      fs.writeFileSync(scriptPath, `#!/bin/sh\ncat > "${outFile}"\n`, { mode: 0o755 });

      const sender = createSender({
        kind: 'command',
        command: ['/bin/sh', scriptPath],
      });
      const msg = makeMessage();
      const result = await sender.send(msg);

      expect(result.kind).toBe('command');
      expect(fs.existsSync(outFile)).toBe(true);
      const received = fs.readFileSync(outFile, 'utf-8');
      expect(received).toContain('From:');
      expect(received).toContain('Subject:');
    });

    test('command exiting 1 throws SendError with the code', async () => {
      const sender = createSender({
        kind: 'command',
        command: ['/bin/sh', '-c', 'exit 1'],
      });
      const msg = makeMessage();

      try {
        await sender.send(msg);
        expect(true).toBe(false); // should not reach
      } catch (e: any) {
        expect(e).toBeInstanceOf(SendError);
        expect(e.message).toContain('1');
      }
    });

    test('command that does not exist throws SendError', async () => {
      const sender = createSender({
        kind: 'command',
        command: ['/nonexistent/command/xyz123'],
      });
      const msg = makeMessage();

      try {
        await sender.send(msg);
        expect(true).toBe(false);
      } catch (e: any) {
        expect(e).toBeInstanceOf(SendError);
      }
    });

    test('error text never contains a recipient address', async () => {
      const sender = createSender({
        kind: 'command',
        command: ['/bin/sh', '-c', 'echo "failed for recipient@example.com" >&2; exit 1'],
      });
      const msg = makeMessage({ to: ['recipient@example.com'] });

      try {
        await sender.send(msg);
        expect(true).toBe(false);
      } catch (e: any) {
        expect(e).toBeInstanceOf(SendError);
        expect(e.message).not.toContain('recipient@example.com');
      }
    });
  });

  describe('createSender', () => {
    test('unknown kind throws', () => {
      expect(() => createSender({ kind: 'unknown' } as any)).toThrow();
    });
  });
});
