import { describe, it, expect, beforeEach, afterEach } from 'bun:test';
import * as fs from 'node:fs';
import * as path from 'node:path';
import * as os from 'node:os';
import { parseConfig, ConfigError } from '../scripts/readers-report/config';
import { loadAgentMailKey, KeyError } from '../scripts/readers-report/agentmail-key';

describe('R5-C: key_file validation (Low 3)', () => {
  const baseConfig = {
    gate_logs: ['/var/log/test.log'],
    to: ['user@mail.test'],
    from: 'sender@example.com',
    from_name: 'Test',
    sign_off: 'Best',
    sender: { kind: 'agentmail', inbox_id: 'test-inbox' },
    host_label: 'test',
    display_names: {},
  };

  describe('accepted key_file paths', () => {
    it('accepts ~/keys/am.key', () => {
      const config = {
        ...baseConfig,
        sender: { ...baseConfig.sender, key_file: '~/keys/am.key' },
      };
      expect(() => parseConfig(config, {})).not.toThrow();
    });

    it('accepts ~/.gbrain/serve/agentmail.key', () => {
      const config = {
        ...baseConfig,
        sender: { ...baseConfig.sender, key_file: '~/.gbrain/serve/agentmail.key' },
      };
      expect(() => parseConfig(config, {})).not.toThrow();
    });

    it('accepts /etc/x/am.key', () => {
      const config = {
        ...baseConfig,
        sender: { ...baseConfig.sender, key_file: '/etc/x/am.key' },
      };
      expect(() => parseConfig(config, {})).not.toThrow();
    });

    it('accepts ./am.key', () => {
      const config = {
        ...baseConfig,
        sender: { ...baseConfig.sender, key_file: './am.key' },
      };
      expect(() => parseConfig(config, {})).not.toThrow();
    });

    it('accepts /home/user/some-very-long-directory-name-without-digits/key', () => {
      const config = {
        ...baseConfig,
        sender: { ...baseConfig.sender, key_file: '/home/user/some-very-long-directory-name-without-digits/key' },
      };
      expect(() => parseConfig(config, {})).not.toThrow();
    });
  });

  describe('rejected key_file paths', () => {
    it('rejects xyz/ followed by 40 alphanumerics containing digits', () => {
      const token = 'xyz/' + 'a1b2c3d4e5f6g7h8i9j0k1l2m3n4o5p6q7r8s9t0';
      const config = {
        ...baseConfig,
        sender: { ...baseConfig.sender, key_file: token },
      };
      expect(() => parseConfig(config, {})).toThrow(ConfigError);
      expect(() => parseConfig(config, {})).toThrow('sender.key_file must be a file path');
    });

    it('rejects /tmp/am_abcdefghijklmnop', () => {
      const config = {
        ...baseConfig,
        sender: { ...baseConfig.sender, key_file: '/tmp/am_abcdefghijklmnop' },
      };
      expect(() => parseConfig(config, {})).toThrow(ConfigError);
      expect(() => parseConfig(config, {})).toThrow('sender.key_file must be a file path');
    });

    it('rejects sk- followed by token', () => {
      const config = {
        ...baseConfig,
        sender: { ...baseConfig.sender, key_file: 'sk-abcdefghijklmnopqrstuvwxyz1234567890' },
      };
      expect(() => parseConfig(config, {})).toThrow(ConfigError);
      expect(() => parseConfig(config, {})).toThrow('sender.key_file must be a file path');
    });

    it('rejects gbft_ followed by token', () => {
      const config = {
        ...baseConfig,
        sender: { ...baseConfig.sender, key_file: 'gbft_abcdefghijklmnopqrstuvwxyz1234567890' },
      };
      expect(() => parseConfig(config, {})).toThrow(ConfigError);
      expect(() => parseConfig(config, {})).toThrow('sender.key_file must be a file path');
    });

    it('rejects path segment that is 32+ chars with both letters and digits', () => {
      const config = {
        ...baseConfig,
        sender: { ...baseConfig.sender, key_file: '/home/user/a1b2c3d4e5f6g7h8i9j0k1l2m3n4o5p6/' },
      };
      expect(() => parseConfig(config, {})).toThrow(ConfigError);
      expect(() => parseConfig(config, {})).toThrow('sender.key_file must be a file path');
    });
  });
});

