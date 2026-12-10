import { describe, it, expect } from 'bun:test';
import { computeWindows, etDayKey, etMidnightMs } from '../scripts/readers-report/window';

describe('etDayKey', () => {
  it('returns the ET calendar-day key for a known instant', () => {
    // Fri 11 Dec 2026 04:00 ET = 09:00 UTC
    const ms = Date.UTC(2026, 11, 11, 9, 0, 0);
    expect(etDayKey(ms)).toBe('2026-12-11');
  });

  it('handles a time just before midnight ET', () => {
    // 23:59:59 ET on 11 Dec 2026 = 04:59:59 UTC on 12 Dec 2026
    const ms = Date.UTC(2026, 11, 12, 4, 59, 59);
    expect(etDayKey(ms)).toBe('2026-12-11');
  });
});

describe('etMidnightMs', () => {
  it('returns the correct instant for EST (UTC-5)', () => {
    // 00:00 ET on 11 Dec 2026 (EST) = 05:00 UTC
    const ms = etMidnightMs(2026, 12, 11);
    expect(ms).toBe(Date.UTC(2026, 11, 11, 5, 0, 0));
  });

  it('returns the correct instant for EDT (UTC-4)', () => {
    // 00:00 ET on 13 Mar 2026 (EDT) = 04:00 UTC
    const ms = etMidnightMs(2026, 3, 13);
    expect(ms).toBe(Date.UTC(2026, 2, 13, 4, 0, 0));
  });
});

describe('computeWindows – Fri 11 Dec 2026 04:00 ET (EST)', () => {
  // Fri 11 Dec 2026 04:00 ET = 09:00 UTC
  const runMs = Date.UTC(2026, 11, 11, 9, 0, 0);
  const w = computeWindows(runMs);

  it('current window starts at Sat 05 Dec 2026 00:00 ET', () => {
    // Sat 05 Dec 2026 00:00 ET (EST) = 05:00 UTC
    expect(w.current.startMs).toBe(Date.UTC(2026, 11, 5, 5, 0, 0));
  });

  it('current window ends at runMs', () => {
    expect(w.current.endMs).toBe(runMs);
  });

  it('current window has 7 days', () => {
    expect(w.current.days).toHaveLength(7);
  });

  it('day keys span 2026-12-05 through 2026-12-11', () => {
    const keys = w.current.days.map((d) => d.key);
    expect(keys[0]).toBe('2026-12-05');
    expect(keys[6]).toBe('2026-12-11');
  });

  it('first day is Saturday', () => {
    expect(w.current.days[0].dow).toBe('Sat');
  });

  it('last day is Friday', () => {
    expect(w.current.days[6].dow).toBe('Fri');
  });

  it('last day is partial (window ends before next midnight)', () => {
    expect(w.current.days[6].partial).toBe(true);
  });

  it('non-last days are not partial', () => {
    for (let i = 0; i < 6; i++) {
      expect(w.current.days[i].partial).toBe(false);
    }
  });

  it('half-open boundaries: each day startMs < endMs', () => {
    for (const day of w.current.days) {
      expect(day.startMs).toBeLessThan(day.endMs);
    }
  });

  it('rangeLabel is "Sat 05 Dec – Fri 11 Dec"', () => {
    expect(w.current.rangeLabel).toBe('Sat 05 Dec \u2013 Fri 11 Dec');
  });

  it('rangeLabelYear is "Sat 05 Dec – Fri 11 Dec 2026"', () => {
    expect(w.current.rangeLabelYear).toBe('Sat 05 Dec \u2013 Fri 11 Dec 2026');
  });

  it('previous window starts at Sat 28 Nov 2026 00:00 ET', () => {
    // Sat 28 Nov 2026 00:00 ET (EST) = 05:00 UTC
    expect(w.previous.startMs).toBe(Date.UTC(2026, 10, 28, 5, 0, 0));
  });

  it('previous window ends at Fri 04 Dec 2026 04:00 ET', () => {
    // Fri 04 Dec 2026 04:00 ET (EST) = 09:00 UTC
    expect(w.previous.endMs).toBe(Date.UTC(2026, 11, 4, 9, 0, 0));
  });

  it('previous window has 7 days', () => {
    expect(w.previous.days).toHaveLength(7);
  });

  it('previous day keys span 2026-11-28 through 2026-12-04', () => {
    const keys = w.previous.days.map((d) => d.key);
    expect(keys[0]).toBe('2026-11-28');
    expect(keys[6]).toBe('2026-12-04');
  });

  it('previous rangeLabel is "Sat 28 Nov – Fri 04 Dec"', () => {
    expect(w.previous.rangeLabel).toBe('Sat 28 Nov \u2013 Fri 04 Dec');
  });

  it('runLabel is "Fri 11 Dec 2026 0400 ET"', () => {
    expect(w.runLabel).toBe('Fri 11 Dec 2026 0400 ET');
  });
});

