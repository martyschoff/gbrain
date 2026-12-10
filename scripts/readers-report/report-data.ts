import type { Windows } from './types.ts';

export interface ReaderRow {
  /** Client identifier */
  client: string;
  /** Display name for the client */
  display: string;
  /** Total reads for this client */
  reads: number;
  /** Reads from last week */
  lastWeek: number;
  /** Change in reads from last week */
  delta: number;
  /** Whether this is a new client */
  isNew: boolean;
  /** Whether this client has been silent (no reads) */
  isSilent: boolean;
}

export interface WriterRow {
  /** Writer identifier */
  writer: string;
  /** Display name for the writer */
  display: string;
  /** Number of write calls made */
  writeCalls: number;
  /** Whether this is a new writer */
  isNew: boolean;
  /** Number of pages written */
  pagesWritten: number | null;
  /** Number of pages read */
  pagesRead: number | null;
  /** Percentage of pages read */
  pctRead: number | null;
}

export interface PageRow {
  /** Page slug */
  slug: string;
  /** Total reads for this page */
  reads: number;
  /** Number of unique readers */
  readers: number;
}

export interface SourceRow {
  /** Source identifier */
  source: string;
  /** Total reads from this source */
  reads: number;
  /** Percentage share of total reads */
  share: number;
}

export interface ClientDayRow {
  /** Client identifier */
  client: string;
  /** Display name for the client */
  display: string;
  /** Reads per day */
  perDay: number[];
  /** Total reads for this client */
  total: number;
}

export interface UnreadPage {
  /** Page slug */
  slug: string;
  /** Writer who created the page */
  writer: string;
}

export interface ReportData {
  /** Time windows for the report */
  windows: Windows;
  /** Availability flags for different data types */
  availability: {
    /** At least one dated gate event (any op/status) inside the current window */
    reads: boolean;
    /** Same, previous window */
    previousReads: boolean;
    /** At least one serve row inside the current window */
    writes: boolean;
    /** Same, previous window */
    previousWrites: boolean;
    /** At least one successful read event with a slug in the current window */
    pageSlugs: boolean;
    /** At least one successful read event with a source in the current window */
    sources: boolean;
    /** At least one successful write event with a slug in the current window */
    writtenPages: boolean;
  };
  /** Summary statistics */
  summary: {
    /** Total reads */
    reads: number;
    /** Change in reads from previous period */
    readsDelta: number | null;
    /** Number of unique readers */
    readers: number;
    /** Change in readers from previous period */
    readersDelta: number | null;
    /** Total write calls */
    writeCalls: number;
    /** Change in write calls from previous period */
    writeCallsDelta: number | null;
    /** Total pages written */
    pagesWritten: number;
    /** Pages written and read */
    pagesWrittenAndRead: number;
    /** Writers with zero reads */
    writersAtZero: number;
    /** Writers with pages */
    writersWithPages: number;
  };
  /** Reader data */
  readers: ReaderRow[];
  /** Reader totals */
  readerTotals: {
    /** Total reads */
    reads: number;
    /** Reads from last week */
    lastWeek: number;
    /** Change in reads from last week */
    delta: number | null;
    /** Number of clients this week */
    clientsThisWeek: number;
    /** Number of clients last week */
    clientsLastWeek: number;
  };
  /** Reads by day */
  readsByDay: { perDay: number[]; total: number };
  /** Reads by client day */
  readsByClientDay: ClientDayRow[];
  /** Top pages */
  topPages: PageRow[];
  /** Number of reads without slug */
  readsWithoutSlug: number;
  /** Reads by source */
  bySource: SourceRow[];
  /** Number of reads without source */
  readsWithoutSource: number;
  /** Writer data */
  writers: WriterRow[];
  /** Writer totals */
  writerTotals: { writeCalls: number; lastWeek: number };
  /** Unread pages */
  unreadPages: UnreadPage[];
  /** Total unread pages */
  unreadTotal: number;
  /** Changes in readers/writers */
  changes: {
    /** New readers */
    newReaders: { display: string; reads: number }[];
    /** Went silent readers */
    wentSilent: { display: string; lastWeek: number }[];
    /** New writers */
    newWriters: { display: string; writeCalls: number }[];
    /** Change totals */
    totals: {
      /** Total reads */
      reads: number;
      /** Reads from last period */
      lastReads: number;
      /** Change in reads */
      readsDelta: number | null;
      /** Total writes */
      writes: number;
      /** Writes from last period */
      lastWrites: number;
      /** Change in writes */
      writesDelta: number | null;
    };
  };
  /** Notes about data processing */
  notes: {
    /** Number of undated gate lines */
    undatedGateLines: number;
    /** Number of ignored gate lines */
    ignoredGateLines: number;
    /** Number of ignored serve lines */
    ignoredServeLines: number;
  };
}
