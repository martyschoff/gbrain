import { describe, it, expect } from 'bun:test';
import { renderHtml, renderText, reportSubject } from '../scripts/readers-report/render.ts';
import type { RenderOptions } from '../scripts/readers-report/render.ts';
import type { ReportData } from '../scripts/readers-report/report-data.ts';

function makeData(overrides?: Partial<ReportData>): ReportData {
  const base: ReportData = {
    windows: {
      current: {
        startMs: 1733385600000,
        endMs: 1733990400000,
        days: [
          { key: '2026-12-05', dow: 'Sat', dom: '05', startMs: 0, endMs: 0, partial: false },
          { key: '2026-12-06', dow: 'Sun', dom: '06', startMs: 0, endMs: 0, partial: false },
          { key: '2026-12-07', dow: 'Mon', dom: '07', startMs: 0, endMs: 0, partial: false },
          { key: '2026-12-08', dow: 'Tue', dom: '08', startMs: 0, endMs: 0, partial: false },
          { key: '2026-12-09', dow: 'Wed', dom: '09', startMs: 0, endMs: 0, partial: false },
          { key: '2026-12-10', dow: 'Thu', dom: '10', startMs: 0, endMs: 0, partial: false },
          { key: '2026-12-11', dow: 'Fri', dom: '11', startMs: 0, endMs: 0, partial: true },
        ],
        rangeLabel: 'Sat 05 Dec \u2013 Fri 11 Dec',
        rangeLabelYear: 'Sat 05 Dec \u2013 Fri 11 Dec 2026',
      },
      previous: {
        startMs: 1732780800000,
        endMs: 1733385600000,
        days: [],
        rangeLabel: 'Sat 28 Nov \u2013 Fri 04 Dec',
        rangeLabelYear: 'Sat 28 Nov \u2013 Fri 04 Dec 2026',
      },
      runLabel: 'Fri 11 Dec 2026 0400 ET',
    },
    availability: {
      reads: true,
      previousReads: true,
      writes: true,
      previousWrites: true,
      pageSlugs: true,
      sources: true,
      writtenPages: true,
    },
    summary: {
      reads: 96,
      readsDelta: 9,
      readers: 2,
      readersDelta: 0,
      writeCalls: 188,
      writeCallsDelta: 26,
      pagesWritten: 10,
      pagesWrittenAndRead: 7,
      writersAtZero: 2,
      writersWithPages: 5,
    },
    readers: [
      { client: 'businessgrok', display: 'businessgrok', reads: 88, lastWeek: 84, delta: 4, isNew: false, isSilent: false },
      { client: 'kimberly', display: 'kimberly', reads: 8, lastWeek: 0, delta: 0, isNew: true, isSilent: false },
      { client: 'researcher', display: 'Researcher', reads: 0, lastWeek: 3, delta: -3, isNew: false, isSilent: true },
    ],
    readerTotals: {
      reads: 96,
      lastWeek: 87,
      delta: 9,
      clientsThisWeek: 2,
      clientsLastWeek: 2,
    },
    readsByDay: { perDay: [9, 4, 21, 21, 19, 22, 0], total: 96 },
    readsByClientDay: [
      { client: 'businessgrok', display: 'businessgrok', perDay: [8, 3, 20, 20, 18, 20, 0], total: 89 },
      { client: 'kimberly', display: 'kimberly', perDay: [1, 1, 1, 1, 1, 2, 0], total: 7 },
    ],
    topPages: [
      { slug: 'alpha/beta', reads: 30, readers: 2 },
      { slug: 'gamma/delta', reads: 20, readers: 1 },
    ],
    readsWithoutSlug: 5,
    bySource: [
      { source: 'web', reads: 60, share: 62.5 },
      { source: 'cli', reads: 36, share: 37.5 },
    ],
    readsWithoutSource: 0,
    writers: [
      { writer: 'businessgrok', display: 'businessgrok', writeCalls: 9, isNew: false, pagesWritten: 3, pagesRead: 2, pctRead: 66.67 },
      { writer: 'kimberly', display: 'kimberly', writeCalls: 31, isNew: false, pagesWritten: 2, pagesRead: 0, pctRead: 0 },
      { writer: 'hermes', display: 'Hermes', writeCalls: 16, isNew: true, pagesWritten: 5, pagesRead: 5, pctRead: 100 },
    ],
    writerTotals: { writeCalls: 188, lastWeek: 162 },
    unreadPages: [
      { slug: 'foo/bar', writer: 'kimberly' },
    ],
    unreadTotal: 1,
    changes: {
      newReaders: [{ display: 'kimberly', reads: 8 }],
      wentSilent: [{ display: 'Researcher', lastWeek: 3 }],
      newWriters: [{ display: 'Hermes', writeCalls: 16 }],
      totals: {
        reads: 96,
        lastReads: 87,
        readsDelta: 9,
        writes: 188,
        lastWrites: 162,
        writesDelta: 26,
      },
    },
    notes: {
      undatedGateLines: 0,
      ignoredGateLines: 0,
      ignoredServeLines: 0,
    },
  };

  if (overrides) {
    return { ...base, ...overrides };
  }
  return base;
}

const defaultOptions: RenderOptions = {
  hostLabel: 'Run on the 48 (example-host)',
};

