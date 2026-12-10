/**
 * Window computation for the readers weekly report.
 *
 * All calendar arithmetic is done in America/New_York via Intl.DateTimeFormat.
 * No external timezone libraries are used.
 */

import { REPORT_TZ } from './types.ts';
import type { DayInfo, Window, Windows } from './types.ts';

/* ------------------------------------------------------------------ */
/*  Constants                                                          */
/* ------------------------------------------------------------------ */

const MONTH_NAMES = [
  'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
  'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec',
] as const;

const DOW_NAMES = ['Sat', 'Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri'] as const;

/** Intl formatter parts cache (one instance is enough). */
const dtf = new Intl.DateTimeFormat('en-US', {
  timeZone: REPORT_TZ,
  hourCycle: 'h23',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  weekday: 'short',
});

/* ------------------------------------------------------------------ */
/*  Internal helpers                                                     */
/* ------------------------------------------------------------------ */

interface EtParts {
  year: number;
  month1: number;   // 1-12
  day: number;      // 1-31
  hour: number;     // 0-23
  minute: number;
  second: number;
  dow: number;      // 0=Sat … 6=Fri
}

/** Decompose an epoch-ms value into ET wall-clock parts. */
function etParts(ms: number): EtParts {
  const parts = dtf.formatToParts(new Date(ms));
  let year = 0, month1 = 0, day = 0, hour = 0, minute = 0, second = 0, dow = 0;
  for (const p of parts) {
    switch (p.type) {
      case 'year':    year   = parseInt(p.value, 10); break;
      case 'month':   month1 = parseInt(p.value, 10); break;
      case 'day':     day    = parseInt(p.value, 10); break;
      case 'hour':    hour   = parseInt(p.value, 10); break;
      case 'minute':  minute = parseInt(p.value, 10); break;
      case 'second':  second = parseInt(p.value, 10); break;
      case 'weekday': {
        const idx = DOW_NAMES.indexOf(p.value as typeof DOW_NAMES[number]);
        dow = idx >= 0 ? idx : 0;
        break;
      }
    }
  }
  return { year, month1, day, hour, minute, second, dow };
}

/**
 * Return the epoch-ms instant of 00:00:00 ET on the given ET calendar date.
 *
 * Uses a two-pass correction: guess EST (UTC-5), read back the ET wall clock
 * of that guess, compute the offset error, subtract it, then repeat once more
 * to handle EDT / double-DST transitions.
 */
export function etMidnightMs(year: number, month1: number, day: number): number {
  let guess = Date.UTC(year, month1 - 1, day, 5, 0, 0); // EST guess

  for (let pass = 0; pass < 2; pass++) {
    const p = etParts(guess);
    // Wall-clock ms of the guess (as if it were UTC) minus midnight-of-that-date
    const wallMs = Date.UTC(p.year, p.month1 - 1, p.day, p.hour, p.minute, p.second);
    const midnightMs = Date.UTC(p.year, p.month1 - 1, p.day, 0, 0, 0);
    const offsetMs = wallMs - midnightMs;
    guess -= offsetMs;
  }

  return guess;
}

/**
 * Return the epoch-ms instant of the given ET wall-clock time on a calendar date.
 *
 * Uses the same two-pass correction technique as `etMidnightMs`.
 */
function etWallClockToMs(
  year: number, month1: number, day: number,
  hour: number, minute: number, second: number,
): number {
  let guess = Date.UTC(year, month1 - 1, day, 5, 0, 0); // EST guess

  for (let pass = 0; pass < 2; pass++) {
    const p = etParts(guess);
    const wallMs = Date.UTC(p.year, p.month1 - 1, p.day, p.hour, p.minute, p.second);
    const targetMs = Date.UTC(p.year, p.month1 - 1, p.day, hour, minute, second);
    const offsetMs = wallMs - targetMs;
    guess -= offsetMs;
  }

  return guess;
}

/** Format a YYYY-MM-DD key from ET parts. */
function dayKey(year: number, month1: number, day: number): string {
  const mm = String(month1).padStart(2, '0');
  const dd = String(day).padStart(2, '0');
  return `${year}-${mm}-${dd}`;
}

/** Format a two-digit day-of-month string. */
function domStr(day: number): string {
  return String(day).padStart(2, '0');
}

/**
 * Build the DayInfo array for a window that starts at the ET midnight of
 * `startYear`/`startMonth1`/`startDay` and ends at `windowEndMs`.
 */
