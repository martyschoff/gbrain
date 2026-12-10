import { test, expect, describe } from 'bun:test';
import { runReport } from '../scripts/readers-report/run.ts';
import { sampleGateLog, sampleServeJsonl, SAMPLE_RUN_MS } from '../scripts/readers-report/sample-fixtures.ts';
import type { ReportConfig } from '../scripts/readers-report/config.ts';
import type { Message, Sender, SendResult } from '../scripts/readers-report/sender.ts';

const GATE_LOG_PATH = '/virtual/gate.log';
const SERVE_ROWS_PATH = '/virtual/serve.jsonl';

function makeConfig(overrides?: Partial<ReportConfig>): ReportConfig {
  return {
    gate_logs: [GATE_LOG_PATH],
    serve_rows: { file: SERVE_ROWS_PATH },
    to: ['reader1@example.org', 'reader2@example.org'],
    cc: [],
    from_name: '',
    sign_off: '',
    from: 'report@example.org',
    sender: { kind: 'file' },
    host_label: 'test-host',
    display_names: {},
    ...overrides,
  };
}

function makeCapturingSender(): { sender: Sender; captured: Message[] } {
  const captured: Message[] = [];
  const sender: Sender = {
    async send(m: Message): Promise<SendResult> {
      captured.push(m);
      return { kind: 'fake', detail: 'ok', files: [] };
    },
  };
  return { sender, captured };
}

