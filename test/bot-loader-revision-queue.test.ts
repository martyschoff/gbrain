import { afterEach, describe, expect, test } from 'bun:test';
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { getArgv, createGbrainClient, spawnGbrain, parseWriterStatus, writerStatusArgv, manifestCounts, WRITER_STATUS_CAP } from '../scripts/bot-loader/gbrain-client.ts';
import type { BrainClient, SpawnFn, SpawnResult, WriterStatusRead } from '../scripts/bot-loader/gbrain-client.ts';
import { backoffMs, queueAlert, createQueueGuard, OUTSTANDING_ALERT, QUEUE_RETRY } from '../scripts/bot-loader/queue-guard.ts';
import type { QueueGuard } from '../scripts/bot-loader/queue-guard.ts';
import { publishPage } from '../scripts/bot-loader/publish.ts';
import type { PublishInput } from '../scripts/bot-loader/publish.ts';
import { runLoader } from '../scripts/bot-loader/run.ts';
import { loadConfig } from '../scripts/bot-loader/config.ts';
import type { LoaderConfig } from '../scripts/bot-loader/config.ts';

const tmpDirs: string[] = [];
afterEach(() => { for (const d of tmpDirs) { try { Bun.spawnSync(['rm', '-rf', d]); } catch {} } tmpDirs.length = 0; });

function temp(prefix: string): string {
  const d = mkdtempSync(join(tmpdir(), prefix));
  tmpDirs.push(d);
  return d;
}

function write(path: string, text: string): void {
  mkdirSync(join(path, '..'), { recursive: true });
  writeFileSync(path, text);
}

function baseConfig(home: string, share: string): LoaderConfig {
  const path = join(home, 'config.json');
  const body = {
    share_root: share,
    state_path: join(home, 'state.json'),
    summary_path: join(home, 'summary.txt'),
    lock_path: join(home, 'run.lock'),
    host_env: join(home, 'host.env'),
    gbrain_bin: '/usr/bin/gbrain',
    max_bytes: 1024,
    csv_max_rows: 1,
    box_export_max_age_hours: 36,
    box_export_dir: join(share, 'personalgrok/gbrain/_box-export'),
    groups: [{
      id: 'personal',
      source: 'personal',
      target_root: join(share, 'personalgrok/gbrain/personal'),
      ensure_source: false,
      forbid_git: false,
      extensions: ['.md', '.txt', '.json', '.yaml', '.yml'],
      bots: [{ id: 'alpha', inputs: [{ path: join(share, 'personalgrok/alpha'), required: false }] }],
    }],
  };
  writeFileSync(path, JSON.stringify(body));
  return loadConfig(path, home);
}

function readManifest(statePath: string): { version: number; files: Record<string, { revision?: string }> } {
  if (!existsSync(statePath)) return { version: 1, files: {} };
  return JSON.parse(readFileSync(statePath, 'utf8'));
}

// ─── A. gbrain-client (fix 1, 8 KB cutoff) ────────────────────────────────────