describe('renderHtml', () => {
  it('starts with <!DOCTYPE html>', () => {
    const html = renderHtml(makeData(), defaultOptions);
    expect(html.startsWith('<!DOCTYPE html>')).toBe(true);
  });

  it('contains the mock style media-query block strings', () => {
    const html = renderHtml(makeData(), defaultOptions);
    expect(html).toContain('@media (max-width: 660px)');
    expect(html).toContain('@media (max-width: 480px)');
    expect(html).toContain('.kpi { display: block !important;');
    expect(html).toContain('.hide-sm { display: none !important; }');
    expect(html).toContain('.br-sm { display: inline !important; }');
  });

  it('escapes <script> in client name, slug, and host label', () => {
    const data = makeData();
    data.readers = [{ client: '<script>alert(1)</script>', display: '<script>alert(1)</script>', reads: 5, lastWeek: 0, delta: 5, isNew: false, isSilent: false }];
    data.topPages = [{ slug: '<script>xss</script>', reads: 5, readers: 1 }];
    const opts: RenderOptions = { hostLabel: '<script>evil</script>' };
    const html = renderHtml(data, opts);
    expect(html).not.toContain('<script');
    expect(html).toContain('&lt;script&gt;');
  });

  it('shows grey states when availability flags are false', () => {
    const data = makeData();
    data.availability.writtenPages = false;
    data.availability.pageSlugs = false;
    const html = renderHtml(data, defaultOptions);
    expect(html).toContain('Needs page-slug logging (open question 3)');
    expect(html).toContain('No log records which page was read.');
  });

  it('shows filled states when availability flags are true', () => {
    const data = makeData();
    data.availability.writtenPages = true;
    data.availability.pageSlugs = true;
    const html = renderHtml(data, defaultOptions);
    expect(html).toContain('of 10 pages written');
    expect(html).toContain('alpha/beta');
    expect(html).toContain('not opened by name');
  });

  it('shows (new) and (silent) markers', () => {
    const data = makeData();
    const html = renderHtml(data, defaultOptions);
    expect(html).toContain('(new)');
    expect(html).toContain('(silent)');
  });

  it('Reads KPI sub-line with positive delta', () => {
    const data = makeData();
    data.summary.readsDelta = 9;
    const html = renderHtml(data, defaultOptions);
    expect(html).toContain('+9 vs last week');
  });

  it('Reads KPI sub-line with negative delta uses U+2212', () => {
    const data = makeData();
    data.summary.readsDelta = -5;
    const html = renderHtml(data, defaultOptions);
    expect(html).toContain('\u22125 vs last week');
  });

  it('Reads KPI sub-line with zero delta', () => {
    const data = makeData();
    data.summary.readsDelta = 0;
    const html = renderHtml(data, defaultOptions);
    expect(html).toContain('same as last week');
  });

  it('Reads KPI sub-line with null delta', () => {
    const data = makeData();
    data.summary.readsDelta = null;
    const html = renderHtml(data, defaultOptions);
    expect(html).toContain('no data for last week');
  });

  it('banner omitted when absent', () => {
    const html = renderHtml(makeData(), { hostLabel: 'test' });
    expect(html).not.toContain('fff4d6');
  });

  it('banner present when given', () => {
    const html = renderHtml(makeData(), { hostLabel: 'test', banner: 'EXAMPLE DATA' });
    expect(html).toContain('fff4d6');
    expect(html).toContain('EXAMPLE DATA');
  });

  it('no undefined/NaN/null substring in rendered output across states', () => {
    const states: ReportData[] = [
      makeData(),
      makeData({ availability: { reads: false, previousReads: false, writes: false, previousWrites: false, pageSlugs: false, sources: false, writtenPages: false } }),
      makeData({ availability: { reads: true, previousReads: false, writes: true, previousWrites: false, pageSlugs: true, sources: true, writtenPages: true } }),
    ];
    for (const data of states) {
      const html = renderHtml(data, defaultOptions);
      expect(html).not.toMatch(/\bundefined\b/);
      expect(html).not.toMatch(/\bNaN\b/);
      expect(html).not.toMatch(/\bnull\b/);
    }
  });

  it('bannerFooter appears in footer', () => {
    const html = renderHtml(makeData(), { hostLabel: 'test', bannerFooter: 'MOCK DATA' });
    expect(html).toContain('<b style="color:#6b4e00;">MOCK DATA</b>: not measured from any log.');
  });

  it('bannerFooter omitted when absent', () => {
    const html = renderHtml(makeData(), { hostLabel: 'test' });
    expect(html).not.toContain('not measured from any log.');
  });
});

describe('renderText', () => {
  it('contains the week label', () => {
    const text = renderText(makeData(), defaultOptions);
    expect(text).toContain('Sat 05 Dec \u2013 Fri 11 Dec 2026');
  });

  it('contains Not available in degraded state', () => {
    const data = makeData();
    data.availability.reads = false;
    data.availability.writes = false;
    const text = renderText(data, defaultOptions);
    expect(text).toContain('Not available');
  });

  it('no undefined/NaN/null in text output', () => {
    const states: ReportData[] = [
      makeData(),
      makeData({ availability: { reads: false, previousReads: false, writes: false, previousWrites: false, pageSlugs: false, sources: false, writtenPages: false } }),
    ];
    for (const data of states) {
      const text = renderText(data, defaultOptions);
      expect(text).not.toMatch(/\bundefined\b/);
      expect(text).not.toMatch(/\bNaN\b/);
      expect(text).not.toMatch(/\bnull\b/);
    }
  });
});

describe('reportSubject', () => {
  it('returns correct subject', () => {
    const data = makeData();
    const subject = reportSubject(data);
    expect(subject).toBe('gbrain readers weekly report: Sat 05 Dec \u2013 Fri 11 Dec 2026');
  });
});
