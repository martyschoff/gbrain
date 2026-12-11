import * as fs from 'node:fs';

export class KeyError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'KeyError';
  }
}

export interface KeyDeps {
  env: Record<string, string | undefined>;
  uid?: number;
  stat?: (p: string) => { mode: number; uid: number; isFile(): boolean; isSymbolicLink(): boolean };
  readFile?: (p: string) => string;
}

export function loadAgentMailKey(keyFile: string, deps: KeyDeps): string {
  // 1. Try environment variable first
  const envKey = deps.env.AGENTMAIL_API_KEY;
  if (typeof envKey === 'string' && envKey.trim().length > 0) {
    return envKey.trim();
  }

  // 2. Fall back to file
  const currentUid = deps.uid ?? (typeof process.getuid === 'function' ? process.getuid() : 0);

  // If injected deps are provided, use the old path (for testing)
  if (deps.stat || deps.readFile) {
    const statFn = deps.stat ?? ((p: string) => {
      const st = fs.lstatSync(p);
      return { mode: st.mode, uid: st.uid, isFile: () => st.isFile(), isSymbolicLink: () => st.isSymbolicLink() };
    });
    const readFileFn = deps.readFile ?? ((p: string) => fs.readFileSync(p, 'utf-8'));

    let st: { mode: number; uid: number; isFile(): boolean; isSymbolicLink(): boolean };
    try {
      st = statFn(keyFile);
    } catch (err: unknown) {
      const code = (err as { code?: string }).code;
      if (code === 'ENOENT') {
        throw new KeyError('key file missing');
      }
      throw new KeyError('key file unreadable');
    }

    if (st.isSymbolicLink()) {
      throw new KeyError('key file is a symlink');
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
      const code = (err as { code?: string }).code;
      if (code === 'ENOENT') {
        throw new KeyError('key file missing');
      }
      throw new KeyError('key file unreadable');
    }

    const trimmed = content.trim();
    if (trimmed.length === 0) {
      throw new KeyError('key file is empty');
    }

    return trimmed;
  }

  // 3. Real path: use fd-based approach to close TOCTOU
  let fd: number | undefined;
  try {
    const flags = fs.constants.O_RDONLY | (fs.constants.O_NOFOLLOW ?? 0) | (fs.constants.O_NONBLOCK ?? 0);
    fd = fs.openSync(keyFile, flags);

    // On platforms without O_NOFOLLOW, check for symlink via lstat
    if (!(fs.constants.O_NOFOLLOW ?? 0)) {
      try {
        const lst = fs.lstatSync(keyFile);
        if (lst.isSymbolicLink()) {
          throw new KeyError('key file is a symlink');
        }
      } catch (err: unknown) {
        if (err instanceof KeyError) throw err;
        // lstat failed, might be ENOENT or other - will be caught below
      }
    }

    const st = fs.fstatSync(fd);

    if (!st.isFile()) {
      throw new KeyError('key file is not a regular file');
    }

    if ((st.mode & 0o777) !== 0o600) {
      throw new KeyError('key file mode must be 0600');
    }

    if (st.uid !== currentUid) {
      throw new KeyError('key file owner mismatch');
    }

    if (st.size === 0) {
      throw new KeyError('key file is empty');
    }

    if (st.size > 65536) {
      throw new KeyError('key file unreadable');
    }

    const content = fs.readFileSync(fd, 'utf-8');
    const trimmed = content.trim();
    if (trimmed.length === 0) {
      throw new KeyError('key file is empty');
    }

    return trimmed;
  } catch (err: unknown) {
    if (err instanceof KeyError) throw err;
    const code = (err as { code?: string }).code;
    if (code === 'ELOOP') {
      throw new KeyError('key file is a symlink');
    }
    if (code === 'ENOENT') {
      throw new KeyError('key file missing');
    }
    throw new KeyError('key file unreadable');
  } finally {
    if (fd !== undefined) {
      try {
        fs.closeSync(fd);
      } catch {
        // ignore close errors
      }
    }
  }
}