describe('computeWindows – Fri 13 Mar 2026 04:00 ET (EDT, spans DST switch)', () => {
  // Fri 13 Mar 2026 04:00 ET (EDT) = 08:00 UTC
  const runMs = Date.UTC(2026, 2, 13, 8, 0, 0);
  const w = computeWindows(runMs);

  it('current window starts at Sat 07 Mar 2026 00:00 ET (EST)', () => {
    // Sat 07 Mar 2026 00:00 ET is still EST (UTC-5) = 05:00 UTC
    expect(w.current.startMs).toBe(Date.UTC(2026, 2, 7, 5, 0, 0));
  });

  it('current window ends at runMs', () => {
    expect(w.current.endMs).toBe(runMs);
  });

  it('current window has 7 days', () => {
    expect(w.current.days).toHaveLength(7);
  });

  it('day keys span 2026-03-07 through 2026-03-13', () => {
    const keys = w.current.days.map((d) => d.key);
    expect(keys[0]).toBe('2026-03-07');
    expect(keys[6]).toBe('2026-03-13');
  });

  it('first day is Saturday', () => {
    expect(w.current.days[0].dow).toBe('Sat');
  });

  it('last day is Friday', () => {
    expect(w.current.days[6].dow).toBe('Fri');
  });

  it('DST switch day (Sun 08 Mar) is 23 hours long', () => {
    // Sun 08 Mar 2026: clocks spring forward at 02:00 ET → 03:00 ET.
    // The day runs from 00:00 EST to 00:00 EDT = 23 hours.
    const dstDay = w.current.days[1]; // index 1 = Sun 08 Mar
    expect(dstDay.key).toBe('2026-03-08');
    expect(dstDay.dow).toBe('Sun');
    const durationMs = dstDay.endMs - dstDay.startMs;
    expect(durationMs).toBe(23 * 60 * 60 * 1000);
  });

  it('non-DST days are 24 hours long', () => {
    // Check Saturday 07 Mar (EST)
    const satDay = w.current.days[0];
    expect(satDay.endMs - satDay.startMs).toBe(24 * 60 * 60 * 1000);
    // Check Friday 13 Mar (EDT) — but this is partial
    expect(w.current.days[6].partial).toBe(true);
  });

  it('last day is partial', () => {
    expect(w.current.days[6].partial).toBe(true);
  });

  it('previous window starts at Sat 28 Feb 2026 00:00 ET (EST)', () => {
    // Sat 28 Feb 2026 00:00 ET (EST) = 05:00 UTC
    expect(w.previous.startMs).toBe(Date.UTC(2026, 1, 28, 5, 0, 0));
  });

  it('previous window ends at Fri 06 Mar 2026 04:00 ET (EST)', () => {
    // Fri 06 Mar 2026 04:00 ET is still EST (before DST switch) = 09:00 UTC
    expect(w.previous.endMs).toBe(Date.UTC(2026, 2, 6, 9, 0, 0));
  });

  it('previous window has 7 days', () => {
    expect(w.previous.days).toHaveLength(7);
  });

  it('previous day keys span 2026-02-28 through 2026-03-06', () => {
    const keys = w.previous.days.map((d) => d.key);
    expect(keys[0]).toBe('2026-02-28');
    expect(keys[6]).toBe('2026-03-06');
  });

  it('previous rangeLabel is "Sat 28 Feb – Fri 06 Mar"', () => {
    expect(w.previous.rangeLabel).toBe('Sat 28 Feb \u2013 Fri 06 Mar');
  });

  it('runLabel is "Fri 13 Mar 2026 0400 ET"', () => {
    expect(w.runLabel).toBe('Fri 13 Mar 2026 0400 ET');
  });
});

describe('computeWindows – Saturday 00:30 ET starts that same Saturday', () => {
  // Sat 05 Dec 2026 00:30 ET (EST) = 05:30 UTC
  const runMs = Date.UTC(2026, 11, 5, 5, 30, 0);
  const w = computeWindows(runMs);

  it('current window starts at Sat 05 Dec 2026 00:00 ET', () => {
    expect(w.current.startMs).toBe(Date.UTC(2026, 11, 5, 5, 0, 0));
  });

  it('current window lists only the started Saturday (no future days)', () => {
    expect(w.current.days).toHaveLength(1);
    expect(w.current.days[0].dow).toBe('Sat');
    expect(w.current.days[0].key).toBe('2026-12-05');
  });

  it('first day is partial (window ends at 00:30, before next midnight)', () => {
    expect(w.current.days[0].partial).toBe(true);
  });

  it('runLabel is "Sat 05 Dec 2026 0030 ET"', () => {
    expect(w.runLabel).toBe('Sat 05 Dec 2026 0030 ET');
  });
});
