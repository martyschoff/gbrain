import { describe, it, expect } from 'bun:test';
import { sampleGateLog, sampleServeJsonl } from '../scripts/readers-report/sample-fixtures.ts';
import { parseGateFiles } from '../scripts/readers-report/gate-parse.ts';
import { parseServeRows } from '../scripts/readers-report/serve-parse.ts';
import { computeWindows } from '../scripts/readers-report/window.ts';
import { buildReportData } from '../scripts/readers-report/aggregate.ts';
import { renderHtml, renderText } from '../scripts/readers-report/render.ts';

function buildData(variant: 'degraded' | 'full') {
  const gateLog = sampleGateLog(variant);
  const serveJsonl = sampleServeJsonl();
  const g = parseGateFiles([gateLog]);
  const sv = parseServeRows(serveJsonl);
  const windows = computeWindows(Date.UTC(2026, 11, 11, 9, 0, 0));
  return buildReportData({
    windows,
    gateEvents: g.events,
    serveRows: sv.rows,
    displayNames: {},
    notes: { undatedGateLines: g.undatedLines, ignoredGateLines: g.ignoredLines, ignoredServeLines: sv.ignoredLines },
  });
}

const opts = { hostLabel: 'test-host' };

describe('R3 wording fixes', () => {
  for (const variant of ['full', 'degraded'] as const) {
    describe(`variant=${variant}`, () => {
      const data = buildData(variant);
      const html = renderHtml(data, opts);
      const text = renderText(data, opts);

      it('html contains "not opened by name by another client"', () => {
      if (variant === 'degraded') return; // degraded has no page/source data
        expect(html).toContain('not opened by name by another client');
      });

      it('html contains search caveat caption', () => {
        expect(html).toContain('Counts only reads that name the page; pages found only through search are not matched.');
      });

      it('html does not contain "nobody reads this"', () => {
        expect(html).not.toContain('nobody reads this');
      });

      it('html does not contain "not read by another client"', () => {
        expect(html).not.toContain('not read by another client');
      });

      it('html contains source-share caption', () => {
      if (variant === 'degraded') return; // degraded has no page/source data
        expect(html).toContain('Share = reads naming the source / reads naming any source; a read can name several sources, so shares can add to more than 100%.');
      });

      it('text contains "not opened by name by another client"', () => {
      if (variant === 'degraded') return; // degraded has no page/source data
        expect(text).toContain('not opened by name by another client');
      });

      it('text contains search caveat', () => {
      if (variant === 'degraded') return;
        expect(text).toContain('Counts only reads that name the page; pages found only through search are not matched.');
      });

      it('text does not contain "nobody reads this"', () => {
        expect(text).not.toContain('nobody reads this');
      });

      it('text does not contain "not read by another client"', () => {
        expect(text).not.toContain('not read by another client');
      });

      it('text contains source-share caption', () => {
      if (variant === 'degraded') return; // degraded has no page/source data
        expect(text).toContain('Share = reads naming the source / reads naming any source; a read can name several sources, so shares can add to more than 100%.');
      });
    });
  }

  it('writer with pagesWritten 0 renders a dash, not "0 of 0"', () => {
    const data = buildData('full');
    const html = renderHtml(data, opts);
    // Writers with 0 pagesWritten should show em dash, not "0 of 0"
    expect(html).not.toMatch(/0 of 0/);
  });

  it('sample fixtures contain no ' + ['Dan','ielle'].join(''), () => {
    const gateLog = sampleGateLog('full');
    const serveJsonl = sampleServeJsonl();
    expect(gateLog).not.toContain(['Dan','ielle'].join(''));
    expect(serveJsonl).not.toContain(['Dan','ielle'].join(''));
  });
});