describe('A. gbrain-client', () => {
  test('A1: getArgv produces correct argv', () => {
    expect(getArgv('gbrain', 'personal', 'alpha/note')).toEqual(
      ['gbrain', 'get', 'alpha/note', '--source', 'personal', '--body', 'none', '--json'],
    );
  });

  test('A2: createGbrainClient getRevision with --body none returns small JSON', async () => {
    const dir = temp('gbrain-a2-');
    const bin = join(dir, 'gbrain');
    writeFileSync(bin, `#!/bin/bash
# If --body none, print small JSON with revision
args="$*"
if echo "$args" | grep -q '\\-\\-body none'; then
  echo '{"slug":"x","revision":"aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"}'
else
  # ~160 KB JSON with revision at the very end
  python3 -c "
import json,sys
body='x'*160000
obj={'slug':'big/page','body':body,'revision':'11111111-2222-4333-8444-555555555555'}
sys.stdout.write(json.dumps(obj))
"
fi
`);
    chmodSync(bin, 0o755);
    const client = createGbrainClient(bin);
    const result = await client.getRevision!('personal', 'big/page');
    expect(result).toEqual({ ok: true, revision: 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee' });
  });

  test('A3: default pipe cap stays 8 KB, capBytes lifts it', async () => {
    const dir = temp('gbrain-a3-');
    const bin = join(dir, 'gbrain');
    writeFileSync(bin, `#!/bin/bash
python3 -c "
import json,sys
obj={'body':'x'*100000,'revision':'cccccccc-dddd-4eee-8fff-000000000000'}
sys.stdout.write(json.dumps(obj))
"
`);
    chmodSync(bin, 0o755);
    const capped = await spawnGbrain([bin]);
    expect(capped.stdout.length).toBeLessThanOrEqual(8192);
    expect(capped.revision).toBeUndefined();
    const lifted = await spawnGbrain([bin], { capBytes: 256 * 1024 });
    expect(lifted.code).toBe(0);
    expect(lifted.revision).toBe('cccccccc-dddd-4eee-8fff-000000000000');
  });

  test('B: writerStatus passes WRITER_STATUS_CAP to spawn', async () => {
    const calls: Array<{ argv: string[]; opts?: { capBytes?: number } }> = [];
    const fakeSpawn: SpawnFn = (argv, opts) => {
      calls.push({ argv, opts });
      return Promise.resolve({
        code: 0,
        stdout: '{"queue":[],"blockers":[],"capacity":[]}',
        stderr: '',
        timedOut: false,
        revision: undefined,
      });
    };
    const client = createGbrainClient('/usr/bin/true', fakeSpawn);
    const result = await client.writerStatus!('personal');
    expect(result.ok).toBe(true);
    expect(calls.length).toBe(1);
    expect(calls[0]!.opts).toEqual({ capBytes: WRITER_STATUS_CAP });
  });
});

// ─── B. writer status parsing ─────────────────────────────────────────────────

describe('B. writer status parsing', () => {
  test('B(a): outstanding counts queued+running+committed', () => {
    const json = JSON.stringify({
      queue: [
        { state: 'queued', count: '3', intent_bytes: '0', oldest_age_ms: '0' },
        { state: 'running', count: 2, intent_bytes: '0', oldest_age_ms: '0' },
        { state: 'committed', count: 99, intent_bytes: '0', oldest_age_ms: '0' },
      ],
      blockers: [],
      capacity: [],
    });
    const result = parseWriterStatus(json);
    expect(result.ok).toBe(true);
    expect(result.outstanding).toBe(5);
  });

  test('B(b): blockers parsing', () => {
    const json = JSON.stringify({
      queue: [],
      blockers: [
        { request_id: 'r1', state: 'queued', blocked_reason: 'owner_unavailable', error_code: null },
        { request_id: 'r2', state: 'running', blocked_reason: null, claimable_here: true },
        { request_id: 'r3', state: 'queued', blocked_reason: null, claimable_here: false },
      ],
      capacity: [],
    });
    const result = parseWriterStatus(json);
    expect(result.ok).toBe(true);
    expect(result.blocked).toHaveLength(2);
    expect(result.blocked[0]).toEqual({ requestId: 'r1', state: 'queued', reason: 'owner_unavailable' });
    expect(result.blocked[1]).toEqual({ requestId: 'r3', state: 'queued', reason: 'not claimable' });
  });

  test('B(c): capacity rows only outstanding_count with approaching_capacity true', () => {
    const json = JSON.stringify({
      queue: [],
      blockers: [],
      capacity: [
        { scope: 'global', resource: 'outstanding_count', used: 45, limit: 50, approaching_capacity: true },
        { scope: 'global', resource: 'outstanding_count', used: 10, limit: 50, approaching_capacity: false },
        { scope: 'global', resource: 'disk', used: 90, limit: 100, approaching_capacity: true },
      ],
    });
    const result = parseWriterStatus(json);
    expect(result.ok).toBe(true);
    expect(result.nearCapacity).toHaveLength(1);
    expect(result.nearCapacity[0]).toEqual({ scope: 'global', used: 45, limit: 50 });
  });

  test('B(d): non-JSON input returns ok:false', () => {
    const result = parseWriterStatus('not json at all');
    expect(result.ok).toBe(false);
  });

  test('B(e): writerStatus argv and recording fake spawn', async () => {
    const calls: string[][] = [];
    const fakeSpawn: SpawnFn = async (argv) => {
      calls.push(argv);
      return { code: 0, stdout: JSON.stringify({ queue: [], blockers: [], capacity: [] }), stderr: '' };
    };
    const client = createGbrainClient('/usr/bin/gbrain', fakeSpawn);
    const result = await client.writerStatus!('personal');
    expect(result.ok).toBe(true);
    expect(calls[0]).toEqual(writerStatusArgv('/usr/bin/gbrain', 'personal'));
    expect(calls[0]).toEqual(['/usr/bin/gbrain', 'sources', 'writer', 'status', '--source', 'personal', '--json']);
  });

  test('B(f): writerStatus non-zero exit returns ok:false', async () => {
    const fakeSpawn: SpawnFn = async () => ({ code: 1, stdout: '', stderr: 'error' });
    const client = createGbrainClient('/usr/bin/gbrain', fakeSpawn);
    const result = await client.writerStatus!('personal');
    expect(result.ok).toBe(false);
  });
});

// ─── C. queue-guard ───────────────────────────────────────────────────────────

describe('C. queue-guard', () => {
  test('C1: backoffMs with QUEUE_RETRY', () => {
    expect(backoffMs(0)).toBe(2000);
    expect(backoffMs(1)).toBe(4000);
    expect(backoffMs(2)).toBe(8000);
    expect(backoffMs(3)).toBe(16000);
    expect(backoffMs(4)).toBe(30000);
    expect(backoffMs(5)).toBe(30000);
  });

  test('C2: queueAlert returns null for healthy', () => {
    const status: WriterStatusRead = { ok: true, outstanding: 0, blocked: [], nearCapacity: [] };
    expect(queueAlert('personal', status)).toBeNull();
  });

  test('C3: queueAlert blocked text', () => {
    const status: WriterStatusRead = {
      ok: true, outstanding: 0,
      blocked: [{ requestId: 'r1', state: 'queued', reason: 'owner_unavailable' }],
      nearCapacity: [],
    };
    const alert = queueAlert('personal', status);
    expect(alert).not.toBeNull();
    expect(alert!.startsWith('ALERT writer queue blocked source=personal: request r1 state=queued reason=owner_unavailable')).toBe(true);
    expect(alert!.endsWith('; puts to this source stop for this run')).toBe(true);
  });

  test('C4: queueAlert blocked with multiple includes (+1 more)', () => {
    const status: WriterStatusRead = {
      ok: true, outstanding: 0,
      blocked: [
        { requestId: 'r1', state: 'queued', reason: 'owner_unavailable' },
        { requestId: 'r2', state: 'queued', reason: 'not claimable' },
      ],
      nearCapacity: [],
    };
    const alert = queueAlert('personal', status);
    expect(alert).not.toBeNull();
    expect(alert!.startsWith('ALERT writer queue blocked source=personal: request r1 state=queued reason=owner_unavailable')).toBe(true);
    expect(alert!.includes('(+1 more)')).toBe(true);
  });

  test('C5: queueAlert backlog at threshold', () => {
    const status: WriterStatusRead = { ok: true, outstanding: 50, blocked: [], nearCapacity: [] };
    const alert = queueAlert('personal', status);
    expect(alert).not.toBeNull();
    expect(alert!.startsWith('ALERT writer queue backlog source=personal: 50 outstanding (alert at 50)')).toBe(true);
  });

  test('C6: queueAlert no backlog at 49', () => {
    const status: WriterStatusRead = { ok: true, outstanding: 49, blocked: [], nearCapacity: [] };
    expect(queueAlert('personal', status)).toBeNull();
  });

  test('C7: queueAlert near capacity', () => {
    const status: WriterStatusRead = {
      ok: true, outstanding: 0, blocked: [],
      nearCapacity: [{ scope: 'global', used: 45, limit: 50 }],
    };
    const alert = queueAlert('personal', status);
    expect(alert).not.toBeNull();
    expect(alert!.startsWith('ALERT writer queue near capacity source=personal: global outstanding 45/50')).toBe(true);
  });

  test('C8: createQueueGuard gate reads writerStatus once per source', async () => {
    let calls = 0;
    const brain: BrainClient = {
      async ensureSource() { return { ok: true }; },
      async putPage() { return { ok: true, pending: false }; },
      async getRevision() { return { ok: true, revision: 'r' }; },
      async counts(s, b, m) { return manifestCounts(s, b, m); },
      async writerStatus() { calls++; return { ok: true, outstanding: 0, blocked: [], nearCapacity: [] }; },
    };
    const guard = createQueueGuard(brain);
    await guard.gate('personal');
    await guard.gate('personal');
    await guard.gate('personal');
    expect(calls).toBe(1);
  });

  test('C9: createQueueGuard gate returns null when no writerStatus', async () => {
    const brain: BrainClient = {
      async ensureSource() { return { ok: true }; },
      async putPage() { return { ok: true, pending: false }; },
      async getRevision() { return { ok: true, revision: 'r' }; },
      async counts(s, b, m) { return manifestCounts(s, b, m); },
    };
    const guard = createQueueGuard(brain);
    expect(await guard.gate('personal')).toBeNull();
  });

  test('C10: createQueueGuard gate returns null when ok:false', async () => {
    const brain: BrainClient = {
      async ensureSource() { return { ok: true }; },
      async putPage() { return { ok: true, pending: false }; },
      async getRevision() { return { ok: true, revision: 'r' }; },
      async counts(s, b, m) { return manifestCounts(s, b, m); },
      async writerStatus() { return { ok: false, outstanding: 0, blocked: [], nearCapacity: [] }; },
    };
    const guard = createQueueGuard(brain);
    expect(await guard.gate('personal')).toBeNull();
  });

  test('C11: createQueueGuard trip forces fresh read', async () => {
    let calls = 0;
    const brain: BrainClient = {
      async ensureSource() { return { ok: true }; },
      async putPage() { return { ok: true, pending: false }; },
      async getRevision() { return { ok: true, revision: 'r' }; },
      async counts(s, b, m) { return manifestCounts(s, b, m); },
      async writerStatus() { calls++; return { ok: true, outstanding: 0, blocked: [], nearCapacity: [] }; },
    };
    const guard = createQueueGuard(brain);
    await guard.gate('personal');
    expect(calls).toBe(1);
    await guard.trip('personal');
    expect(calls).toBe(2);
  });
});

// ─── D. publishPage ───────────────────────────────────────────────────────────

describe('D. publishPage', () => {
  function makeInput(overrides: Partial<PublishInput> = {}): PublishInput {
    const stageDir = temp('pub-stage-');
    const canonicalPath = join(stageDir, 'out/alpha/note.md');
    return {
      brain: {} as BrainClient,
      source: 'personal',
      slug: 'alpha/note',
      canonicalPath,
      body: 'hello\n',
      stageDir,
      prior: undefined,
      manifest: { version: 1, files: {} },
      warnings: [],
      ...overrides,
    };
  }

  test('D1: revision_conflict then getRevision new revision then put ok', async () => {
    const puts: { revision?: string }[] = [];
    let getRevisionCalls = 0;
    let putCount = 0;
    const brain: BrainClient = {
      async ensureSource() { return { ok: true }; },
      async putPage(_source, _slug, _file, revision) {
        puts.push({ revision });
        putCount++;
        if (putCount === 1) return { ok: false, pending: false, code: 'revision_conflict', detail: 'exit 1, revision_conflict' };
        return { ok: true, pending: false, revision: 'new-rev' };
      },
      async getRevision() { getRevisionCalls++; return { ok: true, revision: 'new-rev' }; },
      async counts(s, b, m) { return manifestCounts(s, b, m); },
    };
    const input = makeInput({ brain });
    const result = await publishPage(input);
    expect(result.status).toBe('written');
    expect(puts).toHaveLength(2);
    expect(puts[1].revision).toBe('new-rev');
    expect(getRevisionCalls).toBe(1);
  });

  test('D2: revision_conflict, new revision, conflict again => skipped', async () => {
    const puts: { revision?: string }[] = [];
    const brain: BrainClient = {
      async ensureSource() { return { ok: true }; },
      async putPage(_source, _slug, _file, revision) {
        puts.push({ revision });
        return { ok: false, pending: false, code: 'revision_conflict', detail: 'exit 1, revision_conflict' };
      },
      async getRevision() { return { ok: true, revision: 'new-rev' }; },
      async counts(s, b, m) { return manifestCounts(s, b, m); },
    };
    const input = makeInput({ brain });
    const result = await publishPage(input);
    expect(result.status).toBe('skipped');
    expect(puts).toHaveLength(2);
    expect(input.warnings.some(w => w.includes('put failed alpha/note skipped (') && w.includes('revision_conflict'))).toBe(true);
  });

  test('D3: revision_conflict but getRevision returns same revision => skipped', async () => {
    const puts: { revision?: string }[] = [];
    const input = makeInput({ brain: {} as BrainClient });
    const brain: BrainClient = {
      async ensureSource() { return { ok: true }; },
      async putPage(_source, _slug, _file, revision) {
        puts.push({ revision });
        return { ok: false, pending: false, code: 'revision_conflict', detail: 'exit 1, revision_conflict' };
      },
      async getRevision() { return { ok: true, revision: 'old-rev' }; },
      async counts(s, b, m) { return manifestCounts(s, b, m); },
    };
    input.brain = brain;
    input.prior = { sha256: 'a', bot: 'alpha', source: 'personal', slug: 'alpha/note', output: input.canonicalPath, originRelpath: 'note.md', inBrain: true, revision: 'old-rev' };
    const result = await publishPage(input);
    expect(result.status).toBe('skipped');
    expect(puts).toHaveLength(1);
  });

  test('D3b: revision_conflict but getRevision fails => skipped', async () => {
    const puts: { revision?: string }[] = [];
    const brain: BrainClient = {
      async ensureSource() { return { ok: true }; },
      async putPage(_source, _slug, _file, revision) {
        puts.push({ revision });
        return { ok: false, pending: false, code: 'revision_conflict', detail: 'exit 1, revision_conflict' };
      },
      async getRevision() { return { ok: false }; },
      async counts(s, b, m) { return manifestCounts(s, b, m); },
    };
    const input = makeInput({ brain });
    const result = await publishPage(input);
    expect(result.status).toBe('skipped');
    expect(puts).toHaveLength(1);
  });

  test('D4: revision_required then new revision conflict => skipped', async () => {
    const puts: { revision?: string }[] = [];
    let putCount = 0;
    const brain: BrainClient = {
      async ensureSource() { return { ok: true }; },
      async putPage(_source, _slug, _file, revision) {
        puts.push({ revision });
        putCount++;
        if (putCount === 1) return { ok: false, pending: false, code: 'revision_required', detail: 'exit 1, revision_required' };
        return { ok: false, pending: false, code: 'revision_conflict', detail: 'exit 1, revision_conflict' };
      },
      async getRevision() { return { ok: true, revision: 'new-rev' }; },
      async counts(s, b, m) { return manifestCounts(s, b, m); },
    };
    const input = makeInput({ brain, prior: undefined });
    const result = await publishPage(input);
    expect(result.status).toBe('skipped');
    expect(puts).toHaveLength(2);
  });

  test('D5: queue_capacity twice then ok with injected sleep', async () => {
    const puts: { revision?: string }[] = [];
    const sleeps: number[] = [];
    let putCount = 0;
    const brain: BrainClient = {
      async ensureSource() { return { ok: true }; },
      async putPage(_source, _slug, _file, revision) {
        puts.push({ revision });
        putCount++;
        if (putCount <= 2) return { ok: false, pending: false, code: 'queue_capacity', detail: 'exit 1, queue_capacity' };
        return { ok: true, pending: false, revision: 'rev-ok' };
      },
      async getRevision() { return { ok: true, revision: 'rev-ok' }; },
      async counts(s, b, m) { return manifestCounts(s, b, m); },
    };
    const input = makeInput({
      brain,
      sleep: async (ms) => { sleeps.push(ms); },
      queueRetry: { attempts: 4, baseMs: 2000, maxMs: 30000 },
    });
    const result = await publishPage(input);
    expect(result.status).toBe('written');
    expect(puts).toHaveLength(3);
    expect(sleeps).toEqual([2000, 4000]);
  });

  test('D6: queue_capacity forever with custom queueRetry => failed', async () => {
    const puts: { revision?: string }[] = [];
    const sleeps: number[] = [];
    const brain: BrainClient = {
      async ensureSource() { return { ok: true }; },
      async putPage(_source, _slug, _file, revision) {
        puts.push({ revision });
        return { ok: false, pending: false, code: 'queue_capacity', detail: 'exit 1, queue_capacity' };
      },
      async getRevision() { return { ok: true, revision: 'r' }; },
      async counts(s, b, m) { return manifestCounts(s, b, m); },
    };
    const input = makeInput({
      brain,
      sleep: async (ms) => { sleeps.push(ms); },
      queueRetry: { attempts: 3, baseMs: 10, maxMs: 25 },
    });
    const result = await publishPage(input);
    expect(result.status).toBe('failed');
    expect(puts).toHaveLength(4);
    expect(sleeps).toEqual([10, 20, 25]);
    expect(input.warnings.some(w => w.startsWith('ALERT writer queue') && w.includes('queue_capacity'))).toBe(true);
    expect(input.warnings.some(w => w.includes('put failed alpha/note ('))).toBe(true);
  });

  test('D7: queue_capacity forever with guard trip alert in warnings', async () => {
    const puts: { revision?: string }[] = [];
    const sleeps: number[] = [];
    const brain: BrainClient = {
      async ensureSource() { return { ok: true }; },
      async putPage(_source, _slug, _file, revision) {
        puts.push({ revision });
        return { ok: false, pending: false, code: 'queue_capacity', detail: 'exit 1, queue_capacity' };
      },
      async getRevision() { return { ok: true, revision: 'r' }; },
      async counts(s, b, m) { return manifestCounts(s, b, m); },
    };
    const tripAlert = 'ALERT writer queue blocked source=personal: request r9 state=queued reason=owner_unavailable; puts to this source stop for this run';
    const guard: QueueGuard = {
      async gate() { return null; },
      async trip() { return tripAlert; },
    };
    const input = makeInput({
      brain,
      queue: guard,
      sleep: async (ms) => { sleeps.push(ms); },
      queueRetry: { attempts: 3, baseMs: 10, maxMs: 25 },
    });
    const result = await publishPage(input);
    expect(result.status).toBe('failed');
    expect(puts).toHaveLength(4);
    expect(input.warnings.filter(w => w === tripAlert)).toHaveLength(1);
  });

  test('D8: guard gate returns alert => zero puts, failed, alert once across two calls', async () => {
    const puts: { revision?: string }[] = [];
    const brain: BrainClient = {
      async ensureSource() { return { ok: true }; },
      async putPage(_source, _slug, _file, revision) {
        puts.push({ revision });
        return { ok: true, pending: false, revision: 'r' };
      },
      async getRevision() { return { ok: true, revision: 'r' }; },
      async counts(s, b, m) { return manifestCounts(s, b, m); },
    };
    const alertText = 'ALERT writer queue blocked source=personal: request r1 state=queued reason=owner_unavailable; puts to this source stop for this run';
    const guard: QueueGuard = {
      async gate() { return alertText; },
      async trip() { return alertText; },
    };
    const warnings: string[] = [];
    const input1 = makeInput({ brain, queue: guard, warnings });
    const r1 = await publishPage(input1);
    expect(r1.status).toBe('failed');
    expect(puts).toHaveLength(0);
    expect(warnings.filter(w => w === alertText)).toHaveLength(1);
    expect(warnings.some(w => w.includes('put failed alpha/note (writer queue stopped)'))).toBe(true);

    const input2 = makeInput({ brain, queue: guard, warnings });
    const r2 = await publishPage(input2);
    expect(r2.status).toBe('failed');
    expect(puts).toHaveLength(0);
    expect(warnings.filter(w => w === alertText)).toHaveLength(1);
  });

  test('D9: no guard and guard returning null both put normally', async () => {
    const puts: { revision?: string }[] = [];
    const brain: BrainClient = {
      async ensureSource() { return { ok: true }; },
      async putPage(_source, _slug, _file, revision) {
        puts.push({ revision });
        return { ok: true, pending: false, revision: 'r' };
      },
      async getRevision() { return { ok: true, revision: 'r' }; },
      async counts(s, b, m) { return manifestCounts(s, b, m); },
    };
    const input1 = makeInput({ brain });
    const r1 = await publishPage(input1);
    expect(r1.status).toBe('written');
    expect(puts).toHaveLength(1);

    const guard: QueueGuard = { async gate() { return null; }, async trip() { return null; } };
    const input2 = makeInput({ brain, queue: guard });
    const r2 = await publishPage(input2);
    expect(r2.status).toBe('written');
    expect(puts).toHaveLength(2);
  });
});

// ─── E. runLoader integration ─────────────────────────────────────────────────

describe('E. runLoader integration', () => {
  test('E1: blocked writerStatus => exitCode 1, zero puts, summary contains alert', async () => {
    const home = temp('loader-e1-');
    const share = join(home, 'share');
    writeFileSync(join(home, 'host.env'), 'GBRAIN_EXPECTED_HOST=test-host\n');
    const note = join(share, 'personalgrok/alpha/note.md');
    write(note, 'hello\n');
    const config = baseConfig(home, share);
    const brain: BrainClient = {
      async ensureSource() { return { ok: true }; },
      async putPage() { throw new Error('should not be called'); },
      async getRevision() { return { ok: true, revision: 'r' }; },
      async counts(s, b, m) { return manifestCounts(s, b, m); },
      async writerStatus() {
        return { ok: true, outstanding: 1, blocked: [{ requestId: 'r1', state: 'queued', reason: 'owner_unavailable' }], nearCapacity: [] };
      },
    };
    const result = await runLoader({ config, hostname: 'test-host', isMounted: () => true, brain, now: new Date('2026-11-11T00:00:00Z') });
    expect(result.exitCode).toBe(1);
    expect(result.summaryText).toContain('WARN ALERT writer queue blocked source=personal');
  });

  test('E2: healthy writerStatus => puts happen, exitCode 0', async () => {
    const home = temp('loader-e2-');
    const share = join(home, 'share');
    writeFileSync(join(home, 'host.env'), 'GBRAIN_EXPECTED_HOST=test-host\n');
    const note = join(share, 'personalgrok/alpha/note.md');
    write(note, 'hello\n');
    const config = baseConfig(home, share);
    let putCount = 0;
    const brain: BrainClient = {
      async ensureSource() { return { ok: true }; },
      async putPage() { putCount++; return { ok: true, pending: false, revision: 'rev1' }; },
      async getRevision() { return { ok: true, revision: 'rev1' }; },
      async counts(s, b, m) { return manifestCounts(s, b, m); },
      async writerStatus() {
        return { ok: true, outstanding: 0, blocked: [], nearCapacity: [] };
      },
    };
    const result = await runLoader({ config, hostname: 'test-host', isMounted: () => true, brain, now: new Date('2026-11-11T00:00:00Z') });
    expect(result.exitCode).toBe(0);
    expect(putCount).toBeGreaterThan(0);
  });

  test('E3: revision_conflict end to end => manifest revision is rev2', async () => {
    const home = temp('loader-e3-');
    const share = join(home, 'share');
    writeFileSync(join(home, 'host.env'), 'GBRAIN_EXPECTED_HOST=test-host\n');
    const note = join(share, 'personalgrok/alpha/note.md');
    write(note, 'first text\n');
    const config = baseConfig(home, share);

    // First run: writes successfully with rev1
    let putCount = 0;
    let phase: 'first' | 'second' = 'first';
    const brain: BrainClient = {
      async ensureSource() { return { ok: true }; },
      async putPage(_source, _slug, _file, revision) {
        putCount++;
        if (phase === 'second') {
          if (revision === 'rev1') return { ok: false, pending: false, code: 'revision_conflict', detail: 'exit 1, revision_conflict' };
          return { ok: true, pending: false, revision: 'rev2' };
        }
        return { ok: true, pending: false, revision: 'rev1' };
      },
      async getRevision() { return { ok: true, revision: 'rev2' }; },
      async counts(s, b, m) { return manifestCounts(s, b, m); },
      async writerStatus() {
        return { ok: true, outstanding: 0, blocked: [], nearCapacity: [] };
      },
    };

    const first = await runLoader({ config, hostname: 'test-host', isMounted: () => true, brain, now: new Date('2026-11-11T00:00:00Z') });
    expect(first.exitCode).toBe(0);

    // Change file and run again with conflict
    phase = 'second';
    write(note, 'second text\n');
    const second = await runLoader({ config, hostname: 'test-host', isMounted: () => true, brain, now: new Date('2026-11-11T01:00:00Z') });
    expect(second.exitCode).toBe(0);
    const manifest = readManifest(config.statePath);
    expect(manifest.files[note]?.revision).toBe('rev2');
  });
});
