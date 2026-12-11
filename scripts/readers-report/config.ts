import * as fs from 'node:fs';
import * as path from 'node:path';

export interface SenderConfig {
  kind: 'file' | 'command' | 'agentmail';
  out_dir?: string;
  command?: string[];
  inbox_id?: string;
  api_base?: string;
  key_file?: string;
}

export interface ReportConfig {
  gate_logs: string[];
  serve_rows: { file?: string; command?: string[] };
  to: string[];
  cc: string[];
  from: string;
  from_name: string;
  sign_off: string;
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
const CONTROL_RE = /[\x00-\x1f\x7f]/;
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
    const isDisplayNames = path === 'display_names';
    for (const [key, value] of Object.entries(obj as Record<string, unknown>)) {
      if (!isDisplayNames && key !== 'key_file' && SECRET_RE.test(key)) {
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

function validateOptionalString(val: unknown, fieldName: string, maxLen: number = 100): string {
  if (val === undefined || val === null) return '';
  if (typeof val !== 'string') {
    throw new ConfigError(`Invalid field: ${fieldName}`);
  }
  if (val.length > maxLen) {
    throw new ConfigError(`Field exceeds max length: ${fieldName}`);
  }
  if (CONTROL_RE.test(val)) {
    throw new ConfigError(`Invalid characters in field: ${fieldName}`);
  }
  if (fieldName === 'from_name' && val.includes('"')) {
    throw new ConfigError('Invalid characters in field: from_name');
  }
  return val;
}

function validateKeyFilePath(val: string): void {
  if (typeof val !== 'string' || val.length === 0) {
    throw new ConfigError('sender.key_file must be a file path');
  }
  if (/^(am_|sk-|gbft_)/.test(val)) {
    throw new ConfigError('sender.key_file must be a file path');
  }
  if (!val.includes('/') && val.length >= 32 && /^[A-Za-z0-9_\-]+$/.test(val)) {
    throw new ConfigError('sender.key_file must be a file path');
  }
  if (!/^(~\/|\/|\.\/|\.\.\/)/.test(val) && !val.includes('/')) {
    throw new ConfigError('sender.key_file must be a file path');
  }
  if (/\s/.test(val) || /[\x00-\x1f\x7f]/.test(val)) {
    throw new ConfigError('sender.key_file must be a file path');
  }

  // Low 3: reject when any path segment looks like a key token
  const segments = val.split('/');
  for (const seg of segments) {
    if (seg.length === 0) continue;

    // (a) Prefix check: reject only real token shapes
    // am_ or gbft_ followed by 16+ chars from [A-Za-z0-9_-], no '.' in segment
    if (/^(am_|gbft_)[A-Za-z0-9_-]{16,}$/.test(seg) && !seg.includes('.')) {
      throw new ConfigError('sender.key_file must be a file path');
    }
    // sk- followed by 16+ chars from [A-Za-z0-9_-], no '.' in segment
    if (/^sk-[A-Za-z0-9_-]{16,}$/.test(seg) && !seg.includes('.')) {
      throw new ConfigError('sender.key_file must be a file path');
    }

    // (b) Long-segment check: 32+ chars from [A-Za-z0-9_-] with both letters and digits,
    // except UUID or pure hex
    if (seg.length >= 32 && /^[A-Za-z0-9_\-]+$/.test(seg)) {
      const hasLetter = /[A-Za-z]/.test(seg);
      const hasDigit = /[0-9]/.test(seg);
      if (hasLetter && hasDigit) {
        // UUID exemption
        const isUUID = /^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/.test(seg);
        // Pure hex exemption (32+ hex chars, no other characters)
        const isPureHex = /^[0-9a-fA-F]{32,}$/.test(seg);
        if (!isUUID && !isPureHex) {
          throw new ConfigError('sender.key_file must be a file path');
        }
      }
    }

    // (c) Base64-like segment: 32+ chars from [A-Za-z0-9_\-+/=] containing at least one '+' or '='
    if (seg.length >= 32 && /^[A-Za-z0-9_\-+/=]{32,}$/.test(seg)) {
      const hasPlusOrEquals = /[+=]/.test(seg);
      if (hasPlusOrEquals) {
        throw new ConfigError('sender.key_file must be a file path');
      }
    }
  }
}

function validateEmailList(addrs: string[], fieldName: string): void {
  for (const a of addrs) {
    if (a.length > 254) {
      throw new ConfigError(`Address exceeds 254 characters in: ${fieldName}`);
    }
    if (!EMAIL_RE.test(a)) {
      throw new ConfigError(`Invalid address format in: ${fieldName}`);
    }
  }
}

function parseCommaSeparated(val: string): string[] {
  return val.split(',').map(s => s.trim()).filter(Boolean);
}

function buildDefaultApiBase(): string {
  return ['https://api.agentmail', '.to'].join('');
}

function validateApiBase(url: string): void {
  try {
    const parsed = new URL(url);
    if (parsed.protocol === 'https:') return;
    if (parsed.protocol === 'http:' && parsed.hostname === '127.0.0.1') return;
    throw new ConfigError('api_base must be https (http only allowed for 127.0.0.1)');
  } catch (e) {
    if (e instanceof ConfigError) throw e;
    throw new ConfigError('Invalid api_base URL');
  }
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

  // to (with backward compat for recipients)
  let to: string[] = [];
  if (Array.isArray(obj.to)) {
    to = obj.to as string[];
  } else if (Array.isArray(obj.recipients)) {
    to = obj.recipients as string[];
  } else if (typeof obj.recipients === 'string') {
    to = parseCommaSeparated(obj.recipients as string);
  }

  // cc
  let cc: string[] = [];
  if (Array.isArray(obj.cc)) {
    cc = obj.cc as string[];
  } else if (typeof obj.cc === 'string') {
    cc = parseCommaSeparated(obj.cc as string);
  }

  // Env overrides for to
  if (env.GBRAIN_READERS_TO) {
    to = parseCommaSeparated(env.GBRAIN_READERS_TO);
  }
  if (env.GBRAIN_READERS_RECIPIENTS) {
    to = parseCommaSeparated(env.GBRAIN_READERS_RECIPIENTS);
  }

  // Env overrides for cc
  if (env.GBRAIN_READERS_CC) {
    cc = parseCommaSeparated(env.GBRAIN_READERS_CC);
  }

  // Validate to
  if (to.length === 0) {
    throw new ConfigError('At least one recipient is required in to');
  }
  if (to.length + cc.length > 5) {
    throw new ConfigError('At most 5 recipients allowed (to + cc)');
  }
  validateEmailList(to, 'to');
  validateEmailList(cc, 'cc');

  // from
  let from: string = (typeof obj.from === 'string') ? obj.from : '';
  if (env.GBRAIN_READERS_FROM) {
    from = env.GBRAIN_READERS_FROM;
  }
  if (!from) {
    throw new ConfigError('Missing field: from');
  }

  // from_name
  let from_name: string = '';
  if (typeof obj.from_name === 'string') {
    from_name = validateOptionalString(obj.from_name, 'from_name');
  }
  if (env.GBRAIN_READERS_FROM_NAME !== undefined) {
    from_name = validateOptionalString(env.GBRAIN_READERS_FROM_NAME, 'from_name');
  }

  // sign_off
  let sign_off: string = '';
  if (typeof obj.sign_off === 'string') {
    sign_off = validateOptionalString(obj.sign_off, 'sign_off');
  }
  if (env.GBRAIN_READERS_SIGN_OFF !== undefined) {
    sign_off = validateOptionalString(env.GBRAIN_READERS_SIGN_OFF, 'sign_off');
  }

  // sender
  let sender: SenderConfig = { kind: 'file', out_dir: './out' };
  if (typeof obj.sender === 'object' && obj.sender !== null && !Array.isArray(obj.sender)) {
    const s = obj.sender as Record<string, unknown>;
    if (s.kind === 'file' || s.kind === 'command' || s.kind === 'agentmail') {
      sender = { kind: s.kind };
      if (s.out_dir !== undefined) sender.out_dir = s.out_dir as string;
      if (s.command !== undefined) sender.command = s.command as string[];
      if (s.inbox_id !== undefined) sender.inbox_id = s.inbox_id as string;
      if (s.api_base !== undefined) sender.api_base = s.api_base as string;
      if (s.key_file !== undefined) sender.key_file = s.key_file as string;
    }
  }

  // Env overrides for sender kind
  if (env.GBRAIN_READERS_SENDER === 'file' || env.GBRAIN_READERS_SENDER === 'command' || env.GBRAIN_READERS_SENDER === 'agentmail') {
    sender.kind = env.GBRAIN_READERS_SENDER as SenderConfig['kind'];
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
  }

  // Env overrides for agentmail
  if (env.GBRAIN_READERS_AGENTMAIL_INBOX_ID) {
    sender.inbox_id = env.GBRAIN_READERS_AGENTMAIL_INBOX_ID;
  }
  if (env.GBRAIN_READERS_AGENTMAIL_KEY_FILE) {
    sender.key_file = env.GBRAIN_READERS_AGENTMAIL_KEY_FILE;
  }
  if (env.GBRAIN_READERS_AGENTMAIL_API_BASE) {
    sender.api_base = env.GBRAIN_READERS_AGENTMAIL_API_BASE;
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
    for (const r of to) {
      if (isPlaceholderRecipient(r)) {
        throw new ConfigError('Placeholder recipients are not allowed with command sender');
      }
    }
    for (const r of cc) {
      if (isPlaceholderRecipient(r)) {
        throw new ConfigError('Placeholder recipients are not allowed with command sender');
      }
    }
  }

  if (sender.kind === 'agentmail') {
    if (!sender.inbox_id || typeof sender.inbox_id !== 'string' || sender.inbox_id.trim() === '') {
      throw new ConfigError('sender.inbox_id is required for agentmail sender');
    }
    if (!sender.key_file) {
      sender.key_file = '~/.gbrain/serve/agentmail.key';
    }
    validateKeyFilePath(sender.key_file);
    sender.key_file = expandTilde(sender.key_file, env);
    if (!sender.api_base) {
      sender.api_base = buildDefaultApiBase();
    }
    validateApiBase(sender.api_base);
    if (!sender.out_dir) {
      sender.out_dir = './out';
    }
    // Refuse placeholder recipients for agentmail sender
    for (const r of to) {
      if (isPlaceholderRecipient(r)) {
        throw new ConfigError('Placeholder recipients are not allowed with agentmail sender');
      }
    }
    for (const r of cc) {
      if (isPlaceholderRecipient(r)) {
        throw new ConfigError('Placeholder recipients are not allowed with agentmail sender');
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

  if (sender.key_file !== undefined) {
    validateKeyFilePath(sender.key_file);
  }

  return {
    gate_logs,
    serve_rows,
    to,
    cc,
    from,
    from_name,
    sign_off,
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