describe('R5-C: key loader TOCTOU fix (Low 5)', () => {
  let tempDir: string;
  let keyFile: string;
  let symlinkFile: string;

  beforeEach(() => {
    tempDir = fs.mkdtempSync(path.join(os.tmpdir(), 'r5c-test-'));
    keyFile = path.join(tempDir, 'test.key');
    symlinkFile = path.join(tempDir, 'link.key');
  });

  afterEach(() => {
    try {
      fs.rmSync(tempDir, { recursive: true, force: true });
    } catch {
      // ignore cleanup errors
    }
  });

  describe('real file operations (no injected deps)', () => {
    it('reads a good 0600 file', () => {
      fs.writeFileSync(keyFile, 'test-key-value\n', { mode: 0o600 });
      const key = loadAgentMailKey(keyFile, { env: {} });
      expect(key).toBe('test-key-value');
    });

    it('rejects symlink to a good file', () => {
      fs.writeFileSync(keyFile, 'test-key-value\n', { mode: 0o600 });
      fs.symlinkSync(keyFile, symlinkFile);
      expect(() => loadAgentMailKey(symlinkFile, { env: {} })).toThrow(KeyError);
      expect(() => loadAgentMailKey(symlinkFile, { env: {} })).toThrow('key file is a symlink');
    });

    it('rejects 0644 mode', () => {
      fs.writeFileSync(keyFile, 'test-key-value\n', { mode: 0o644 });
      expect(() => loadAgentMailKey(keyFile, { env: {} })).toThrow(KeyError);
      expect(() => loadAgentMailKey(keyFile, { env: {} })).toThrow('key file mode must be 0600');
    });

    it('rejects directory', () => {
      const dir = path.join(tempDir, 'subdir');
      fs.mkdirSync(dir, { mode: 0o600 });
      expect(() => loadAgentMailKey(dir, { env: {} })).toThrow(KeyError);
      expect(() => loadAgentMailKey(dir, { env: {} })).toThrow('key file is not a regular file');
    });

    it('rejects missing file', () => {
      const missing = path.join(tempDir, 'nonexistent.key');
      expect(() => loadAgentMailKey(missing, { env: {} })).toThrow(KeyError);
      expect(() => loadAgentMailKey(missing, { env: {} })).toThrow('key file missing');
    });

    it('rejects empty file', () => {
      fs.writeFileSync(keyFile, '', { mode: 0o600 });
      expect(() => loadAgentMailKey(keyFile, { env: {} })).toThrow(KeyError);
      expect(() => loadAgentMailKey(keyFile, { env: {} })).toThrow('key file is empty');
    });

    it('rejects whitespace-only file', () => {
      fs.writeFileSync(keyFile, '   \n\t  \n', { mode: 0o600 });
      expect(() => loadAgentMailKey(keyFile, { env: {} })).toThrow(KeyError);
      expect(() => loadAgentMailKey(keyFile, { env: {} })).toThrow('key file is empty');
    });

    it('error messages do not contain the path', () => {
      fs.writeFileSync(keyFile, 'test-key-value\n', { mode: 0o644 });
      try {
        loadAgentMailKey(keyFile, { env: {} });
        expect(true).toBe(false); // should have thrown
      } catch (err: unknown) {
        expect(err).toBeInstanceOf(KeyError);
        const msg = (err as Error).message;
        expect(msg).not.toContain(keyFile);
        expect(msg).not.toContain('test-key-value');
      }
    });

    it('error messages do not contain the key value', () => {
      const secretKey = 'super-secret-api-key-12345';
      fs.writeFileSync(keyFile, secretKey, { mode: 0o644 });
      try {
        loadAgentMailKey(keyFile, { env: {} });
        expect(true).toBe(false); // should have thrown
      } catch (err: unknown) {
        expect(err).toBeInstanceOf(KeyError);
        const msg = (err as Error).message;
        expect(msg).not.toContain(secretKey);
      }
    });
  });

  describe('injected deps still work', () => {
    it('uses injected stat and readFile', () => {
      const mockStat = () => ({
        mode: 0o600,
        uid: typeof process.getuid === 'function' ? process.getuid() : 0,
        isFile: () => true,
        isSymbolicLink: () => false,
      });
      const mockReadFile = () => 'injected-key-value';

      const key = loadAgentMailKey('/fake/path', {
        env: {},
        stat: mockStat,
        readFile: mockReadFile,
      });
      expect(key).toBe('injected-key-value');
    });

    it('injected deps detect symlink', () => {
      const mockStat = () => ({
        mode: 0o600,
        uid: typeof process.getuid === 'function' ? process.getuid() : 0,
        isFile: () => true,
        isSymbolicLink: () => true,
      });
      const mockReadFile = () => 'should-not-read';

      expect(() =>
        loadAgentMailKey('/fake/path', {
          env: {},
          stat: mockStat,
          readFile: mockReadFile,
        })
      ).toThrow('key file is a symlink');
    });
  });

  describe('env var precedence', () => {
    it('env var takes precedence over file', () => {
      fs.writeFileSync(keyFile, 'file-key\n', { mode: 0o600 });
      const key = loadAgentMailKey(keyFile, {
        env: { AGENTMAIL_API_KEY: 'env-key' },
      });
      expect(key).toBe('env-key');
    });

    it('empty env var falls back to file', () => {
      fs.writeFileSync(keyFile, 'file-key\n', { mode: 0o600 });
      const key = loadAgentMailKey(keyFile, {
        env: { AGENTMAIL_API_KEY: '' },
      });
      expect(key).toBe('file-key');
    });
  });
});