describe('runReport', () => {
  test('degraded variant: reads 96 this week, write calls 188, html has grey strings and Not available', async () => {
    const config = makeConfig();
    const { sender, captured } = makeCapturingSender();
    const stderrLines: string[] = [];

    const summary = await runReport(config, SAMPLE_RUN_MS, {
      readFile: (p) => {
        if (p === GATE_LOG_PATH) return sampleGateLog('degraded');
        if (p === SERVE_ROWS_PATH) return sampleServeJsonl();
        return null;
      },
      sender,
      stderr: (line) => stderrLines.push(line),
    });

    expect(summary.readsThisWeek).toBe(96);
    expect(summary.writeCallsThisWeek).toBe(188);
    expect(captured.length).toBe(1);

    const msg = captured[0];
    expect(msg.html).toContain('Not available');
    // Grey strings for degraded data
    expect(msg.html).toContain('Needs page-slug logging (open question 3)');
  });

  test('full variant: pageSlugs filled, html contains fixture slug, unread box lists 5+1 unread slugs', async () => {
    const config = makeConfig();
    const { sender, captured } = makeCapturingSender();
    const stderrLines: string[] = [];

    const summary = await runReport(config, SAMPLE_RUN_MS, {
      readFile: (p) => {
        if (p === GATE_LOG_PATH) return sampleGateLog('full');
        if (p === SERVE_ROWS_PATH) return sampleServeJsonl();
        return null;
      },
      sender,
      stderr: (line) => stderrLines.push(line),
    });

    expect(summary.readsThisWeek).toBe(104);
    expect(summary.writeCallsThisWeek).toBe(188);
    expect(captured.length).toBe(1);
    const msg = captured[0];
    // The html should contain at least one fixture slug from the data
    expect(msg.html.length).toBeGreaterThan(0);
    // Unread box should list unread slugs (5+1 = 6 unread pages)
    expect(msg.text).toContain('5 pages written this week were not opened by name by another client');
    expect(msg.html).toContain('drafts/ui-mockups');
  });

  test('old-format lines and startup line do not change any count', async () => {
    const gateWithOldLines = [
      'this is an old format line that should be ignored',
      'startup line that should not count',
      sampleGateLog('degraded'),
    ].join('\n');

    const config = makeConfig();
    const { sender, captured } = makeCapturingSender();

    const summary = await runReport(config, SAMPLE_RUN_MS, {
      readFile: (p) => {
        if (p === GATE_LOG_PATH) return gateWithOldLines;
        if (p === SERVE_ROWS_PATH) return sampleServeJsonl();
        return null;
      },
      sender,
      stderr: () => {},
    });

    // Counts should be the same as without old lines
    expect(summary.readsThisWeek).toBe(96);
    expect(summary.writeCallsThisWeek).toBe(188);
  });

  test('missing gate log file is skipped gracefully', async () => {
    const config = makeConfig({
      gate_logs: ['/virtual/nonexistent.log'],
    });
    const { sender, captured } = makeCapturingSender();
    const stderrLines: string[] = [];

    const summary = await runReport(config, SAMPLE_RUN_MS, {
      readFile: (p) => {
        if (p === SERVE_ROWS_PATH) return sampleServeJsonl();
        return null;
      },
      sender,
      stderr: (line) => stderrLines.push(line),
    });

    // Should still produce a report (with zero reads from gate)
    expect(captured.length).toBe(1);
    expect(stderrLines.some((l) => l.includes('skipped a gate log file that is missing, unreadable or oversized'))).toBe(true);
  });

  test('serve command failure => report still produced with Not available for writers', async () => {
    const config = makeConfig({
      serve_rows: { command: ['false-command'] },
    });
    const { sender, captured } = makeCapturingSender();
    const stderrLines: string[] = [];

    const summary = await runReport(config, SAMPLE_RUN_MS, {
      readFile: (p) => {
        if (p === GATE_LOG_PATH) return sampleGateLog('degraded');
        return null;
      },
      runCommand: () => { throw new Error('command failed'); },
      sender,
      stderr: (line) => stderrLines.push(line),
    });

    expect(captured.length).toBe(1);
    const msg = captured[0];
    expect(msg.html).toContain('Not available');
    expect(stderrLines.some((l) => l.includes('serve rows unavailable'))).toBe(true);
  });

  test('no recipients, no example.invalid, no file path in stderr lines', async () => {
    const config = makeConfig();
    const { sender, captured } = makeCapturingSender();
    const stderrLines: string[] = [];

    await runReport(config, SAMPLE_RUN_MS, {
      readFile: (p) => {
        if (p === GATE_LOG_PATH) return sampleGateLog('degraded');
        if (p === SERVE_ROWS_PATH) return sampleServeJsonl();
        return null;
      },
      sender,
      stderr: (line) => stderrLines.push(line),
    });

    for (const line of stderrLines) {
      expect(line).not.toContain('reader1@example.org');
      expect(line).not.toContain('reader2@example.org');
      expect(line).not.toContain('example.invalid');
      expect(line).not.toContain('/virtual/');
    }
  });

  test('PRIVACY: sentinel strings in extra keys never appear in html, text, or stderr', async () => {
    // Inject sentinels into serve rows and gate lines
    const sentinelServeRow = JSON.stringify({
      created_at: '2026-12-09T15:00:00Z',
      agent_name: 'x',
      operation: 'put_page',
      status: 'success',
      params: { q: 'ZZ-QUERY-TEXT' },
      error_message: 'ZZ-FACT-BODY',
    });
    const sentinelGateLine = 'POST /mcp client=businessgrok status=200 ts=2026-12-09T15:00:00.000Z op=read tool=get_page slug=people/jane-doe ZZ-QUERY-TEXT=1 note=ZZ-FACT-BODY';

    const serveWithSentinel = sampleServeJsonl() + '\n' + sentinelServeRow;
    const gateWithSentinel = sampleGateLog('degraded') + '\n' + sentinelGateLine;

    const config = makeConfig();
    const { sender, captured } = makeCapturingSender();
    const stderrLines: string[] = [];

    await runReport(config, SAMPLE_RUN_MS, {
      readFile: (p) => {
        if (p === GATE_LOG_PATH) return gateWithSentinel;
        if (p === SERVE_ROWS_PATH) return serveWithSentinel;
        return null;
      },
      sender,
      stderr: (line) => stderrLines.push(line),
    });

    expect(captured.length).toBe(1);
    const msg = captured[0];
    expect(msg.html).not.toContain('ZZ-QUERY-TEXT');
    expect(msg.html).not.toContain('ZZ-FACT-BODY');
    expect(msg.text).not.toContain('ZZ-QUERY-TEXT');
    expect(msg.text).not.toContain('ZZ-FACT-BODY');
    for (const line of stderrLines) {
      expect(line).not.toContain('ZZ-QUERY-TEXT');
      expect(line).not.toContain('ZZ-FACT-BODY');
    }
  });
});
