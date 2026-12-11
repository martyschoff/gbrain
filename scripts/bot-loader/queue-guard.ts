import type { BrainClient, WriterStatusRead } from './gbrain-client.ts';

export const OUTSTANDING_ALERT = 50;

export const QUEUE_RETRY = { attempts: 4, baseMs: 2000, maxMs: 30000 };

export type QueueRetry = { attempts: number; baseMs: number; maxMs: number };

/** Exponential backoff. retry is 0-based. */
export function backoffMs(retry: number, opts: QueueRetry = QUEUE_RETRY): number {
  return Math.min(opts.maxMs, opts.baseMs * 2 ** retry);
}

/** Sleep for the given number of milliseconds. */
export function sleepMs(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/** null when the writer looks healthy. Otherwise one line starting with `ALERT writer queue `. */
export function queueAlert(source: string, status: WriterStatusRead, threshold = OUTSTANDING_ALERT): string | null {
  if (status.blocked.length > 0) {
    const first = status.blocked[0]!;
    const extra = status.blocked.length > 1 ? ` (+${status.blocked.length - 1} more)` : '';
    return `ALERT writer queue blocked source=${source}: request ${first.requestId} state=${first.state} reason=${first.reason}${extra}; puts to this source stop for this run`;
  }
  if (status.outstanding >= threshold) {
    return `ALERT writer queue backlog source=${source}: ${status.outstanding} outstanding (alert at ${threshold}); puts to this source stop for this run`;
  }
  if (status.nearCapacity.length > 0) {
    const first = status.nearCapacity[0]!;
    return `ALERT writer queue near capacity source=${source}: ${first.scope} outstanding ${first.used}/${first.limit}; puts to this source stop for this run`;
  }
  return null;
}

export interface QueueGuard {
  /** First call per source reads writer status once and caches the answer for the run. Returns the alert text or null. A missing writerStatus method, or ok:false, returns null (advisory only). */
  gate(source: string): Promise<string | null>;
  /** Forced fresh read, used after queue_capacity retries ran out. Caches and returns the alert text or null. */
  trip(source: string): Promise<string | null>;
}

export function createQueueGuard(brain: BrainClient, threshold = OUTSTANDING_ALERT): QueueGuard {
  const cache = new Map<string, string | null>();

  async function read(source: string): Promise<string | null> {
    if (!brain.writerStatus) return null;
    const status = await brain.writerStatus(source);
    if (!status.ok) return null;
    return queueAlert(source, status, threshold);
  }

  return {
    async gate(source: string): Promise<string | null> {
      if (cache.has(source)) return cache.get(source)!;
      const alert = await read(source);
      cache.set(source, alert);
      return alert;
    },
    async trip(source: string): Promise<string | null> {
      const alert = await read(source);
      cache.set(source, alert);
      return alert;
    },
  };
}
