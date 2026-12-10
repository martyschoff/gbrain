export const SAMPLE_RUN_MS = Date.UTC(2026, 11, 11, 9, 0, 0);

export const SAMPLE_DISPLAY_NAMES: Record<string, string> = {};

const SLUGS = [
  'people/jane-doe',
  'people/john-smith',
  'projects/example-project',
  'projects/alpha-service',
  'notes/weekly-sync',
  'notes/meeting-2026-12',
  'notes/architecture-decisions',
  'guides/onboarding',
  'guides/deployment',
  'reference/api-spec',
  'reference/data-model',
  'team/standups',
  'team/retros',
  'docs/runbook',
];

const SOURCES = ['personal', 'business', 'shared', 'hermes'];

const READ_TOOLS = ['get_page', 'search', 'recall'];
const WRITE_TOOLS = ['put_page', 'remember', 'capture', 'update_page'];

const THIS_WEEK = [
  Date.UTC(2026, 11, 5, 14, 0, 0),
  Date.UTC(2026, 11, 6, 14, 0, 0),
  Date.UTC(2026, 11, 7, 14, 0, 0),
  Date.UTC(2026, 11, 8, 14, 0, 0),
  Date.UTC(2026, 11, 9, 14, 0, 0),
  Date.UTC(2026, 11, 10, 14, 0, 0),
  Date.UTC(2026, 11, 10, 20, 0, 0),
];

const LAST_WEEK = [
  Date.UTC(2026, 10, 28, 14, 0, 0),
  Date.UTC(2026, 10, 29, 14, 0, 0),
  Date.UTC(2026, 10, 30, 14, 0, 0),
  Date.UTC(2026, 11, 1, 14, 0, 0),
  Date.UTC(2026, 11, 2, 14, 0, 0),
];

const THIS_WEEK_COUNTS: [string, number[]][] = [
  ['businessgrok', [9, 4, 17, 21, 19, 18, 0]],
  ['kimberly', [0, 0, 4, 0, 0, 4, 0]],
];

const LAST_WEEK_COUNTS: [string, number[]][] = [
  ['businessgrok', [17, 17, 17, 17, 16]],
  ['Researcher', [1, 0, 1, 0, 1]],
];

const SERVE_THIS_WEEK: [string, number][] = [
  ['businessgrok', 9],
  ['kimberly', 31],
  ['Researcher', 52],
  ['plutarch', 27],
  ['Ledgerbot', 22],
  ['basicCoder', 19],
  ['Hermes', 16],
  ['personalgrok', 12],
];

const SERVE_LAST_WEEK: [string, number][] = [
  ['businessgrok', 8],
  ['kimberly', 28],
  ['Researcher', 50],
  ['plutarch', 25],
  ['Ledgerbot', 20],
  ['basicCoder', 17],
  ['personalgrok', 14],
];

const GATE_WRITES: [string, string, number][] = [
  ['businessgrok', 'drafts/q4-review', 0],
  ['kimberly', 'drafts/feature-spec', 1],
  ['plutarch', 'drafts/api-design', 2],
  ['businessgrok', 'drafts/perf-analysis', 3],
  ['kimberly', 'drafts/security-audit', 4],
  ['plutarch', 'drafts/data-pipeline', 5],
  ['businessgrok', 'drafts/infra-plan', 6],
  ['kimberly', 'drafts/ui-mockups', 0],
  ['plutarch', 'drafts/test-suite', 1],
  ['businessgrok', 'drafts/deploy-config', 2],
  ['kimberly', 'drafts/monitoring', 3],
  ['plutarch', 'drafts/changelog', 4],
];

const READ_BY_DIFFERENT_CLIENT = new Set([
  'drafts/q4-review',
  'drafts/feature-spec',
  'drafts/api-design',
  'drafts/perf-analysis',
  'drafts/security-audit',
  'drafts/data-pipeline',
  'drafts/infra-plan',
]);

const SELF_READ_SLUG = 'drafts/ui-mockups';

function iso(ms: number): string {
  return new Date(ms).toISOString();
}

function gateLine(
  client: string,
  ts: number,
  op?: string,
  tool?: string,
  slug?: string,
  source?: string,
): string {
  let line = `POST /mcp client=${client} status=200 ts=${iso(ts)}`;
  if (op) line += ` op=${op}`;
  if (tool) line += ` tool=${tool}`;
  if (slug) line += ` slug=${slug}`;
  if (source) line += ` source=${source}`;
  return line;
}

function buildReads(
  variant: 'degraded' | 'full',
  counts: [string, number[]][],
  days: number[],
  startIdx: number,
): string[] {
  const lines: string[] = [];
  let seed = 0;
  for (const [client, dayCounts] of counts) {
    for (let d = 0; d < dayCounts.length; d++) {
      for (let r = 0; r < dayCounts[d]; r++) {
        const dayIdx = startIdx + d;
        const baseMs = days[dayIdx];
        const tool = READ_TOOLS[seed % 3];
        const ts = baseMs + r * 60000;
        if (variant === 'degraded') {
          lines.push(gateLine(client, ts, 'read', tool));
        } else {
          const hasSlug = seed % 10 < 7;
          const slug = hasSlug ? SLUGS[seed % SLUGS.length] : undefined;
          const srcIdx = seed % SOURCES.length;
          const source = srcIdx < 3 ? SOURCES[srcIdx] : 'business,shared';
          lines.push(gateLine(client, ts, 'read', tool, slug, source));
        }
        seed++;
      }
    }
  }
  return lines;
}

