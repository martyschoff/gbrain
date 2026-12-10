import * as fs from 'fs';
import * as path from 'path';
import { spawnSync } from 'child_process';
import { computeWindows } from './window.ts';
import { parseGateFiles } from './gate-parse.ts';
import { parseServeRows } from './serve-parse.ts';
import { buildReportData } from './aggregate.ts';
import { renderHtml, renderText, reportSubject } from './render.ts';
import { createSender, SendError } from './sender.ts';
import { AgentMailSender } from './agentmail-sender.ts';
import type { ReportConfig } from './config.ts';
import type { Sender, Message } from './sender.ts';
import type { Windows } from './types.ts';

export interface RunDeps {
  readFile?: (path: string) => string | null;
  runCommand?: (argv: string[]) => string;
  sender?: Sender;
  stderr?: (line: string) => void;
}

export interface RunSummary {
  windows: Windows;
  readsThisWeek: number;
  writeCallsThisWeek: number;
  sendKind: string;
  files: string[];
  gateEvents: number;
  serveRows: number;
}

const MAX_FILE_SIZE = 200 * 1024 * 1024; // 200 MB

export async function runReport(
  config: ReportConfig,
  runMs: number,
  deps?: RunDeps,
): Promise<RunSummary> {
  const stderr = deps?.stderr ?? ((line: string) => process.stderr.write(line + '\n'));
  const readFile = deps?.readFile ?? defaultReadFile;
  const runCommand = deps?.runCommand ?? defaultRunCommand;

  // 1. Compute windows
  const windows = computeWindows(runMs);
  const windowStart = windows.previous.startMs;
  const windowEnd = windows.current.endMs;

  // 2. Read gate log files
  const gateTexts: string[] = [];
  for (const filePath of config.gate_logs) {
    const content = readFile(filePath);
    if (content === null) {
      stderr('skipped missing or oversized file: ' + path.basename(filePath));
      continue;
    }
    gateTexts.push(content);
  }

  // 3. Parse gate files
  const gateResult = parseGateFiles(gateTexts);

  // 4. Get serve rows
  let serveText = '';
  if (config.serve_rows.file) {
    const content = readFile(config.serve_rows.file);
    if (content !== null) {
      serveText = content;
    } else {
      stderr('skipped missing or oversized file: ' + path.basename(config.serve_rows.file));
    }
  } else if (config.serve_rows.command) {
    try {
      serveText = runCommand(config.serve_rows.command);
    } catch {
      stderr('serve rows unavailable');
    }
  }

  // 5. Parse serve rows
  const serveResult = parseServeRows(serveText);

  // 6. Filter events/rows to [previous.startMs, current.endMs)
  const filteredGateEvents = gateResult.events.filter(
    (e) => e.tsMs >= windowStart && e.tsMs < windowEnd,
  );
  const filteredServeRows = serveResult.rows.filter(
    (r) => r.tsMs >= windowStart && r.tsMs < windowEnd,
  );

  // 7. Build report data
  const data = buildReportData({
    windows,
    gateEvents: filteredGateEvents,
    serveRows: filteredServeRows,
    displayNames: config.display_names,
    notes: {
      undatedGateLines: gateResult.undatedLines,
      ignoredGateLines: gateResult.ignoredLines,
      ignoredServeLines: serveResult.ignoredLines,
    },
  });

  // 8. Render
  const renderOpts = { hostLabel: config.host_label, signOff: config.sign_off || undefined };
  const html = renderHtml(data, renderOpts);
  const text = renderText(data, renderOpts);

  // 9. Build message
  const message: Message = {
    from: config.from,
    fromName: config.from_name || undefined,
    to: config.to,
    cc: config.cc.length > 0 ? config.cc : undefined,
    subject: reportSubject(data),
    html,
    text,
    date: new Date(runMs),
  };

  // 10. Send
  let sender: Sender;
  if (deps?.sender) {
    sender = deps.sender;
  } else if (config.sender.kind === 'agentmail') {
    const defaultKeyPath = path.join(process.env.HOME ?? '~', '.gbrain', 'serve', 'agentmail.key');
    sender = new AgentMailSender(
      {
        inboxId: config.sender.inbox_id!,
        apiBase: config.sender.api_base,
        keyFile: config.sender.key_file ?? defaultKeyPath,
        fallbackOutDir: config.sender.out_dir ?? './out',
      },
      { stderr },
    );
  } else {
    sender = createSender(config.sender);
  }
  const result = await sender.send(message);

  // 11. Write summary to stderr
  stderr(
    `readers-report: week=${windows.current.rangeLabelYear} reads=${data.summary.reads} write_calls=${data.summary.writeCalls} sender=${result.kind}`,
  );

  // 12. Return summary
  return {
    windows,
    readsThisWeek: data.summary.reads,
    writeCallsThisWeek: data.summary.writeCalls,
    sendKind: result.kind,
    files: result.files,
    gateEvents: filteredGateEvents.length,
    serveRows: filteredServeRows.length,
  };
}

function defaultReadFile(filePath: string): string | null {
  try {
    const stat = fs.statSync(filePath);
    if (!stat.isFile()) {
      return null;
    }
    if (stat.size > MAX_FILE_SIZE) {
      return null;
    }
    return fs.readFileSync(filePath, 'utf8');
  } catch {
    return null;
  }
}

function defaultRunCommand(argv: string[]): string {
  const result = spawnSync(argv[0], argv.slice(1), {
    shell: false,
    timeout: 60_000,
    maxBuffer: 100 * 1024 * 1024,
    encoding: 'utf8',
  });
  if (result.error || result.status !== 0) {
    throw new Error('serve rows unavailable');
  }
  return result.stdout;
}
