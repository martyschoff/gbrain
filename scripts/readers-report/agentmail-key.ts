export class KeyError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'KeyError';
  }
}

export interface KeyDeps {
  env: Record<string, string | undefined>;
  uid?: number;
  stat?: (p: string) => { mode: number; uid: number; isFile(): boolean };
  readFile?: (p: string) => string;
}

export function loadAgentMailKey(keyFile: string, deps: KeyDeps): string {
  // 1. Try environment variable first
  const envKey = deps.env.AGENTMAIL_API_KEY;
  if (typeof envKey === 'string' && envKey.trim().length > 0) {
    return envKey.trim();
  }

  // 2. Fall back to file
  const statFn = deps.stat ?? ((p: string) => {
    const fs = require('node:fs');
    const st = fs.statSync(p);
    return { mode: st.mode, uid: st.uid, isFile: () => st.isFile() };
  });

  const readFileFn = deps.readFile ?? ((p: string) => {
    const fs = require('node:fs');
    return fs.readFileSync(p, 'utf-8');
  });

  const currentUid = deps.uid ?? (typeof process.getuid === 'function' ? process.getuid() : 0);

  let st: { mode: number; uid: number; isFile(): boolean };
  try {
    st = statFn(keyFile);
  } catch (err: unknown) {
    const msg = err instanceof Error ? err.message : String(err);
    if (msg.includes('ENOENT') || msg.includes('no such file')) {
      throw new KeyError('key file missing');
    }
    throw new KeyError('key file missing');
  }

  if (!st.isFile()) {
    throw new KeyError('key file is not a regular file');
  }

  if ((st.mode & 0o777) !== 0o600) {
    throw new KeyError('key file mode must be 0600');
  }

  if (st.uid !== currentUid) {
    throw new KeyError('key file owner mismatch');
  }

  let content: string;
  try {
    content = readFileFn(keyFile);
  } catch (err: unknown) {
    const msg = err instanceof Error ? err.message : String(err);
    throw new KeyError('key file missing');
  }

  const trimmed = content.trim();
  if (trimmed.length === 0) {
    throw new KeyError('key file is empty');
  }

  return trimmed;
}
