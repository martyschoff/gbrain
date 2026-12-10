/**
 * Shared declarations for the readers weekly report.
 *
 * Everything here is a declaration only: no runtime behaviour beyond the
 * `REPORT_TZ` constant. Parsers and window helpers live in sibling modules.
 */

/** Report time zone: US Eastern (America/New_York), DST-aware via Intl. */
export const REPORT_TZ = 'America/New_York';

/** Gate operation kinds. */
export type Op = 'read' | 'write';

/** One parsed gate log line that carries a ts= field. */
export interface GateEvent {
  tsMs: number;
  method: string;
  path: string;
  client: string;
  status: number;
  op?: Op;
  tool?: string;
  slug?: string;
  sources: string[];
}

/** Result of parsing a gate log file. */
export interface GateParseResult {
  events: GateEvent[];
  undatedLines: number;
  ignoredLines: number;
}

/** One row of serve's mcp_request_log (no params, no error_message, no token). */
export interface ServeRow {
  tsMs: number;
  agent: string;
  operation: string;
  status: string;
}

/** Result of parsing a serve JSONL export. */
export interface ServeParseResult {
  rows: ServeRow[];
  ignoredLines: number;
}

/** One ET calendar day inside a window. */
export interface DayInfo {
  /** ET calendar day as YYYY-MM-DD. */
  key: string;
  /** Weekday abbreviation, e.g. Sat / Sun / Fri. */
  dow: string;
  /** Two-digit day of month, e.g. 05. */
  dom: string;
  /** Instant of 00:00 ET on that day. */
  startMs: number;
  /** Half-open end: the window end, or the next day's 00:00 ET. */
  endMs: number;
  /** True when the window end falls before this day's ET end. */
  partial: boolean;
}

/** One weekly window. */
export interface Window {
  startMs: number;
  endMs: number;
  days: DayInfo[];
  /** e.g. "Sat 05 Dec – Fri 11 Dec" (en dash, spaces around it). */
  rangeLabel: string;
  /** e.g. "Sat 05 Dec – Fri 11 Dec 2026". */
  rangeLabelYear: string;
}

/** Current + previous windows plus the run label. */
export interface Windows {
  current: Window;
  previous: Window;
  /** e.g. "Fri 11 Dec 2026 0400 ET". */
  runLabel: string;
}