function buildDays(
  startYear: number, startMonth1: number, startDay: number,
  windowEndMs: number,
): DayInfo[] {
  const days: DayInfo[] = [];
  for (let i = 0; i < 7; i++) {
    // Pure calendar arithmetic: Date.UTC normalises day overflow.
    const d = new Date(Date.UTC(startYear, startMonth1 - 1, startDay + i));
    const y = d.getUTCFullYear();
    const m1 = d.getUTCMonth() + 1;
    const dom = d.getUTCDate();

    const dayStartMs = etMidnightMs(y, m1, dom);
    if (dayStartMs >= windowEndMs) continue;
    const nextDayStartMs = etMidnightMs(y, m1, dom + 1);
    const clippedEnd = Math.min(nextDayStartMs, windowEndMs);
    const partial = clippedEnd < nextDayStartMs;

    const p = etParts(dayStartMs);

    days.push({
      key: dayKey(y, m1, dom),
      dow: DOW_NAMES[p.dow],
      dom: domStr(dom),
      startMs: dayStartMs,
      endMs: clippedEnd,
      partial,
    });
  }
  return days;
}

/** Build a range label like "Sat 05 Dec – Fri 11 Dec". */
function rangeLabel(startYear: number, startMonth1: number, startDay: number,
                    endYear: number, endMonth1: number, endDay: number): string {
  const sp = etParts(etMidnightMs(startYear, startMonth1, startDay));
  const ep = etParts(etMidnightMs(endYear, endMonth1, endDay));
  const startDow = DOW_NAMES[sp.dow];
  const endDow = DOW_NAMES[ep.dow];
  return `${startDow} ${domStr(startDay)} ${MONTH_NAMES[startMonth1 - 1]} \u2013 ${endDow} ${domStr(endDay)} ${MONTH_NAMES[endMonth1 - 1]}`;
}

/* ------------------------------------------------------------------ */
/*  Public API                                                           */
/* ------------------------------------------------------------------ */

/**
 * Return the ET calendar-day key (YYYY-MM-DD) for an epoch-ms instant.
 */
export function etDayKey(ms: number): string {
  const p = etParts(ms);
  return dayKey(p.year, p.month1, p.day);
}

/**
 * Compute the current and previous weekly windows for a given run instant.
 *
 * The current window starts at 00:00 ET on the most recent Saturday that is
 * on or before the ET calendar day of `runMs`, and ends at `runMs`.
 * The previous window is shifted back exactly 7 ET calendar days.
 */
export function computeWindows(runMs: number): Windows {
  const rp = etParts(runMs);

  // Start day: subtract weekdayIndex days (Sat=0 … Fri=6) from the run day.
  const startDate = new Date(Date.UTC(rp.year, rp.month1 - 1, rp.day - rp.dow));
  const sy = startDate.getUTCFullYear();
  const sm1 = startDate.getUTCMonth() + 1;
  const sdom = startDate.getUTCDate();

  const currentStartMs = etMidnightMs(sy, sm1, sdom);

  // Build current window days (clipped to runMs).
  const currentDays = buildDays(sy, sm1, sdom, runMs);

  // Current window range label.
  const currentRangeLabel = rangeLabel(sy, sm1, sdom, rp.year, rp.month1, rp.day);
  const currentRangeLabelYear = `${currentRangeLabel} ${rp.year}`;

  // Previous window: 7 calendar days earlier.
  const prevStartDate = new Date(Date.UTC(sy, sm1 - 1, sdom - 7));
  const psy = prevStartDate.getUTCFullYear();
  const psm1 = prevStartDate.getUTCMonth() + 1;
  const psdom = prevStartDate.getUTCDate();

  const prevStartMs = etMidnightMs(psy, psm1, psdom);

  // Previous window end day (6 days after previous start).
  const prevEndDayDate = new Date(Date.UTC(psy, psm1 - 1, psdom + 6));
  const pey = prevEndDayDate.getUTCFullYear();
  const pem1 = prevEndDayDate.getUTCMonth() + 1;
  const pedom = prevEndDayDate.getUTCDate();

  // Previous window end: same wall-clock time as runMs, 7 calendar days earlier.
  const prevEndMs = etWallClockToMs(pey, pem1, pedom, rp.hour, rp.minute, rp.second);
  const prevDays = buildDays(psy, psm1, psdom, prevEndMs);

  const prevRangeLabel = rangeLabel(psy, psm1, psdom, pey, pem1, pedom);
  const prevRangeLabelYear = `${prevRangeLabel} ${pey}`;

  // Run label: e.g. "Fri 11 Dec 2026 0400 ET"
  const hh = String(rp.hour).padStart(2, '0');
  const mi = String(rp.minute).padStart(2, '0');
  const runLabel = `${DOW_NAMES[rp.dow]} ${domStr(rp.day)} ${MONTH_NAMES[rp.month1 - 1]} ${rp.year} ${hh}${mi} ET`;

  return {
    current: {
      startMs: currentStartMs,
      endMs: runMs,
      days: currentDays,
      rangeLabel: currentRangeLabel,
      rangeLabelYear: currentRangeLabelYear,
    },
    previous: {
      startMs: prevStartMs,
      endMs: prevEndMs,
      days: prevDays,
      rangeLabel: prevRangeLabel,
      rangeLabelYear: prevRangeLabelYear,
    },
    runLabel,
  };
}