function buildFullGateWrites(): string[] {
  const lines: string[] = [];
  for (const [client, slug, dayIdx] of GATE_WRITES) {
    const ts = THIS_WEEK[dayIdx] + 3600000;
    lines.push(gateLine(client, ts, 'write', 'put_page', slug, 'business'));
  }
  return lines;
}

function buildFullReadsOfWritten(): string[] {
  const lines: string[] = [];
  const candidates = ['kimberly', 'businessgrok', 'plutarch'];
  for (const slug of READ_BY_DIFFERENT_CLIENT) {
    const entry = GATE_WRITES.find(([, s]) => s === slug)!;
    const writer = entry[0];
    const dayIdx = entry[2];
    const reader = candidates.find((c) => c !== writer)!;
    const ts = THIS_WEEK[dayIdx] + 3 * 3600000;
    lines.push(gateLine(reader, ts, 'read', 'get_page', slug, 'business'));
  }
  const selfEntry = GATE_WRITES.find(([, s]) => s === SELF_READ_SLUG)!;
  const selfWriter = selfEntry[0];
  const selfDayIdx = selfEntry[2];
  const selfReader = selfWriter === 'kimberly' ? 'kimberly' : selfWriter;
  const selfTs = THIS_WEEK[selfDayIdx] + 3 * 3600000;
  lines.push(gateLine(selfReader, selfTs, 'read', 'get_page', SELF_READ_SLUG, 'business'));
  return lines;
}

function buildNonReadLines(): string[] {
  return [
    `POST /mcp client=businessgrok status=200 ts=${iso(THIS_WEEK[0] + 60000)} op=initialize`,
    `POST /mcp client=businessgrok status=403 ts=${iso(THIS_WEEK[1] + 60000)}`,
    `POST /mcp client=- status=401 ts=${iso(THIS_WEEK[2] + 60000)}`,
  ];
}

function buildOldFormatLines(): string[] {
  return [
    'POST /mcp client=businessgrok status=200',
    'POST /mcp client=kimberly status=200',
    'POST /mcp client=plutarch status=200',
    'POST /mcp client=businessgrok status=200 op=read tool=get_page',
    'POST /mcp client=kimberly status=200 op=read tool=search',
  ];
}

const STARTUP_LINE = 'funnel gate listening on 127.0.0.1:8767. funnel_enabled=true.';

export function sampleGateLog(variant: 'degraded' | 'full'): string {
  const lines: string[] = [];

  lines.push(STARTUP_LINE);

  const thisWeekReads = buildReads(variant, THIS_WEEK_COUNTS, THIS_WEEK, 0);
  lines.push(...thisWeekReads);

  const lastWeekReads = buildReads(variant, LAST_WEEK_COUNTS, LAST_WEEK, 0);
  lines.push(...lastWeekReads);

  if (variant === 'full') {
    lines.push(...buildFullGateWrites());
    lines.push(...buildFullReadsOfWritten());
  }

  lines.push(...buildNonReadLines());
  lines.push(...buildOldFormatLines());

  return lines.join('\n') + '\n';
}

export function sampleServeJsonl(): string {
  const lines: string[] = [];

  function addRows(entries: [string, number][], days: number[]) {
    let seed = 0;
    for (const [agent, count] of entries) {
      for (let i = 0; i < count; i++) {
        const dayIdx = seed % days.length;
        const ts = days[dayIdx] + i * 30000;
        const op = WRITE_TOOLS[seed % WRITE_TOOLS.length];
        lines.push(
          JSON.stringify({
            created_at: iso(ts),
            agent_name: agent,
            operation: op,
            status: 'success',
          }),
        );
        seed++;
      }
    }
  }

  addRows(SERVE_THIS_WEEK, THIS_WEEK);
  addRows(SERVE_LAST_WEEK, LAST_WEEK);

  lines.push(
    JSON.stringify({
      created_at: iso(THIS_WEEK[0] + 100000),
      agent_name: 'businessgrok',
      operation: 'get_page',
      status: 'success',
    }),
  );
  lines.push(
    JSON.stringify({
      created_at: iso(THIS_WEEK[1] + 100000),
      agent_name: 'kimberly',
      operation: 'search',
      status: 'success',
    }),
  );
  lines.push(
    JSON.stringify({
      created_at: iso(THIS_WEEK[2] + 100000),
      agent_name: 'Researcher',
      operation: 'recall',
      status: 'success',
    }),
  );
  lines.push(
    JSON.stringify({
      created_at: iso(THIS_WEEK[3] + 100000),
      agent_name: 'plutarch',
      operation: 'put_page',
      status: 'error',
    }),
  );
  lines.push(
    JSON.stringify({
      created_at: iso(THIS_WEEK[4] + 100000),
      agent_name: 'Ledgerbot',
      operation: 'remember',
      status: 'error',
    }),
  );

  return lines.join('\n') + '\n';
}
