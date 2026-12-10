import * as fs from 'node:fs';
import * as path from 'node:path';

export interface SenderConfig {
  kind: 'file' | 'command';
  out_dir?: string;
  command?: string[];
}

export interface ReportConfig {
  gate_logs: string[];
  serve_rows: { file?: string; command?: string[] };
  recipients: string[];
  from: string;
  sender: SenderConfig;
  host_label: string;
  display_names: Record<string, string>;
}

export class ConfigError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'ConfigError';
  }
}

const SECRET_RE = /pass(word)?|secret|token|api[_-]?key|credential|auth/i;
const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const PLACEHOLDER_DOMAINS = ['example.com', 'example.org', 'example.net'];

function isPlaceholderRecipient(addr: string): boolean {
  if (addr.includes('<')) return true;
  if (addr.endsWith('.invalid')) return true;
  const atIdx = addr.lastIndexOf('@');
  if (atIdx >= 0) {
    const domain = addr.slice(atIdx + 1);
    if (PLACEHOLDER_DOMAINS.includes(domain)) return true;
  }
  return false;
}

function expandTilde(p: string, env: Record<string, string | undefined>): string {
  if (p.startsWith('~/') && env.HOME) {
    return path.join(env.HOME, p.slice(2));
  }
  return p;
}

function checkSecrets(obj: unknown, path: string = ''): void {
  if (obj === null || obj === undefined) return;
  if (Array.isArray(obj)) {
    for (let i = 0; i < obj.length; i++) {
      checkSecrets(obj[i], `${path}[${i}]`);
    }
    return;
  }
  if (typeof obj === 'object') {
    for (const [key, value] of Object.entries(obj as Record<string, unknown>)) {
      if (SECRET_RE.test(key)) {
        throw new ConfigError(`Secret-like key detected: ${key}`);
      }
      checkSecrets(value, path ? `${path}.${key}` : key);
    }
  }
}

function validateStringArray(val: unknown, fieldName: string): string[] {
  if (!Array.isArray(val)) {
    throw new ConfigError(`Missing or invalid field: ${fieldName}`);
  }
  for (const item of val) {
    if (typeof item !== 'string') {
      throw new ConfigError(`Non-string element in field: ${fieldName}`);
    }
  }
  return val as string[];
}

function validateNonEmptyStringArray(val: unknown, fieldName: string): string[] {
  const arr = validateStringArray(val, fieldName);
  if (arr.length === 0) {
    throw new ConfigError(`Empty array for field: ${fieldName}`);
  }
  return arr;
}

