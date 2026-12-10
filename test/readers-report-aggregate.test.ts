import { describe, it, expect } from 'bun:test';
import { buildReportData } from '../scripts/readers-report/aggregate.ts';
import { computeWindows } from '../scripts/readers-report/window.ts';
import type { GateEvent, ServeRow } from '../scripts/readers-report/types.ts';

describe('aggregate', () => {
  const runMs = Date.UTC(2026, 11, 11, 9, 0, 0);
  const windows = computeWindows(runMs);
  const { current, previous } = windows;

  const makeGateEvent = (overrides: Partial<GateEvent> = {}): GateEvent => ({
    tsMs: current.startMs + 1000,
    method: 'GET',
    path: '/test',
    client: 'test-client',
    status: 200,
    op: 'read',
    sources: [],
    ...overrides,
  });

  const makeServeRow = (overrides: Partial<ServeRow> = {}): ServeRow => ({
    tsMs: current.startMs + 1000,
    agent: 'test-agent',
    operation: 'remember',
    status: 'success',
    ...overrides,
  });

  it('empty input produces all-zero result with no NaN', () => {
    const result = buildReportData({ windows, gateEvents: [], serveRows: [] });
    expect(result.summary.reads).toBe(0);
    expect(result.summary.readsDelta).toBeNull();
    expect(result.summary.readers).toBe(0);
    expect(result.summary.readersDelta).toBeNull();
    expect(result.summary.writeCalls).toBe(0);
    expect(result.summary.writeCallsDelta).toBeNull();
    expect(result.availability.reads).toBe(false);
    expect(result.availability.previousReads).toBe(false);
    expect(result.availability.writes).toBe(false);
    expect(result.availability.previousWrites).toBe(false);
    expect(result.availability.pageSlugs).toBe(false);
    expect(result.availability.sources).toBe(false);
    expect(result.availability.writtenPages).toBe(false);
    expect(result.readers).toEqual([]);
    expect(result.writers).toEqual([]);
    expect(result.topPages).toEqual([]);
    expect(result.bySource).toEqual([]);
    expect(result.unreadPages).toEqual([]);
    expect(result.unreadTotal).toBe(0);
  });

  it('computes reader numbers and deltas correctly', () => {
    const events = [
      makeGateEvent({ client: 'alice', tsMs: current.startMs + 1000 }),
      makeGateEvent({ client: 'alice', tsMs: current.startMs + 2000 }),
      makeGateEvent({ client: 'bob', tsMs: current.startMs + 3000 }),
      makeGateEvent({ client: 'alice', tsMs: previous.startMs + 1000 }),
      makeGateEvent({ client: 'charlie', tsMs: previous.startMs + 2000 }),
    ];
    const result = buildReportData({ windows, gateEvents: events, serveRows: [] });
    
    expect(result.availability.reads).toBe(true);
    expect(result.availability.previousReads).toBe(true);
    expect(result.readerTotals.reads).toBe(3);
    expect(result.readerTotals.lastWeek).toBe(2);
    expect(result.readerTotals.delta).toBe(1);
    expect(result.readerTotals.clientsThisWeek).toBe(2);
    expect(result.readerTotals.clientsLastWeek).toBe(2);
    
    const alice = result.readers.find(r => r.client === 'alice');
    expect(alice?.reads).toBe(2);
    expect(alice?.lastWeek).toBe(1);
    expect(alice?.delta).toBe(1);
    expect(alice?.isNew).toBe(false);
    expect(alice?.isSilent).toBe(false);
    
    const bob = result.readers.find(r => r.client === 'bob');
    expect(bob?.reads).toBe(1);
    expect(bob?.lastWeek).toBe(0);
    expect(bob?.isNew).toBe(true);
    
    const charlie = result.readers.find(r => r.client === 'charlie');
    expect(charlie?.reads).toBe(0);
    expect(charlie?.lastWeek).toBe(1);
    expect(charlie?.isSilent).toBe(true);
  });

  it('previous-week-missing => deltas null and no new/silent flags', () => {
    const events = [
      makeGateEvent({ client: 'alice', tsMs: current.startMs + 1000 }),
      makeGateEvent({ client: 'bob', tsMs: current.startMs + 2000 }),
    ];
    const result = buildReportData({ windows, gateEvents: events, serveRows: [] });
    
    expect(result.availability.previousReads).toBe(false);
    expect(result.readerTotals.delta).toBeNull();
    expect(result.summary.readsDelta).toBeNull();
    expect(result.summary.readersDelta).toBeNull();
    
    const alice = result.readers.find(r => r.client === 'alice');
    expect(alice?.isNew).toBe(false);
    expect(alice?.isSilent).toBe(false);
  });

  it('events outside windows ignored', () => {
    const events = [
      makeGateEvent({ client: 'alice', tsMs: current.startMs - 1000 }),
      makeGateEvent({ client: 'bob', tsMs: current.endMs }),
      makeGateEvent({ client: 'charlie', tsMs: current.startMs + 1000 }),
    ];
    const result = buildReportData({ windows, gateEvents: events, serveRows: [] });
    
    expect(result.readerTotals.reads).toBe(1);
    expect(result.readers.length).toBe(1);
    expect(result.readers[0].client).toBe('charlie');
  });

  it('client "-" ignored for per-client numbers', () => {
    const events = [
      makeGateEvent({ client: '-', tsMs: current.startMs + 1000 }),
      makeGateEvent({ client: '-', tsMs: current.startMs + 2000 }),
      makeGateEvent({ client: 'alice', tsMs: current.startMs + 3000 }),
    ];
    const result = buildReportData({ windows, gateEvents: events, serveRows: [] });
    
    expect(result.readerTotals.reads).toBe(1);
    expect(result.readers.length).toBe(1);
    expect(result.readers[0].client).toBe('alice');
  });

  it('display names applied', () => {
    const events = [
      makeGateEvent({ client: 'alice', tsMs: current.startMs + 1000 }),
    ];
    const result = buildReportData({ 
      windows, 
      gateEvents: events, 
      serveRows: [],
      displayNames: { alice: 'Alice Smith' }
    });
    
    expect(result.readers[0].display).toBe('Alice Smith');
  });

  it('reads by day sums correctly', () => {
    const events = [
      makeGateEvent({ client: 'alice', tsMs: current.days[0].startMs + 1000 }),
      makeGateEvent({ client: 'alice', tsMs: current.days[0].startMs + 2000 }),
      makeGateEvent({ client: 'bob', tsMs: current.days[1].startMs + 1000 }),
    ];
    const result = buildReportData({ windows, gateEvents: events, serveRows: [] });
    
    expect(result.readsByDay.total).toBe(3);
    expect(result.readsByDay.perDay[0]).toBe(2);
    expect(result.readsByDay.perDay[1]).toBe(1);
  });

  it('per-client per-day computed correctly', () => {
    const events = [
      makeGateEvent({ client: 'alice', tsMs: current.days[0].startMs + 1000 }),
      makeGateEvent({ client: 'alice', tsMs: current.days[1].startMs + 1000 }),
      makeGateEvent({ client: 'bob', tsMs: current.days[0].startMs + 1000 }),
    ];
    const result = buildReportData({ windows, gateEvents: events, serveRows: [] });
    
    const aliceRow = result.readsByClientDay.find(r => r.client === 'alice');
    expect(aliceRow?.total).toBe(2);
    expect(aliceRow?.perDay[0]).toBe(1);
    expect(aliceRow?.perDay[1]).toBe(1);
    
    const bobRow = result.readsByClientDay.find(r => r.client === 'bob');
    expect(bobRow?.total).toBe(1);
    expect(bobRow?.perDay[0]).toBe(1);
  });

  it('top pages ordering and tie-breaks', () => {
    const events = [
      makeGateEvent({ client: 'alice', tsMs: current.startMs + 1000, slug: 'page-a' }),
      makeGateEvent({ client: 'bob', tsMs: current.startMs + 2000, slug: 'page-a' }),
      makeGateEvent({ client: 'alice', tsMs: current.startMs + 3000, slug: 'page-b' }),
      makeGateEvent({ client: 'charlie', tsMs: current.startMs + 4000, slug: 'page-c' }),
    ];
    const result = buildReportData({ windows, gateEvents: events, serveRows: [] });
    
    expect(result.topPages.length).toBe(3);
    expect(result.topPages[0].slug).toBe('page-a');
    expect(result.topPages[0].reads).toBe(2);
    expect(result.topPages[0].readers).toBe(2);
    expect(result.topPages[1].slug).toBe('page-b');
    expect(result.topPages[1].reads).toBe(1);
    expect(result.topPages[2].slug).toBe('page-c');
  });

  it('reads without slug counted', () => {
    const events = [
      makeGateEvent({ client: 'alice', tsMs: current.startMs + 1000 }),
      makeGateEvent({ client: 'bob', tsMs: current.startMs + 2000 }),
      makeGateEvent({ client: 'charlie', tsMs: current.startMs + 3000, slug: 'page-a' }),
    ];
    const result = buildReportData({ windows, gateEvents: events, serveRows: [] });
    
    expect(result.readsWithoutSlug).toBe(2);
    expect(result.topPages.length).toBe(1);
  });

  it('sources shares incl. multi-source event', () => {
    const events = [
      makeGateEvent({ client: 'alice', tsMs: current.startMs + 1000, sources: ['web', 'mobile'] }),
      makeGateEvent({ client: 'bob', tsMs: current.startMs + 2000, sources: ['web'] }),
      makeGateEvent({ client: 'charlie', tsMs: current.startMs + 3000, sources: [] }),
    ];
    const result = buildReportData({ windows, gateEvents: events, serveRows: [] });
    
    expect(result.readsWithoutSource).toBe(1);
    expect(result.bySource.length).toBe(2);
    expect(result.bySource[0].source).toBe('web');
    expect(result.bySource[0].reads).toBe(2);
    expect(result.bySource[0].share).toBe(1);
    expect(result.bySource[1].source).toBe('mobile');
    expect(result.bySource[1].reads).toBe(1);
    expect(result.bySource[1].share).toBe(0.5);
  });

  it('writers from serve rows (failed statuses and read tools not counted)', () => {
    const rows = [
      makeServeRow({ agent: 'writer1', operation: 'remember', status: 'success' }),
      makeServeRow({ agent: 'writer1', operation: 'remember', status: 'success' }),
      makeServeRow({ agent: 'writer2', operation: 'recall', status: 'success' }),
      makeServeRow({ agent: 'writer3', operation: 'remember', status: 'error' }),
      makeServeRow({ agent: 'writer4', operation: 'put_page', status: 'success_with_warnings' }),
    ];
    const result = buildReportData({ windows, gateEvents: [], serveRows: rows });
    
    expect(result.availability.writes).toBe(true);
    expect(result.summary.writeCalls).toBe(3);
    expect(result.writers.length).toBe(2);
    
    const writer1 = result.writers.find(w => w.writer === 'writer1');
    expect(writer1?.writeCalls).toBe(2);
    
    const writer4 = result.writers.find(w => w.writer === 'writer4');
    expect(writer4?.writeCalls).toBe(1);
  });

  it('written-and-read semantics: read before write not counted', () => {
    const gateEvents = [
      makeGateEvent({ client: 'reader', tsMs: current.startMs + 1000, op: 'read', slug: 'page-a' }),
      makeGateEvent({ client: 'writer', tsMs: current.startMs + 2000, op: 'write', slug: 'page-a' }),
    ];
    const result = buildReportData({ windows, gateEvents, serveRows: [] });
    
    expect(result.summary.pagesWritten).toBe(1);
    expect(result.summary.pagesWrittenAndRead).toBe(0);
    expect(result.unreadTotal).toBe(1);
  });

  it('written-and-read semantics: read by the writer itself not counted', () => {
    const gateEvents = [
      makeGateEvent({ client: 'writer', tsMs: current.startMs + 1000, op: 'write', slug: 'page-a' }),
      makeGateEvent({ client: 'writer', tsMs: current.startMs + 2000, op: 'read', slug: 'page-a' }),
    ];
    const result = buildReportData({ windows, gateEvents, serveRows: [] });
    
    expect(result.summary.pagesWritten).toBe(1);
    expect(result.summary.pagesWrittenAndRead).toBe(0);
  });

  it('written-and-read semantics: read by another client counted', () => {
    const gateEvents = [
      makeGateEvent({ client: 'writer', tsMs: current.startMs + 1000, op: 'write', slug: 'page-a' }),
      makeGateEvent({ client: 'reader', tsMs: current.startMs + 2000, op: 'read', slug: 'page-a' }),
    ];
    const result = buildReportData({ windows, gateEvents, serveRows: [] });
    
    expect(result.summary.pagesWritten).toBe(1);
    expect(result.summary.pagesWrittenAndRead).toBe(1);
    expect(result.unreadTotal).toBe(0);
  });

  it('written-and-read semantics: read outside the window not counted', () => {
    const gateEvents = [
      makeGateEvent({ client: 'writer', tsMs: current.startMs + 1000, op: 'write', slug: 'page-a' }),
      makeGateEvent({ client: 'reader', tsMs: current.endMs + 1000, op: 'read', slug: 'page-a' }),
    ];
    const result = buildReportData({ windows, gateEvents, serveRows: [] });
    
    expect(result.summary.pagesWritten).toBe(1);
    expect(result.summary.pagesWrittenAndRead).toBe(0);
  });

  it('unreadPages cap 15 with unreadTotal', () => {
    const gateEvents: GateEvent[] = [];
    for (let i = 0; i < 20; i++) {
      gateEvents.push(
        makeGateEvent({ 
          client: `writer${i}`, 
          tsMs: current.startMs + i * 1000, 
          op: 'write', 
          slug: `page-${i}` 
        })
      );
    }
    const result = buildReportData({ windows, gateEvents, serveRows: [] });
    
    expect(result.unreadTotal).toBe(20);
    expect(result.unreadPages.length).toBe(15);
  });

  it('previous-week-missing => no new/silent flags for writers', () => {
    const rows = [
      makeServeRow({ agent: 'writer1', operation: 'remember', status: 'success' }),
    ];
    const result = buildReportData({ windows, gateEvents: [], serveRows: rows });
    
    expect(result.availability.previousWrites).toBe(false);
    expect(result.summary.writeCallsDelta).toBeNull();
    expect(result.writers[0].isNew).toBe(false);
  });

  it('changes computed correctly', () => {
    const gateEvents = [
      makeGateEvent({ client: 'alice', tsMs: current.startMs + 1000 }),
      makeGateEvent({ client: 'bob', tsMs: current.startMs + 2000 }),
      makeGateEvent({ client: 'alice', tsMs: previous.startMs + 1000 }),
      makeGateEvent({ client: 'charlie', tsMs: previous.startMs + 2000 }),
    ];
    const result = buildReportData({ windows, gateEvents, serveRows: [] });
    
    expect(result.changes.newReaders.length).toBe(1);
    expect(result.changes.newReaders[0].display).toBe('bob');
    expect(result.changes.wentSilent.length).toBe(1);
    expect(result.changes.wentSilent[0].display).toBe('charlie');
    expect(result.changes.totals.reads).toBe(2);
    expect(result.changes.totals.lastReads).toBe(2);
    expect(result.changes.totals.readsDelta).toBe(0);
  });

  it('notes copied from input with defaults', () => {
    const result1 = buildReportData({ 
      windows, 
      gateEvents: [], 
      serveRows: [],
      notes: { undatedGateLines: 5, ignoredGateLines: 3, ignoredServeLines: 2 }
    });
    expect(result1.notes.undatedGateLines).toBe(5);
    expect(result1.notes.ignoredGateLines).toBe(3);
    expect(result1.notes.ignoredServeLines).toBe(2);
    
    const result2 = buildReportData({ windows, gateEvents: [], serveRows: [] });
    expect(result2.notes.undatedGateLines).toBe(0);
    expect(result2.notes.ignoredGateLines).toBe(0);
    expect(result2.notes.ignoredServeLines).toBe(0);
  });
});
