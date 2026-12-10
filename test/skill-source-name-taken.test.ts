import { describe, expect, test } from 'bun:test';
import { existsSync, mkdtempSync, rmSync, mkdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import type { OperationContext } from '../src/core/ops/contract.ts';
import { provisionSkillSource } from '../src/commands/skill-brain-bridge.ts';
import { isolatedSharedSkillsEngine } from './helpers/shared-skills-engine.ts';
import { withEnv } from './helpers/with-env.ts';

describe('skill-source-name-taken', () => {
  test('unmanaged skill source refuses a display name another source holds, before creating its root directory', async () => {
    const dir = mkdtempSync(join(tmpdir(), 'gbrain-test-'));
    try {
      await withEnv({ GBRAIN_HOME: join(dir, 'home'), DATABASE_URL: undefined }, async () => {
        const isolated = await isolatedSharedSkillsEngine();
        const { engine } = isolated;
        try {
          const [pb] = await engine.executeRaw<{ enabled: boolean }>('SELECT enabled FROM persistence_brain');
          expect(pb?.enabled ?? false).toBe(false);

          await engine.executeRaw('INSERT INTO sources(id, name) VALUES($1, $2)', ['alpha-notes', 'Shared Label']);

          const ctx: OperationContext = {
            engine,
            config: { engine: 'pglite' },
            remote: false,
            sourceId: 'beta-skills',
            dryRun: false,
            logger: { info() {}, warn() {}, error() {} }
          };

          const rootPath = join(dir, 'beta-root');
          await expect(provisionSkillSource(engine, ctx, {
            sourceId: 'beta-skills',
            name: 'Shared Label',
            ownerOnly: false,
            rootPath,
            env: {}
          })).rejects.toMatchObject({ code: 'source_name_taken' });

          expect(existsSync(rootPath)).toBe(false);
          const rows = await engine.executeRaw('SELECT 1 FROM sources WHERE id = $1', ['beta-skills']);
          expect(rows).toEqual([]);
        } finally {
          await isolated.close();
        }
      });
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });

  test('a lost race on sources_name_key in the unmanaged skills INSERT is source_name_taken', async () => {
    const dir = mkdtempSync(join(tmpdir(), 'gbrain-test-'));
    try {
      await withEnv({ GBRAIN_HOME: join(dir, 'home'), DATABASE_URL: undefined }, async () => {
        const isolated = await isolatedSharedSkillsEngine();
        const { engine } = isolated;
        try {
          const [pb] = await engine.executeRaw<{ enabled: boolean }>('SELECT enabled FROM persistence_brain');
          expect(pb?.enabled ?? false).toBe(false);

          await engine.executeRaw('INSERT INTO sources(id, name) VALUES($1, $2)', ['alpha-notes', 'Shared Label']);

          let skipped = false;
          const racing = Object.create(engine, {
            executeRaw: {
              value: async (sql: string, params: any[]) => {
                if (!skipped && params?.[0] === 'Shared Label' && params?.[1] === 'beta-skills') {
                  skipped = true;
                  return [];
                }
                return engine.executeRaw(sql, params);
              }
            }
          });

          const ctx: OperationContext = {
            engine: racing,
            config: { engine: 'pglite' },
            remote: false,
            sourceId: 'beta-skills',
            dryRun: false,
            logger: { info() {}, warn() {}, error() {} }
          };

          const rootPath = join(dir, 'beta-root');
          await expect(provisionSkillSource(racing, ctx, {
            sourceId: 'beta-skills',
            name: 'Shared Label',
            ownerOnly: false,
            rootPath,
            env: {}
          })).rejects.toMatchObject({ code: 'source_name_taken' });

          expect(skipped).toBe(true);
          const rows = await engine.executeRaw('SELECT 1 FROM sources WHERE id = $1', ['beta-skills']);
          expect(rows).toEqual([]);
          expect(existsSync(rootPath)).toBe(false);
        } finally {
          await isolated.close();
        }
      });
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });

  test('a lost race keeps a root directory that already existed before the call', async () => {
    const dir = mkdtempSync(join(tmpdir(), 'gbrain-test-'));
    try {
      await withEnv({ GBRAIN_HOME: join(dir, 'home'), DATABASE_URL: undefined }, async () => {
        const isolated = await isolatedSharedSkillsEngine();
        const { engine } = isolated;
        try {
          const [pb] = await engine.executeRaw<{ enabled: boolean }>('SELECT enabled FROM persistence_brain');
          expect(pb?.enabled ?? false).toBe(false);

          await engine.executeRaw('INSERT INTO sources(id, name) VALUES($1, $2)', ['alpha-notes', 'Shared Label']);

          let skipped = false;
          const racing = Object.create(engine, {
            executeRaw: {
              value: async (sql: string, params: any[]) => {
                if (!skipped && params?.[0] === 'Shared Label' && params?.[1] === 'beta-skills') {
                  skipped = true;
                  return [];
                }
                return engine.executeRaw(sql, params);
              }
            }
          });

          const ctx: OperationContext = {
            engine: racing,
            config: { engine: 'pglite' },
            remote: false,
            sourceId: 'beta-skills',
            dryRun: false,
            logger: { info() {}, warn() {}, error() {} }
          };

          const rootPath = join(dir, 'beta-root');
          mkdirSync(rootPath, { recursive: true });
          await expect(provisionSkillSource(racing, ctx, {
            sourceId: 'beta-skills',
            name: 'Shared Label',
            ownerOnly: false,
            rootPath,
            env: {}
          })).rejects.toMatchObject({ code: 'source_name_taken' });

          expect(skipped).toBe(true);
          const rows = await engine.executeRaw('SELECT 1 FROM sources WHERE id = $1', ['beta-skills']);
          expect(rows).toEqual([]);
          expect(existsSync(rootPath)).toBe(true);
        } finally {
          await isolated.close();
        }
      });
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });
});
