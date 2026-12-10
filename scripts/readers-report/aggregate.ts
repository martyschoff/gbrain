import type { Windows, GateEvent, ServeRow } from './types.ts';
import type { ReportData, ReaderRow, WriterRow, PageRow, SourceRow, ClientDayRow, UnreadPage } from './report-data.ts';
import { WRITE_TOOLS, isSuccessStatus } from './serve-parse.ts';
import { etDayKey } from './window.ts';

export interface AggregateInput {
  windows: Windows;
  gateEvents: GateEvent[];
  serveRows: ServeRow[];
  displayNames?: Record<string, string>;
  notes?: { undatedGateLines?: number; ignoredGateLines?: number; ignoredServeLines?: number };
}

export function buildReportData(input: AggregateInput): ReportData {
  const { windows, gateEvents, serveRows, displayNames = {}, notes = {} } = input;
  const { current, previous } = windows;

  // --- Helpers ---
  const inCurrent = (tsMs: number) => tsMs >= current.startMs && tsMs < current.endMs;
  const inPrevious = (tsMs: number) => tsMs >= previous.startMs && tsMs < previous.endMs;
  const isSuccessful = (status: number) => status >= 200 && status <= 299;
  const display = (name: string) => displayNames[name] ?? name;

  // --- Partition gate events ---
  const currentReads = gateEvents.filter(e => inCurrent(e.tsMs) && isSuccessful(e.status) && e.op === 'read' && e.client !== '-');
  const currentWrites = gateEvents.filter(e => inCurrent(e.tsMs) && isSuccessful(e.status) && e.op === 'write' && e.client !== '-');
  const previousReads = gateEvents.filter(e => inPrevious(e.tsMs) && isSuccessful(e.status) && e.op === 'read' && e.client !== '-');
  const previousWrites = gateEvents.filter(e => inPrevious(e.tsMs) && isSuccessful(e.status) && e.op === 'write' && e.client !== '-');

  // --- Partition serve rows ---
  const currentServeRows = serveRows.filter(r => inCurrent(r.tsMs) && isSuccessStatus(r.status) && WRITE_TOOLS.has(r.operation));
  const previousServeRows = serveRows.filter(r => inPrevious(r.tsMs) && isSuccessStatus(r.status) && WRITE_TOOLS.has(r.operation));

  // --- Availability ---
  const availability = {
    reads: currentReads.length > 0,
    previousReads: previousReads.length > 0,
    writes: currentServeRows.length > 0,
    previousWrites: previousServeRows.length > 0,
    pageSlugs: currentReads.some(e => e.slug !== undefined && e.slug !== ''),
    sources: currentReads.some(e => e.sources.length > 0),
    writtenPages: currentWrites.some(e => e.slug !== undefined && e.slug !== ''),
  };

  // --- Reader aggregation ---
  const readerMap = new Map<string, { reads: number; lastWeek: number }>();
  for (const e of currentReads) {
    const entry = readerMap.get(e.client) || { reads: 0, lastWeek: 0 };
    entry.reads++;
    readerMap.set(e.client, entry);
  }
  for (const e of previousReads) {
    const entry = readerMap.get(e.client) || { reads: 0, lastWeek: 0 };
    entry.lastWeek++;
    readerMap.set(e.client, entry);
  }

  const readers: ReaderRow[] = Array.from(readerMap.entries())
    .map(([client, { reads, lastWeek }]) => ({
      client,
      display: display(client),
      reads,
      lastWeek,
      delta: reads - lastWeek,
      isNew: availability.previousReads && lastWeek === 0 && reads > 0,
      isSilent: availability.previousReads && reads === 0 && lastWeek > 0,
    }))
    .sort((a, b) => b.reads - a.reads || b.lastWeek - a.lastWeek || a.display.localeCompare(b.display));

  const clientsThisWeek = readers.filter(r => r.reads > 0).length;
  const clientsLastWeek = readers.filter(r => r.lastWeek > 0).length;
  const totalReads = readers.reduce((sum, r) => sum + r.reads, 0);
  const totalLastWeek = readers.reduce((sum, r) => sum + r.lastWeek, 0);

  const readerTotals = {
    reads: totalReads,
    lastWeek: totalLastWeek,
    delta: availability.previousReads ? totalReads - totalLastWeek : null,
    clientsThisWeek,
    clientsLastWeek,
  };

  // --- Reads by day ---
  const dayCount = current.days.length;
  const readsByDay = new Array(dayCount).fill(0);
  for (const e of currentReads) {
    const dayKey = etDayKey(e.tsMs);
    const dayIndex = current.days.findIndex(d => d.key === dayKey);
    if (dayIndex >= 0) readsByDay[dayIndex]++;
  }
  const readsByDayTotal = readsByDay.reduce((a, b) => a + b, 0);

  // --- Reads by client day ---
  const clientDayMap = new Map<string, number[]>();
  for (const e of currentReads) {
    const dayKey = etDayKey(e.tsMs);
    const dayIndex = current.days.findIndex(d => d.key === dayKey);
    if (dayIndex >= 0) {
      const arr = clientDayMap.get(e.client) || new Array(dayCount).fill(0);
      arr[dayIndex]++;
      clientDayMap.set(e.client, arr);
    }
  }

  const readsByClientDay: ClientDayRow[] = readers
    .filter(r => r.reads > 0)
    .map(r => {
      const perDay = clientDayMap.get(r.client) || new Array(dayCount).fill(0);
      const total = perDay.reduce((a, b) => a + b, 0);
      return { client: r.client, display: r.display, perDay, total };
    });

  // --- Top pages ---
  const pageMap = new Map<string, { reads: number; clients: Set<string> }>();
  let readsWithoutSlug = 0;
  for (const e of currentReads) {
    if (e.slug) {
      const entry = pageMap.get(e.slug) || { reads: 0, clients: new Set<string>() };
      entry.reads++;
      entry.clients.add(e.client);
      pageMap.set(e.slug, entry);
    } else {
      readsWithoutSlug++;
    }
  }

  const topPages: PageRow[] = Array.from(pageMap.entries())
    .map(([slug, { reads, clients }]) => ({ slug, reads, readers: clients.size }))
    .sort((a, b) => b.reads - a.reads || a.slug.localeCompare(b.slug))
    .slice(0, 10);

  // --- By source ---
  const sourceMap = new Map<string, number>();
  let readsWithoutSource = 0;
  let readsWithSourceCount = 0;
  for (const e of currentReads) {
    if (e.sources.length > 0) {
      readsWithSourceCount++;
      for (const src of e.sources) {
        sourceMap.set(src, (sourceMap.get(src) || 0) + 1);
      }
    } else {
      readsWithoutSource++;
    }
  }

  const bySource: SourceRow[] = Array.from(sourceMap.entries())
    .map(([source, reads]) => ({
      source,
      reads,
      share: readsWithSourceCount > 0 ? reads / readsWithSourceCount : 0,
    }))
    .sort((a, b) => b.reads - a.reads || a.source.localeCompare(b.source))
    .slice(0, 10);

  // --- Writers from serve rows ---
  const writerMap = new Map<string, { writeCalls: number; lastWeek: number }>();
  for (const row of currentServeRows) {
    const entry = writerMap.get(row.agent) || { writeCalls: 0, lastWeek: 0 };
    entry.writeCalls++;
    writerMap.set(row.agent, entry);
  }
  for (const row of previousServeRows) {
    const entry = writerMap.get(row.agent) || { writeCalls: 0, lastWeek: 0 };
    entry.lastWeek++;
    writerMap.set(row.agent, entry);
  }

  // --- Written & read semantics ---
  const writtenSlugs = new Map<string, { writers: Set<string>; firstWriteTs: number }>();
  for (const e of currentWrites) {
    if (e.slug) {
      const entry = writtenSlugs.get(e.slug) || { writers: new Set<string>(), firstWriteTs: e.tsMs };
      entry.writers.add(e.client);
      if (e.tsMs < entry.firstWriteTs) entry.firstWriteTs = e.tsMs;
      writtenSlugs.set(e.slug, entry);
    }
  }

  const readSlugs = new Map<string, { client: string; tsMs: number }[]>();
  for (const e of currentReads) {
    if (e.slug) {
      const list = readSlugs.get(e.slug) || [];
      list.push({ client: e.client, tsMs: e.tsMs });
      readSlugs.set(e.slug, list);
    }
  }

  const readAfterWrite = new Map<string, boolean>();
  for (const [slug, { writers, firstWriteTs }] of writtenSlugs.entries()) {
    const reads = readSlugs.get(slug) || [];
    const isRead = reads.some(r => r.tsMs >= firstWriteTs && !writers.has(r.client));
    readAfterWrite.set(slug, isRead);
  }

  const pagesWritten = writtenSlugs.size;
  const pagesWrittenAndRead = Array.from(readAfterWrite.values()).filter(Boolean).length;

  const writerPagesMap = new Map<string, { written: Set<string>; read: Set<string> }>();
  for (const [slug, { writers }] of writtenSlugs.entries()) {
    const isRead = readAfterWrite.get(slug) || false;
    for (const writer of writers) {
      const entry = writerPagesMap.get(writer) || { written: new Set<string>(), read: new Set<string>() };
      entry.written.add(slug);
      if (isRead) entry.read.add(slug);
      writerPagesMap.set(writer, entry);
    }
  }

  const writers: WriterRow[] = Array.from(writerMap.entries())
    .map(([writer, { writeCalls, lastWeek }]) => {
      const pages = writerPagesMap.get(writer) || { written: new Set<string>(), read: new Set<string>() };
      const pagesWritten = pages.written.size;
      const pagesRead = pages.read.size;
      const pctRead = pagesWritten > 0 ? pagesRead / pagesWritten : null;
      return {
        writer,
        display: display(writer),
        writeCalls,
        isNew: availability.previousWrites && lastWeek === 0,
        pagesWritten: availability.writtenPages ? pagesWritten : null,
        pagesRead: availability.writtenPages ? pagesRead : null,
        pctRead: availability.writtenPages ? pctRead : null,
      };
    })
    .sort((a, b) => b.writeCalls - a.writeCalls || a.display.localeCompare(b.display));

  const totalWriteCalls = writers.reduce((sum, w) => sum + w.writeCalls, 0);
  const totalLastWeekWrites = Array.from(writerMap.values()).reduce((sum, w) => sum + w.lastWeek, 0);
  const writersWithPages = writers.filter(w => (w.pagesWritten ?? 0) > 0).length;
  const writersAtZero = writers.filter(w => (w.pagesWritten ?? 0) > 0 && w.pagesRead === 0).length;

  const writerTotals = { writeCalls: totalWriteCalls, lastWeek: totalLastWeekWrites };

  // --- Unread pages ---
  const unreadPagesList: UnreadPage[] = [];
  for (const [slug, { writers: writerSet, firstWriteTs }] of writtenSlugs.entries()) {
    const isRead = readAfterWrite.get(slug) || false;
    if (!isRead) {
      const earliestWriter = Array.from(writerSet)[0];
      unreadPagesList.push({ slug, writer: display(earliestWriter) });
    }
  }
  unreadPagesList.sort((a, b) => a.slug.localeCompare(b.slug));
  const unreadTotal = unreadPagesList.length;
  const unreadPages = unreadPagesList.slice(0, 15);

  // --- Changes ---
  const newReaders = readers.filter(r => r.isNew).map(r => ({ display: r.display, reads: r.reads }));
  const wentSilent = readers.filter(r => r.isSilent).map(r => ({ display: r.display, lastWeek: r.lastWeek }));
  const newWriters = writers.filter(w => w.isNew).map(w => ({ display: w.display, writeCalls: w.writeCalls }));

  const changes = {
    newReaders,
    wentSilent,
    newWriters,
    totals: {
      reads: totalReads,
      lastReads: totalLastWeek,
      readsDelta: availability.previousReads ? totalReads - totalLastWeek : null,
      writes: totalWriteCalls,
      lastWrites: totalLastWeekWrites,
      writesDelta: availability.previousWrites ? totalWriteCalls - totalLastWeekWrites : null,
    },
  };

  // --- Summary ---
  const summary = {
    reads: totalReads,
    readsDelta: availability.previousReads ? totalReads - totalLastWeek : null,
    readers: clientsThisWeek,
    readersDelta: availability.previousReads ? clientsThisWeek - clientsLastWeek : null,
    writeCalls: totalWriteCalls,
    writeCallsDelta: availability.previousWrites ? totalWriteCalls - totalLastWeekWrites : null,
    pagesWritten,
    pagesWrittenAndRead,
    writersAtZero,
    writersWithPages,
  };

  return {
    windows,
    availability,
    summary,
    readers,
    readerTotals,
    readsByDay: { perDay: readsByDay, total: readsByDayTotal },
    readsByClientDay,
    topPages,
    readsWithoutSlug,
    bySource,
    readsWithoutSource,
    writers,
    writerTotals,
    unreadPages,
    unreadTotal,
    changes,
    notes: {
      undatedGateLines: notes.undatedGateLines ?? 0,
      ignoredGateLines: notes.ignoredGateLines ?? 0,
      ignoredServeLines: notes.ignoredServeLines ?? 0,
    },
  };
}
