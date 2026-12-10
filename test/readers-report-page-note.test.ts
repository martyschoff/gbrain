import { describe, it, expect } from 'bun:test';
import type { ReportData } from '../scripts/readers-report/report-data.ts';
import { renderHtml, renderText } from '../scripts/readers-report/render.ts';

const SENTENCE = "Searches don't name a page, so search reads are not counted here.";

function baseData(overrides: Partial<ReportData> = {}): ReportData {
  return {
    availability: {
      reads: true,
      writes: true,
      pageSlugs: true,
      sources: true,
      writtenPages: true,
      previousReads: false,
      previousWrites: false,
    },
    summary: {
      reads: 100,
      readsDelta: 10,
      readers: 5,
      readersDelta: 1,
      writeCalls: 20,
      writeCallsDelta: 3,
      pagesWritten: 8,
      pagesWrittenAndRead: 5,
      writersWithPages: 4,
      writersAtZero: 1,
    },
    readers: [],
    readerTotals: { reads: 100, lastWeek: 90, clientsThisWeek: 5, clientsLastWeek: 4, delta: 10 },
    readsByDay: { perDay: [10, 20, 30, 15, 25], total: 100 },
    readsByClientDay: [],
    topPages: [{ slug: 'alpha', reads: 50, readers: 3 }],
    readsWithoutSlug: 12,
    bySource: [{ source: 'gate', reads: 80, share: 0.8 }],
    readsWithoutSource: 5,
    writers: [],
    writerTotals: { writeCalls: 20 },
    unreadTotal: 0,
    unreadPages: [],
    changes: {
      newReaders: [],
      wentSilent: [],
      newWriters: [],
      totals: { reads: 100, lastReads: 90, readsDelta: 10, writes: 20, lastWrites: 17, writesDelta: 3 },
    },
    windows: {
      current: {
        rangeLabelYear: '2025-W01',
        days: [
          { dow: 'Mon', dom: '6', partial: false },
          { dow: 'Tue', dom: '7', partial: false },
          { dow: 'Wed', dom: '8', partial: false },
          { dow: 'Thu', dom: '9', partial: false },
          { dow: 'Fri', dom: '10', partial: false },
        ],
      },
      previous: { rangeLabel: 'Dec 30 \u2013 Jan 3' },
      runLabel: '2025-01-10 0400 ET',
    },
    notes: { undatedGateLines: 0 },
    ...overrides,
  } as ReportData;
}

const opts = { hostLabel: 'test-host' };

function countOccurrences(str: string, sub: string): number {
  let count = 0;
  let idx = 0;
  while (true) {
    const pos = str.indexOf(sub, idx);
    if (pos === -1) break;
    count++;
    idx = pos + sub.length;
  }
  return count;
}

describe('page note in HTML (filled state)', () => {
  it('contains the exact sentence', () => {
    const html = renderHtml(baseData(), opts);
    expect(html).toContain(SENTENCE);
  });

  it('appears exactly once', () => {
    const html = renderHtml(baseData(), opts);
    expect(countOccurrences(html, SENTENCE)).toBe(1);
  });
});

describe('page note in HTML (grey / not-available state)', () => {
  it('contains the exact sentence', () => {
    const data = baseData();
    data.availability.pageSlugs = false;
    const html = renderHtml(data, opts);
    expect(html).toContain(SENTENCE);
  });

  it('appears exactly once', () => {
    const data = baseData();
    data.availability.pageSlugs = false;
    const html = renderHtml(data, opts);
    expect(countOccurrences(html, SENTENCE)).toBe(1);
  });
});

describe('page note in plain-text output', () => {
  it('contains the exact sentence', () => {
    const text = renderText(baseData(), opts);
    expect(text).toContain(SENTENCE);
  });

  it('appears exactly once', () => {
    const text = renderText(baseData(), opts);
    expect(countOccurrences(text, SENTENCE)).toBe(1);
  });
});