export function parseConfig(
  raw: unknown,
  env: Record<string, string | undefined>
): ReportConfig {
  checkSecrets(raw);

  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) {
    throw new ConfigError('Config root must be an object');
  }

  const obj = raw as Record<string, unknown>;

  // gate_logs
  if (!Array.isArray(obj.gate_logs)) {
    throw new ConfigError('Missing or invalid field: gate_logs');
  }
  const gate_logs = (obj.gate_logs as unknown[]).map((v, i) => {
    if (typeof v !== 'string') {
      throw new ConfigError(`Non-string element in field: gate_logs[${i}]`);
    }
    return expandTilde(v, env);
  });

  // serve_rows
  let serve_rows: { file?: string; command?: string[] } = {};
  if (obj.serve_rows !== undefined && obj.serve_rows !== null) {
    if (typeof obj.serve_rows !== 'object' || Array.isArray(obj.serve_rows)) {
      throw new ConfigError('Missing or invalid field: serve_rows');
    }
    const sr = obj.serve_rows as Record<string, unknown>;
    const hasFile = sr.file !== undefined;
    const hasCommand = sr.command !== undefined;
    if (hasFile && hasCommand) {
      throw new ConfigError('serve_rows must have exactly one of file or command');
    }
    if (!hasFile && !hasCommand) {
      throw new ConfigError('serve_rows must have exactly one of file or command');
    }
    if (hasFile) {
      if (typeof sr.file !== 'string') {
        throw new ConfigError('Invalid field: serve_rows.file');
      }
      serve_rows = { file: expandTilde(sr.file as string, env) };
    }
    if (hasCommand) {
      serve_rows = { command: validateNonEmptyStringArray(sr.command, 'serve_rows.command') };
    }
  }

  // recipients
  let recipients: string[] = [];
  if (Array.isArray(obj.recipients)) {
    recipients = obj.recipients as string[];
  }
  if (typeof obj.recipients === 'string') {
    recipients = (obj.recipients as string).split(',').map(s => s.trim()).filter(Boolean);
  }

  // Env overrides
  if (env.GBRAIN_READERS_RECIPIENTS) {
    recipients = env.GBRAIN_READERS_RECIPIENTS.split(',').map(s => s.trim()).filter(Boolean);
  }

  if (recipients.length === 0) {
    throw new ConfigError('At least one recipient is required');
  }
  if (recipients.length > 5) {
    throw new ConfigError('At most 5 recipients allowed');
  }
  for (const r of recipients) {
    if (r.length > 254) {
      throw new ConfigError('Recipient address exceeds 254 characters');
    }
    if (!EMAIL_RE.test(r)) {
      throw new ConfigError('Invalid recipient address format');
    }
  }

  // from
  let from: string = (typeof obj.from === 'string') ? obj.from : '';
  if (env.GBRAIN_READERS_FROM) {
    from = env.GBRAIN_READERS_FROM;
  }
  if (!from) {
    throw new ConfigError('Missing field: from');
  }

  // sender
  let sender: SenderConfig = { kind: 'file', out_dir: './out' };
  if (typeof obj.sender === 'object' && obj.sender !== null && !Array.isArray(obj.sender)) {
    const s = obj.sender as Record<string, unknown>;
    if (s.kind === 'file' || s.kind === 'command') {
      sender = { kind: s.kind };
      if (s.out_dir !== undefined) sender.out_dir = s.out_dir as string;
      if (s.command !== undefined) sender.command = s.command as string[];
    }
  }

  // Env overrides for sender
  if (env.GBRAIN_READERS_SENDER === 'file' || env.GBRAIN_READERS_SENDER === 'command') {
    sender.kind = env.GBRAIN_READERS_SENDER;
  }
  if (env.GBRAIN_READERS_SENDER_COMMAND) {
    try {
      const parsed = JSON.parse(env.GBRAIN_READERS_SENDER_COMMAND);
      if (Array.isArray(parsed) && parsed.every((v: unknown) => typeof v === 'string')) {
        sender.command = parsed as string[];
        sender.kind = 'command';
      }
    } catch {
      // ignore malformed JSON
    }
  }
  if (env.GBRAIN_READERS_OUT_DIR) {
    sender.out_dir = env.GBRAIN_READERS_OUT_DIR;
    if (sender.kind === 'file') {
      // keep kind as file
    }
  }

  // Validate sender
  if (sender.kind === 'command') {
    if (!sender.command || !Array.isArray(sender.command) || sender.command.length === 0) {
      throw new ConfigError('sender.command must be a non-empty array of strings');
    }
    for (const c of sender.command) {
      if (typeof c !== 'string') {
        throw new ConfigError('sender.command must contain only strings');
      }
    }
    // Refuse placeholder recipients for command sender
    for (const r of recipients) {
      if (isPlaceholderRecipient(r)) {
        throw new ConfigError('Placeholder recipients are not allowed with command sender');
      }
    }
  }

  if (sender.kind === 'file') {
    if (!sender.out_dir) {
      sender.out_dir = './out';
    }
    sender.out_dir = expandTilde(sender.out_dir, env);
  }

  // host_label
  const host_label = typeof obj.host_label === 'string' ? obj.host_label : '';

  // display_names
  let display_names: Record<string, string> = {};
  if (typeof obj.display_names === 'object' && obj.display_names !== null && !Array.isArray(obj.display_names)) {
    display_names = obj.display_names as Record<string, string>;
  }

  return {
    gate_logs,
    serve_rows,
    recipients,
    from,
    sender,
    host_label,
    display_names,
  };
}

export function loadConfig(
  configPath: string,
  env: Record<string, string | undefined>
): ReportConfig {
  const resolvedPath = expandTilde(configPath, env);
  const content = fs.readFileSync(resolvedPath, 'utf-8');
  let raw: unknown;
  try {
    raw = JSON.parse(content);
  } catch {
    throw new ConfigError('Config file is not valid JSON');
  }
  return parseConfig(raw, env);
}
