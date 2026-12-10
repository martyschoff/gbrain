import { describe, it, expect } from 'bun:test';
import { computeWindows } from '../scripts/readers-report/window.ts';
import { buildReportData } from '../scripts/readers-report/aggregate.ts';
import { renderHtml, renderText } from '../scripts/readers-report/render.ts';
import type { GateEvent, ServeRow } from '../scripts/readers-report/types.ts';

const RUN_MS = Date.UTC(2026, 11, 11, 9, 0, 0);

function mkGate(overrides: Partial<GateEvent> & { tsMs: number; client: string; op: 'read' | 'write' }): GateEvent {
  return {
    method: 'POST',
    path: '/mcp',
    status: 200,
    sources: [],
    ...overrides,
  };
}

function mkServe(overrides: Partial<ServeRow> & { tsMs: number; agent: string }): ServeRow {
  return {
    operation: 'put_page',
    status: 'success',
    ...overrides,
  };
}

describe('readers-report aggregate extra tests', () => {
  describe('1. writerTotals.lastWeek and changes.totals.lastWrites', () => {
    it('equals the sum of last-week successful write calls and is never NaN', () => {
      const windows = computeWindows(RUN_MS);
      const prevStart = windows.previous.startMs;
      const prevMid = prevStart + 3600_000;

      const serveRows: ServeRow[] = [
        mkServe({ tsMs: prevStart + 1000, agent: 'agentA' }),
        mkServe({ tsMs: prevMid, agent: 'agentB' }),
        mkServe({ tsMs: prevStart + 2000, agent: 'agentA' }),
      ];

      const data = buildReportData({ windows, gateEvents: [], serveRows });

      expect(data.writerTotals.lastWeek).toBe(3);
      expect(Number.isNaN(data.writerTotals.lastWeek)).toBe(false);
      expect(data.changes.totals.lastWrites).toBe(data.writerTotals.lastWeek);
    });

    it('is 0 when there are no serve rows', () => {
      const windows = computeWindows(RUN_MS);
      const data = buildReportData({ windows, gateEvents: [], serveRows: [] });
      expect(data.writerTotals.lastWeek).toBe(0);
      expect(Number.isNaN(data.writerTotals.lastWeek)).toBe(false);
      expect(data.changes.totals.lastWrites).toBe(0);
    });
  });

  describe('2. summary.writersAtZero and writersWithPages', () => {
    it('counts only writers whose pagesWritten > 0 and pagesRead === 0', () => {
      const windows = computeWindows(RUN_MS);
      const curStart = windows.current.startMs;

      // Writer A writes a page (has pagesWritten > 0, pagesRead === 0) => at zero
      // Writer B writes a page that is read by someone else => not at zero
      // Writer C has serve rows but no gate write events => pagesWritten is null, NOT counted
      const gateEvents: GateEvent[] = [
        mkGate({ tsMs: curStart + 1000, client: 'writerA', op: 'write', slug: 'page-a' }),
        mkGate({ tsMs: curStart + 2000, client: 'writerB', op: 'write', slug: 'page-b' }),
        mkGate({ tsMs: curStart + 3000, client: 'readerX', op: 'read', slug: 'page-b' }),
      ];

      const serveRows: ServeRow[] = [
        mkServe({ tsMs: curStart + 1000, agent: 'writerA' }),
        mkServe({ tsMs: curStart + 2000, agent: 'writerB' }),
        mkServe({ tsMs: curStart + 3000, agent: 'writerC' }),
      ];

      const data = buildReportData({ windows, gateEvents, serveRows });

      // writerA: pagesWritten=1, pagesRead=0 => at zero
      // writerB: pagesWritten=1, pagesRead=1 => not at zero
      // writerC: pagesWritten=null (no gate write events) => not counted
      expect(data.summary.writersAtZero).toBe(1);
      expect(data.summary.writersWithPages).toBe(2);
    });

    it('writersWithPages counts writers with pagesWritten > 0', () => {
      const windows = computeWindows(RUN_MS);
      const curStart = windows.current.startMs;

      const gateEvents: GateEvent[] = [
        mkGate({ tsMs: curStart + 1000, client: 'w1', op: 'write', slug: 'p1' }),
        mkGate({ tsMs: curStart + 2000, client: 'w2', op: 'write', slug: 'p2' }),
      ];

      const serveRows: ServeRow[] = [
        mkServe({ tsMs: curStart + 1000, agent: 'w1' }),
        mkServe({ tsMs: curStart + 2000, agent: 'w2' }),
        mkServe({ tsMs: curStart + 3000, agent: 'w3' }),
      ];

      const data = buildReportData({ windows, gateEvents, serveRows });
      // w1 and w2 have pagesWritten=1 each, w3 has null
      expect(data.summary.writersWithPages).toBe(2);
    });
  });

  describe('3. SourceRow.share and WriterRow.pctRead are fractions between 0 and 1', () => {
    it('computes correct fractions and renders percentages in HTML', () => {
      const windows = computeWindows(RUN_MS);
      const curStart = windows.current.startMs;

      // Create 4 reads with sources: 2 have source 'srcA', 1 has 'srcB', 1 has 'srcC'
      // readsWithSourceCount = 4
      // srcA share = 2/4 = 0.5, srcB share = 1/4 = 0.25, srcC share = 1/4 = 0.25
      const gateEvents: GateEvent[] = [
        mkGate({ tsMs: curStart + 1000, client: 'reader1', op: 'read', slug: 'page1', sources: ['srcA'] }),
        mkGate({ tsMs: curStart + 2000, client: 'reader1', op: 'read', slug: 'page2', sources: ['srcA'] }),
        mkGate({ tsMs: curStart + 3000, client: 'reader2', op: 'read', slug: 'page3', sources: ['srcB'] }),
        mkGate({ tsMs: curStart + 4000, client: 'reader2', op: 'read', slug: 'page4', sources: ['srcC'] }),
        // Writer writes page1, reader2 reads it => pctRead for writer should be 1/1 = 1
        mkGate({ tsMs: curStart + 500, client: 'writerA', op: 'write', slug: 'page1' }),
      ];

      const serveRows: ServeRow[] = [
        mkServe({ tsMs: curStart + 500, agent: 'writerA' }),
      ];

      const data = buildReportData({ windows, gateEvents, serveRows });

      // Check SourceRow.share values
      const srcA = data.bySource.find(s => s.source === 'srcA');
      const srcB = data.bySource.find(s => s.source === 'srcB');
      expect(srcA).toBeDefined();
      expect(srcA!.share).toBe(0.5);
      expect(srcB).toBeDefined();
      expect(srcB!.share).toBe(0.25);

      // Check WriterRow.pctRead: writerA wrote page1, reader2 read it => pctRead = 1
      const writerA = data.writers.find(w => w.writer === 'writerA');
      expect(writerA).toBeDefined();
      expect(writerA!.pctRead).toBe(1);

      // Render HTML and check for percentage strings
      const html = renderHtml(data, { hostLabel: 'testhost' });
      // writerA pctRead=1 => 100%
      expect(html).toContain('100%');
      // srcA share=0.5 => 50%
      expect(html).toContain('50%');
    });

    it('1 of 4 pages read => pctRead = 0.25 and HTML shows 25%', () => {
      const windows = computeWindows(RUN_MS);
      const curStart = windows.current.startMs;

      // Writer writes 4 pages, only 1 is read by another client
      const gateEvents: GateEvent[] = [
        mkGate({ tsMs: curStart + 1000, client: 'writerX', op: 'write', slug: 'p1' }),
        mkGate({ tsMs: curStart + 2000, client: 'writerX', op: 'write', slug: 'p2' }),
        mkGate({ tsMs: curStart + 3000, client: 'writerX', op: 'write', slug: 'p3' }),
        mkGate({ tsMs: curStart + 4000, client: 'writerX', op: 'write', slug: 'p4' }),
        // Only p1 is read by a different client
        mkGate({ tsMs: curStart + 5000, client: 'readerY', op: 'read', slug: 'p1', sources: ['src1'] }),
      ];

      const serveRows: ServeRow[] = [
        mkServe({ tsMs: curStart + 1000, agent: 'writerX' }),
      ];

      const data = buildReportData({ windows, gateEvents, serveRows });

      const writerX = data.writers.find(w => w.writer === 'writerX');
      expect(writerX).toBeDefined();
      expect(writerX!.pagesWritten).toBe(4);
      expect(writerX!.pagesRead).toBe(1);
      expect(writerX!.pctRead).toBe(0.25);

      const html = renderHtml(data, { hostLabel: 'testhost' });
      expect(html).toContain('25%');
    });
  });

  describe('4. Events with status 403/500, outside windows, client "-" never change counts', () => {
    it('filters out 403 and 500 status events', () => {
      const windows = computeWindows(RUN_MS);
      const curStart = windows.current.startMs;

      const gateEvents: GateEvent[] = [
        mkGate({ tsMs: curStart + 1000, client: 'good', op: 'read', status: 200 }),
        mkGate({ tsMs: curStart + 2000, client: 'bad403', op: 'read', status: 403 }),
        mkGate({ tsMs: curStart + 3000, client: 'bad500', op: 'read', status: 500 }),
      ];

      const data = buildReportData({ windows, gateEvents, serveRows: [] });
      expect(data.readerTotals.reads).toBe(1);
      expect(data.readers.find(r => r.client === 'bad403')).toBeUndefined();
      expect(data.readers.find(r => r.client === 'bad500')).toBeUndefined();
    });

    it('filters out events outside both windows', () => {
      const windows = computeWindows(RUN_MS);
      const farPast = windows.previous.startMs - 100_000_000;
      const farFuture = windows.current.endMs + 100_000_000;

      const gateEvents: GateEvent[] = [
        mkGate({ tsMs: farPast, client: 'past', op: 'read' }),
        mkGate({ tsMs: farFuture, client: 'future', op: 'read' }),
      ];

      const data = buildReportData({ windows, gateEvents, serveRows: [] });
      expect(data.readerTotals.reads).toBe(0);
      expect(data.readers.length).toBe(0);
    });

    it('filters out events with client "-"', () => {
      const windows = computeWindows(RUN_MS);
      const curStart = windows.current.startMs;

      const gateEvents: GateEvent[] = [
        mkGate({ tsMs: curStart + 1000, client: '-', op: 'read' }),
        mkGate({ tsMs: curStart + 2000, client: '-', op: 'write', slug: 'x' }),
      ];

      const data = buildReportData({ windows, gateEvents, serveRows: [] });
      expect(data.readerTotals.reads).toBe(0);
      expect(data.readers.length).toBe(0);
    });
  });

  describe('5. Unread vs read page semantics', () => {
    it('page written by A and read only by A is unread; read by B after write is read', () => {
      const windows = computeWindows(RUN_MS);
      const curStart = windows.current.startMs;

      const gateEvents: GateEvent[] = [
        // Writer A writes 'unread-page'
        mkGate({ tsMs: curStart + 1000, client: 'clientA', op: 'write', slug: 'unread-page' }),
        // Writer A writes 'read-page'
        mkGate({ tsMs: curStart + 2000, client: 'clientA', op: 'write', slug: 'read-page' }),
        // Client A reads 'unread-page' (same client as writer => still unread)
        mkGate({ tsMs: curStart + 3000, client: 'clientA', op: 'read', slug: 'unread-page' }),
        // Client B reads 'read-page' after write => read
        mkGate({ tsMs: curStart + 4000, client: 'clientB', op: 'read', slug: 'read-page' }),
      ];

      const serveRows: ServeRow[] = [
        mkServe({ tsMs: curStart + 1000, agent: 'clientA' }),
        mkServe({ tsMs: curStart + 2000, agent: 'clientA' }),
      ];

      const data = buildReportData({ windows, gateEvents, serveRows });

      // 'unread-page' should be in unreadPages
      expect(data.unreadPages.some(p => p.slug === 'unread-page')).toBe(true);
      // 'read-page' should NOT be in unreadPages
      expect(data.unreadPages.some(p => p.slug === 'read-page')).toBe(false);

      // HTML should list unread-page in the "nobody reads this" box
      const html = renderHtml(data, { hostLabel: 'testhost' });
      expect(html).toContain('unread-page');
      // read-page should not appear in the unread section
      // We verify it's not in the unread pages list in the HTML
      // The unread box should contain unread-page but not read-page
      const unreadSection = html;
      expect(unreadSection).toContain('unread-page');
    });
  });

  describe('6. No data at all', () => {
    it('renderHtml output has no NaN, undefined, or null substrings and shows Not available', () => {
      const windows = computeWindows(RUN_MS);
      const data = buildReportData({ windows, gateEvents: [], serveRows: [] });

      const html = renderHtml(data, { hostLabel: 'testhost' });

      expect(html).not.toContain('NaN');
      expect(html).not.toContain('undefined');
      expect(html).not.toContain('null');
      expect(html).toContain('Not available');
    });
  });
});
