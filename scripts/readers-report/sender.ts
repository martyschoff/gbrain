import * as fs from 'node:fs';
import * as path from 'node:path';
import * as crypto from 'node:crypto';
import { spawn } from 'node:child_process';

export interface Message {
  from: string;
  fromName?: string;
  to: string[];
  cc?: string[];
  subject: string;
  html: string;
  text: string;
  date: Date;
}

export interface SendResult {
  kind: string;
  detail: string;
  files: string[];
}

export interface Sender {
  send(message: Message): Promise<SendResult>;
}

export class SendError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'SendError';
  }
}

function base64Wrap(input: string): string {
  const buf = Buffer.from(input, 'utf-8');
  const b64 = buf.toString('base64');
  const lines: string[] = [];
  for (let i = 0; i < b64.length; i += 76) {
    lines.push(b64.slice(i, i + 76));
  }
  return lines.join('\r\n');
}

function encodeHeaderValue(value: string): string {
  // Reject CR/LF to prevent header injection
  if (/[\r\n]/.test(value)) {
    throw new Error('Header value contains CR or LF');
  }
  // eslint-disable-next-line no-control-regex
  if (/[^\x00-\x7F]/.test(value)) {
    const encoded = Buffer.from(value, 'utf-8').toString('base64');
    return `=?UTF-8?B?${encoded}?=`;
  }
  return value;
}

function encodeDisplayName(name: string): string {
  if (/[\r\n]/.test(name)) {
    throw new Error('Header value contains CR or LF');
  }
  // eslint-disable-next-line no-control-regex
  if (/[^\x00-\x7F]/.test(name)) {
    const encoded = Buffer.from(name, 'utf-8').toString('base64');
    return `=?UTF-8?B?${encoded}?=`;
  }
  return `"${name}"`;
}

function assertAsciiAddress(addr: string): void {
  if (/[\r\n]/.test(addr)) {
    throw new Error('Header value contains CR or LF');
  }
  // eslint-disable-next-line no-control-regex
  if (/[^\x00-\x7F]/.test(addr)) {
    throw new Error('Non-ASCII address is not allowed');
  }
}

function formatRFC2822Date(date: Date): string {
  // Format as RFC 2822 date
  const days = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
                  'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const d = date;
  const dayName = days[d.getUTCDay()];
  const day = d.getUTCDate().toString().padStart(2, '0');
  const monthName = months[d.getUTCMonth()];
  const year = d.getUTCFullYear();
  const hours = d.getUTCHours().toString().padStart(2, '0');
  const minutes = d.getUTCMinutes().toString().padStart(2, '0');
  const seconds = d.getUTCSeconds().toString().padStart(2, '0');
  return `${dayName}, ${day} ${monthName} ${year} ${hours}:${minutes}:${seconds} +0000`;
}

function computeMessageId(html: string, text: string, subject: string, from: string, to: string[]): string {
  const hash = crypto.createHash('sha256');
  hash.update(html);
  hash.update(text);
  hash.update(subject);
  hash.update(from);
  hash.update(to.join(','));
  const hex = hash.digest('hex').slice(0, 16);
  return `<${hex}@readers-report.invalid>`;
}

function computeBoundary(seed?: string): string {
  if (seed) {
    const hash = crypto.createHash('sha256');
    hash.update(seed);
    return hash.digest('hex').slice(0, 24);
  }
  return crypto.randomBytes(12).toString('hex');
}

export function buildMime(message: Message, boundarySeed?: string): string {
  const { from, fromName, to, cc, subject, html, text, date } = message;

  // Validate headers for injection
  assertAsciiAddress(from);
  for (const addr of to) assertAsciiAddress(addr);
  if (cc) { for (const addr of cc) assertAsciiAddress(addr); }

  const safeFrom = encodeHeaderValue(from);
  const safeTo = encodeHeaderValue(to.join(', '));
  const safeSubject = encodeHeaderValue(subject);

  let safeFromHeader: string;
  if (fromName) {
    if (/[\r\n"]/.test(fromName)) {
      throw new Error('Header value contains CR, LF, or double-quote');
    }
    safeFromHeader = `${encodeDisplayName(fromName)} <${safeFrom}>`;
  } else {
    safeFromHeader = safeFrom;
  }

  const messageId = computeMessageId(html, text, subject, from, to);
  const boundary = computeBoundary(boundarySeed);
  const dateStr = formatRFC2822Date(date);

  const headers: string[] = [
    `From: ${safeFromHeader}`,
    `To: ${safeTo}`,
  ];

  if (cc && cc.length > 0) {
    const safeCc = encodeHeaderValue(cc.join(', '));
    headers.push(`Cc: ${safeCc}`);
  }

  headers.push(
    `Subject: ${safeSubject}`,
    `Date: ${dateStr}`,
    `Message-ID: ${messageId}`,
    `MIME-Version: 1.0`,
    `Content-Type: multipart/alternative; boundary="${boundary}"`,
  );

  const headerBlock = headers.join('\r\n');

  const textPart = [
    `Content-Type: text/plain; charset=UTF-8`,
    `Content-Transfer-Encoding: base64`,
    ``,
    base64Wrap(text),
  ].join('\r\n');

  const htmlPart = [
    `Content-Type: text/html; charset=UTF-8`,
    `Content-Transfer-Encoding: base64`,
    ``,
    base64Wrap(html),
  ].join('\r\n');

  const body = [
    `--${boundary}`,
    textPart,
    `--${boundary}`,
    htmlPart,
    `--${boundary}--`,
  ].join('\r\n');

  return headerBlock + '\r\n\r\n' + body;
}

function formatDateForFilename(date: Date): string {
  // Format as YYYY-MM-DD in America/New_York
  const formatter = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'America/New_York',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  });
  return formatter.format(date);
}

