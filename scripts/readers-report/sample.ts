import { mkdirSync, writeFileSync } from 'fs';
import { join } from 'path';
import { computeWindows } from './window.ts';
import { parseGateLog } from './gate-parse.ts';
import { parseServeRows } from './serve-parse.ts';
import { buildReportData } from './aggregate.ts';
import { renderHtml, renderText } from './render.ts';
import {
  SAMPLE_RUN_MS,
  SAMPLE_DISPLAY_NAMES,
  sampleGateLog,
  sampleServeJsonl,
} from './sample-fixtures.ts';

const OUT_DIR = process.argv[2];
if (!OUT_DIR) {
  console.error('Usage: bun scripts/readers-report/sample.ts OUT_DIR');
  process.exit(1);
}

mkdirSync(OUT_DIR, { recursive: true });

const options = {
  hostLabel: 'Run on the 48 (example-host)',
  banner: 'SAMPLE RENDER, SYNTHETIC FIXTURE DATA · every number below comes from fixture logs',
  bannerFooter: 'SAMPLE RENDER, SYNTHETIC FIXTURE DATA',
};

const serveText = sampleServeJsonl();
const files: string[] = [];

for (const variant of ['degraded', 'full'] as const) {
  const gateText = sampleGateLog(variant);
  const gate = parseGateLog(gateText);
  const serve = parseServeRows(serveText);
  const windows = computeWindows(SAMPLE_RUN_MS);

  const data = buildReportData({
    windows,
    gateEvents: gate.events,
    serveRows: serve.rows,
    displayNames: SAMPLE_DISPLAY_NAMES,
    notes: {
      undatedGateLines: gate.undatedLines,
      ignoredGateLines: gate.ignoredLines,
      ignoredServeLines: serve.ignoredLines,
    },
  });

  const htmlFile = `sample-${variant}.html`;
  const txtFile = `sample-${variant}.txt`;

  writeFileSync(join(OUT_DIR, htmlFile), renderHtml(data, options));
  writeFileSync(join(OUT_DIR, txtFile), renderText(data, options));

  files.push(htmlFile, txtFile);
}

for (const f of files) {
  console.log(f);
}
