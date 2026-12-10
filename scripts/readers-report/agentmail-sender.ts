import * as path from 'node:path';
import * as fs from 'node:fs';
import * as crypto from 'node:crypto';
import type { Message, SendResult, Sender } from './sender.ts';
import { buildMime } from './sender.ts';
import { loadAgentMailKey, KeyError, type KeyDeps } from './agentmail-key.ts';

export interface AgentMailOptions {
  inboxId: string;
  apiBase?: string;
  keyFile: string;
  fallbackOutDir: string;
}

export interface AgentMailDeps {
  fetchImpl?: (input: string | URL | Request, init?: RequestInit) => Promise<Response>;
  keyDeps?: KeyDeps;
  stderr?: (line: string) => void;
  fallback?: Sender;
  timeoutMs?: number;
}

const DEFAULT_API_BASE = ['https://api.agentmail', '.to'].join('');
const DEFAULT_TIMEOUT_MS = 30_000;

class FileSenderFallback implements Sender {
  private outDir: string;

  constructor(outDir: string) {
    this.outDir = outDir;
  }

  async send(message: Message): Promise<SendResult> {
    const mimeContent = buildMime(message);
    const dateStr = formatDateForFilename(message.date);
    const baseName = `gbrain-readers-${dateStr}`;

    const htmlPath = path.join(this.outDir, `${baseName}.html`);
    const txtPath = path.join(this.outDir, `${baseName}.txt`);
    const emlPath = path.join(this.outDir, `${baseName}.eml`);

    fs.mkdirSync(this.outDir, { recursive: true, mode: 0o700 });

    const writeAtomic = (targetPath: string, content: string) => {
      const tmpPath = targetPath + '.tmp.' + crypto.randomBytes(4).toString('hex');
      fs.writeFileSync(tmpPath, content, { mode: 0o600 });
      fs.renameSync(tmpPath, targetPath);
    };

    writeAtomic(htmlPath, message.html);
    writeAtomic(txtPath, message.text);
    writeAtomic(emlPath, mimeContent);

    return {
      kind: 'file-fallback',
      detail: 'wrote 3 fallback files',
      files: [htmlPath, txtPath, emlPath],
    };
  }
}

function formatDateForFilename(date: Date): string {
  const formatter = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'America/New_York',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  });
  return formatter.format(date);
}

export class AgentMailSender implements Sender {
  private options: AgentMailOptions;
  private deps: AgentMailDeps;
  private fallbackSender: Sender;

  constructor(options: AgentMailOptions, deps?: AgentMailDeps) {
    this.options = options;
    this.deps = deps ?? {};
    this.fallbackSender = this.deps.fallback ?? new FileSenderFallback(this.options.fallbackOutDir);
  }

  async send(message: Message): Promise<SendResult> {
    let apiKey: string;
    try {
      apiKey = loadAgentMailKey(this.options.keyFile, this.deps.keyDeps ?? { env: process.env });
    } catch (err: unknown) {
      const reason = err instanceof KeyError ? err.message : 'unknown';
      const stderrFn = this.deps.stderr ?? ((line: string) => process.stderr.write(line + '\n'));
      try {
        const result = await this.fallbackSender.send(message);
        stderrFn(`readers-report: agentmail send failed: key unavailable (${reason}); wrote fallback files`);
        return result;
      } catch (fallbackErr: unknown) {
        const fallbackClassName = fallbackErr instanceof Error ? fallbackErr.constructor.name : 'UnknownError';
        stderrFn(`readers-report: agentmail send failed: key unavailable (${reason}); fallback file write failed (${fallbackClassName})`);
        throw fallbackErr;
      }
    }

    const apiBase = this.options.apiBase ?? DEFAULT_API_BASE;
    const url = `${apiBase}/v0/inboxes/${encodeURIComponent(this.options.inboxId)}/messages/send`;
    const timeoutMs = this.deps.timeoutMs ?? DEFAULT_TIMEOUT_MS;
    const fetchFn = this.deps.fetchImpl ?? globalThis.fetch;

    const body: Record<string, unknown> = {
      to: message.to,
      subject: message.subject,
      text: message.text,
      html: message.html,
    };
    if (message.cc && message.cc.length > 0) {
      body.cc = message.cc;
    }

    let httpStatus: number | null = null;
    let errorClassName: string | null = null;

    try {
      const controller = new AbortController();
      const timeoutId = setTimeout(() => controller.abort(), timeoutMs);

      let response: Response;
      try {
        response = await fetchFn(url, {
          method: 'POST',
          headers: {
            'Authorization': `Bearer ${apiKey}`,
            'Content-Type': 'application/json',
          },
          body: JSON.stringify(body),
          signal: controller.signal,
        });
      } finally {
        clearTimeout(timeoutId);
      }

      httpStatus = response.status;

      if (response.status >= 200 && response.status < 300) {
        return {
          kind: 'agentmail',
          detail: 'sent',
          files: [],
        };
      }

      errorClassName = 'HttpError';
    } catch (err: unknown) {
      errorClassName = err instanceof Error ? err.constructor.name : 'UnknownError';
    }

    // Failure path: fallback to files
    const stderrFn = this.deps.stderr ?? ((line: string) => process.stderr.write(line + '\n'));
    const statusStr = httpStatus !== null ? String(httpStatus) : 'none';
    try {
      const result = await this.fallbackSender.send(message);
      stderrFn(`readers-report: agentmail send failed status=${statusStr} error=${errorClassName}; wrote fallback files`);
      return result;
    } catch (fallbackErr: unknown) {
      const fallbackClassName = fallbackErr instanceof Error ? fallbackErr.constructor.name : 'UnknownError';
      stderrFn(`readers-report: agentmail send failed status=${statusStr} error=${errorClassName}; fallback file write failed (${fallbackClassName})`);
      throw fallbackErr;
    }
  }
}