class FileSender implements Sender {
  private outDir: string;

  constructor(config: { out_dir?: string }) {
    this.outDir = config.out_dir || './out';
  }

  async send(message: Message): Promise<SendResult> {
    const mimeContent = buildMime(message);
    const dateStr = formatDateForFilename(message.date);
    const baseName = `gbrain-readers-${dateStr}`;

    const htmlPath = path.join(this.outDir, `${baseName}.html`);
    const txtPath = path.join(this.outDir, `${baseName}.txt`);
    const emlPath = path.join(this.outDir, `${baseName}.eml`);

    // Ensure directory exists with mode 0700
    fs.mkdirSync(this.outDir, { recursive: true, mode: 0o700 });

    // Write atomically: write to temp then rename
    const writeAtomic = (targetPath: string, content: string) => {
      const tmpPath = targetPath + '.tmp.' + crypto.randomBytes(4).toString('hex');
      fs.writeFileSync(tmpPath, content, { mode: 0o600 });
      fs.renameSync(tmpPath, targetPath);
    };

    writeAtomic(htmlPath, message.html);
    writeAtomic(txtPath, message.text);
    writeAtomic(emlPath, mimeContent);

    return {
      kind: 'file',
      detail: 'wrote 3 files',
      files: [htmlPath, txtPath, emlPath],
    };
  }
}

class CommandSender implements Sender {
  private command: string[];
  private spawnFn: typeof spawn;

  constructor(
    config: { command?: string[] },
    deps?: { spawn?: typeof spawn; now?: () => Date }
  ) {
    if (!config.command || !Array.isArray(config.command) || config.command.length === 0) {
      throw new SendError('sender.command must be a non-empty array');
    }
    this.command = config.command;
    this.spawnFn = deps?.spawn || spawn;
  }

  async send(message: Message): Promise<SendResult> {
    const mimeContent = buildMime(message);

    return new Promise<SendResult>((resolve, reject) => {
      const child = this.spawnFn(this.command[0], this.command.slice(1), {
        shell: false,
        stdio: ['pipe', 'pipe', 'pipe'],
      });

      let stderr = '';
      let timedOut = false;
      let settled = false;

      const timeout = setTimeout(() => {
        timedOut = true;
        child.kill('SIGKILL');
      }, 60000);

      child.stdout?.resume();

      child.stderr?.on('data', (data: Buffer) => {
        stderr += data.toString();
      });

      child.on('error', (err: Error) => {
        if (settled) return;
        settled = true;
        clearTimeout(timeout);
        reject(new SendError(`Command spawn failed: ${err.message}`));
      });

      child.on('close', (code: number | null) => {
        if (settled) return;
        settled = true;
        clearTimeout(timeout);

        if (timedOut) {
          reject(new SendError('Command timed out after 60s'));
          return;
        }

        if (code !== 0) {
          // Remove recipient addresses from stderr
          let cleanStderr = stderr.slice(0, 200);
          for (const addr of message.to) {
            cleanStderr = cleanStderr.split(addr).join('[redacted]');
          }
          reject(new SendError(`Command exited with code ${code}: ${cleanStderr}`));
          return;
        }

        resolve({
          kind: 'command',
          detail: 'command completed successfully',
          files: [],
        });
      });

      // Attach error listener on stdin BEFORE writing to ignore EPIPE
      child.stdin?.on('error', () => {});
      child.stdin?.end(mimeContent);
    });
  }
}

export function createSender(
  config: { kind: string; out_dir?: string; command?: string[] },
  deps?: { spawn?: typeof spawn; now?: () => Date }
): Sender {
  switch (config.kind) {
    case 'file':
      return new FileSender(config);
    case 'command':
      return new CommandSender(config, deps);
    default:
      throw new Error(`Unknown sender kind: ${config.kind}`);
  }
}
