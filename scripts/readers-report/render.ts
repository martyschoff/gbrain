import type { ReportData } from './report-data.ts';

export interface RenderOptions {
  hostLabel: string;
  banner?: string;
  bannerFooter?: string;
  signOff?: string;
}

function esc(s: string): string {
  return String(s)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function deltaStr(delta: number | null): string {
  if (delta === null) return '\u2014';
  if (delta > 0) return `+${delta}`;
  if (delta < 0) return `\u2212${Math.abs(delta)}`;
  return 'same as last week';
}

function deltaColor(delta: number | null): string {
  if (delta === null) return '#5f6b76';
  if (delta > 0) return '#3d6b4f';
  if (delta < 0) return '#8a5a12';
  return '#5f6b76';
}

function kpiSubLine(delta: number | null): string {
  if (delta === null) return 'no data for last week';
  if (delta > 0) return `+${delta} vs last week`;
  if (delta < 0) return `\u2212${Math.abs(delta)} vs last week`;
  return 'same as last week';
}

function greyKpiCell(label: string, subLine: string): string {
  return `<td class="kpi" width="20%" valign="top" style="padding:12px 12px;border-left:1px solid #e3e6ea;background:#f3f4f6;">
          <div style="font-size:11px;line-height:14px;color:#6b7480;text-transform:uppercase;letter-spacing:.05em;">${esc(label)}</div>
          <div style="font-size:15px;line-height:20px;font-weight:700;color:#8a939c;padding-top:4px;">Not available</div>
          <div style="font-size:11px;line-height:15px;color:#6b7480;padding-top:3px;">${esc(subLine)}</div>
        </td>`;
}

function normalKpiCell(label: string, value: string, subLine: string, subColor: string, isFirst: boolean): string {
  const cls = isFirst ? 'kpi kpi-first' : 'kpi';
  const border = isFirst ? '' : 'border-left:1px solid #e3e6ea;';
  return `<td class="${cls}" width="20%" valign="top" style="padding:12px 12px;${border}">
          <div style="font-size:11px;line-height:14px;color:#5f6b76;text-transform:uppercase;letter-spacing:.05em;">${esc(label)}</div>
          <div style="font-size:26px;line-height:32px;font-weight:700;color:#1f3a5f;">${esc(value)}</div>
          <div style="font-size:12px;line-height:16px;color:${subColor};">${esc(subLine)}</div>
        </td>`;
}

function kpiStrip(data: ReportData): string {
  const cells: string[] = [];
  const { availability, summary } = data;

  // Cell 1: Reads
  if (!availability.reads) {
    cells.push(greyKpiCell('Reads', 'No timestamped gate log lines in this window'));
  } else {
    cells.push(normalKpiCell('Reads', String(summary.reads), kpiSubLine(summary.readsDelta), deltaColor(summary.readsDelta), true));
  }

  // Cell 2: Readers
  if (!availability.reads) {
    cells.push(greyKpiCell('Readers', 'No timestamped gate log lines in this window'));
  } else {
    cells.push(normalKpiCell('Readers', String(summary.readers), kpiSubLine(summary.readersDelta), '#5f6b76', false));
  }

  // Cell 3: Write calls
  if (!availability.writes) {
    cells.push(greyKpiCell('Write calls', 'No serve rows in this window'));
  } else {
    cells.push(normalKpiCell('Write calls', String(summary.writeCalls), kpiSubLine(summary.writeCallsDelta), '#5f6b76', false));
  }

  // Cell 4: Written & read
  if (availability.writtenPages) {
    cells.push(normalKpiCell('Written & read', String(summary.pagesWrittenAndRead), `of ${summary.pagesWritten} pages written`, '#5f6b76', false));
  } else {
    cells.push(greyKpiCell('Written & read', 'Needs page-slug logging (open question 3)'));
  }

  // Cell 5: Writers at 0% read
  if (availability.writtenPages && summary.writersWithPages > 0) {
    const valColor = summary.writersAtZero > 0 ? '#b23a2e' : '#1f3a5f';
    cells.push(`<td class="kpi" width="20%" valign="top" style="padding:12px 12px;border-left:1px solid #e3e6ea;">
          <div style="font-size:11px;line-height:14px;color:#5f6b76;text-transform:uppercase;letter-spacing:.05em;">Writers at 0% read</div>
          <div style="font-size:26px;line-height:32px;font-weight:700;color:${valColor};">${summary.writersAtZero}</div>
          <div style="font-size:12px;line-height:16px;color:#5f6b76;">of ${summary.writersWithPages} writers with logged pages</div>
        </td>`);
  } else {
    cells.push(greyKpiCell('Writers at 0% read', 'Needs page-slug logging (open question 3)'));
  }

  const explanatoryLine = availability.writtenPages
    ? 'Write calls = successful write-tool calls logged by serve, all writers. Written & read counts pages written this week, by page slug in the gate log, that another client read afterwards.'
    : 'Write calls = successful write-tool calls logged by serve, all writers. How much of what was written got read can\'t be measured until page slugs are logged.';

  return `<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="border:1px solid #e3e6ea;border-radius:4px;">
      <tr>
        ${cells.join('\n        ')}
      </tr>
    </table>
    <div style="padding-top:8px;font-size:12px;line-height:17px;color:#5f6b76;">${esc(explanatoryLine)}</div>`;
}

function readersSection(data: ReportData): string {
  if (!data.availability.reads) {
    return `<div style="font-size:15px;line-height:20px;font-weight:700;color:#1f2933;border-bottom:2px solid #1f3a5f;padding-bottom:6px;">Readers <span style="font-weight:400;color:#5f6b76;font-size:13px;">&middot; weekly reads by client name (gate log)</span></div>
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:8px;">
            <tr><td align="center" style="padding:22px 12px;background:#f3f4f6;border:1px dashed #c9ced4;border-radius:4px;color:#6b7480;">
              <div style="font-size:13px;line-height:18px;font-weight:700;color:#5f6b76;">Not available from current logs</div>
              <div style="font-size:11px;line-height:16px;padding-top:4px;">No timestamped gate log lines in this window.</div>
            </td></tr>
          </table>`;
  }

  const { readers, readerTotals } = data;
  const rows: string[] = [];

  for (let i = 0; i < readers.length; i++) {
    const r = readers[i];
    const isLast = i === readers.length - 1;
    const borderCol = isLast ? '#d9dde2' : '#eceef1';

    if (r.isSilent) {
      rows.push(`<tr>
        <td style="padding:7px 6px;border-bottom:1px solid ${borderCol};color:#8a5a12;">${esc(r.display)} <span style="font-size:11px;">(silent)</span></td>
        <td align="right" style="padding:7px 6px;border-bottom:1px solid ${borderCol};font-weight:700;color:#8a5a12;">${r.reads}</td>
        <td align="right" style="padding:7px 6px;border-bottom:1px solid ${borderCol};color:#5f6b76;">${r.lastWeek}</td>
        <td align="right" style="padding:7px 6px;border-bottom:1px solid ${borderCol};color:#8a5a12;">${r.delta === null ? '\u2014' : r.delta > 0 ? `+${r.delta}` : `\u2212${Math.abs(r.delta)}`}</td>
      </tr>`);
    } else {
      const nameCell = r.isNew
        ? `${esc(r.display)} <span style="font-size:11px;font-weight:400;color:#3d6b4f;">(new)</span>`
        : esc(r.display);
      const deltaCell = r.isNew
        ? `<td align="right" style="padding:7px 6px;border-bottom:1px solid ${borderCol};color:#3d6b4f;">new</td>`
        : `<td align="right" style="padding:7px 6px;border-bottom:1px solid ${borderCol};color:${deltaColor(r.delta)};">${r.delta === null ? '\u2014' : r.delta > 0 ? `+${r.delta}` : `\u2212${Math.abs(r.delta)}`}</td>`;
      rows.push(`<tr>
        <td style="padding:7px 6px;border-bottom:1px solid ${borderCol};font-weight:600;">${nameCell}</td>
        <td align="right" style="padding:7px 6px;border-bottom:1px solid ${borderCol};font-weight:700;">${r.reads}</td>
        <td align="right" style="padding:7px 6px;border-bottom:1px solid ${borderCol};color:#5f6b76;">${r.lastWeek}</td>
        ${deltaCell}
      </tr>`);
    }
  }

  const totalsDelta = readerTotals.delta;
  const totalsDeltaStr = totalsDelta === null ? '\u2014' : totalsDelta > 0 ? `+${totalsDelta}` : totalsDelta < 0 ? `\u2212${Math.abs(totalsDelta)}` : '0';
  const totalsDeltaColor = totalsDelta === null ? '#5f6b76' : totalsDelta > 0 ? '#3d6b4f' : totalsDelta < 0 ? '#8a5a12' : '#5f6b76';

  rows.push(`<tr style="background:#f4f6f8;font-weight:700;">
        <td style="padding:7px 6px;">All readers <span style="font-weight:400;color:#5f6b76;font-size:11px;">(${readerTotals.clientsThisWeek} this week, ${readerTotals.clientsLastWeek} last week)</span></td>
        <td align="right" style="padding:7px 6px;">${readerTotals.reads}</td>
        <td align="right" style="padding:7px 6px;">${readerTotals.lastWeek}</td>
        <td align="right" style="padding:7px 6px;color:${totalsDeltaColor};">${totalsDeltaStr}</td>
      </tr>`);

  let footnote = 'Reads = successful read-tool calls through the gate, counted per client name from the gate\'s timestamped log lines.';
  if (data.notes.undatedGateLines > 0) {
    footnote += ` ${data.notes.undatedGateLines} log lines written before timestamp logging are not counted.`;
  }

  return `<div style="font-size:15px;line-height:20px;font-weight:700;color:#1f2933;border-bottom:2px solid #1f3a5f;padding-bottom:6px;">Readers <span style="font-weight:400;color:#5f6b76;font-size:13px;">&middot; weekly reads by client name (gate log)</span></div>
    <table width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:6px;border-collapse:collapse;font-size:13px;line-height:18px;font-variant-numeric:tabular-nums;">
      <tr style="color:#5f6b76;font-size:11px;">
        <th align="left" style="padding:6px 6px;border-bottom:1px solid #d9dde2;font-weight:600;">Reader</th>
        <th align="right" style="padding:6px 6px;border-bottom:1px solid #d9dde2;font-weight:600;color:#1f2933;">Reads this week</th>
        <th align="right" style="padding:6px 6px;border-bottom:1px solid #d9dde2;font-weight:600;">Last week</th>
        <th align="right" style="padding:6px 6px;border-bottom:1px solid #d9dde2;font-weight:600;white-space:nowrap;">vs last wk</th>
      </tr>
      ${rows.join('\n      ')}
    </table>
    <div style="padding-top:6px;font-size:11px;line-height:16px;color:#5f6b76;">${esc(footnote)}</div>`;
}

function readsByDay(data: ReportData): string {
  if (!data.availability.reads) {
    return `<div style="margin-top:18px;font-size:15px;line-height:20px;font-weight:700;color:#1f2933;border-bottom:2px solid #1f3a5f;padding-bottom:6px;">Reads by day <span style="font-weight:400;color:#5f6b76;font-size:13px;">&middot; all clients (gate log, dated)</span></div>
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:8px;">
            <tr><td align="center" style="padding:22px 12px;background:#f3f4f6;border:1px dashed #c9ced4;border-radius:4px;color:#6b7480;">
              <div style="font-size:13px;line-height:18px;font-weight:700;color:#5f6b76;">Not available from current logs</div>
              <div style="font-size:11px;line-height:16px;padding-top:4px;">No timestamped gate log lines in this window.</div>
            </td></tr>
          </table>`;
  }

  const { days } = data.windows.current;
  const { perDay, total } = data.readsByDay;

  const headerCells: string[] = [];
  for (let i = 0; i < days.length; i++) {
    const d = days[i];
    const star = d.partial ? '*' : '';
    headerCells.push(`<th align="right" style="padding:6px 4px;border-bottom:1px solid #d9dde2;font-weight:600;">${esc(d.dow)}${star}<br><span style="font-weight:400;">${esc(d.dom)}</span></th>`);
  }
  headerCells.push(`<th align="right" style="padding:6px 4px;border-bottom:1px solid #d9dde2;font-weight:600;color:#1f2933;">Total</th>`);

  const dataCells: string[] = [];
  for (let i = 0; i < perDay.length; i++) {
    dataCells.push(`<td align="right" style="padding:7px 4px;">${perDay[i]}</td>`);
  }
  dataCells.push(`<td align="right" style="padding:7px 4px;font-weight:700;">${total}</td>`);

  // Footnote for partial days
  let footnote = '';
  const partialDay = days.find(d => d.partial);
  if (partialDay) {
    const runLabelMatch = data.windows.runLabel.match(/(\d{4})\s+ET/);
    const hhmm = runLabelMatch ? runLabelMatch[1] : '0000';
    footnote = `<div style="padding-top:6px;font-size:11px;line-height:16px;color:#5f6b76;">*${esc(partialDay.dow)} ${esc(partialDay.dom)} is partial: 0000 to the ${hhmm} run. Days are ET calendar days.</div>`;
  }

  // Per-client per-day table
  let clientDayBlock = '';
  if (data.readsByClientDay.length > 0) {
    const cdHeaderCells: string[] = [];
    cdHeaderCells.push(`<th align="left" style="padding:6px 4px;border-bottom:1px solid #d9dde2;font-weight:600;">Reader</th>`);
    for (let i = 0; i < days.length; i++) {
      const d = days[i];
      const star = d.partial ? '*' : '';
      cdHeaderCells.push(`<th align="right" style="padding:6px 4px;border-bottom:1px solid #d9dde2;font-weight:600;">${esc(d.dow)}${star}<br><span style="font-weight:400;">${esc(d.dom)}</span></th>`);
    }
    cdHeaderCells.push(`<th align="right" style="padding:6px 4px;border-bottom:1px solid #d9dde2;font-weight:600;color:#1f2933;">Total</th>`);

    const cdRows: string[] = [];
    for (const row of data.readsByClientDay) {
      const cells: string[] = [];
      cells.push(`<td style="padding:7px 4px;font-weight:600;">${esc(row.display)}</td>`);
      for (let i = 0; i < row.perDay.length; i++) {
        cells.push(`<td align="right" style="padding:7px 4px;">${row.perDay[i]}</td>`);
      }
      cells.push(`<td align="right" style="padding:7px 4px;font-weight:700;">${row.total}</td>`);
      cdRows.push(`<tr>${cells.join('')}</tr>`);
    }

    clientDayBlock = `<div style="margin-top:18px;font-size:15px;line-height:20px;font-weight:700;color:#1f2933;border-bottom:2px solid #1f3a5f;padding-bottom:6px;">Reads per client per day <span style="font-weight:400;color:#5f6b76;font-size:13px;">&middot; gate log, dated</span></div>
    <table width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:6px;border-collapse:collapse;font-size:13px;line-height:18px;font-variant-numeric:tabular-nums;">
      <tr style="color:#5f6b76;font-size:11px;">
        ${cdHeaderCells.join('\n        ')}
      </tr>
      ${cdRows.join('\n      ')}
    </table>`;
  }

  return `<div style="margin-top:18px;font-size:15px;line-height:20px;font-weight:700;color:#1f2933;border-bottom:2px solid #1f3a5f;padding-bottom:6px;">Reads by day <span style="font-weight:400;color:#5f6b76;font-size:13px;">&middot; all clients (gate log, dated)</span></div>
    <table width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:6px;border-collapse:collapse;font-size:13px;line-height:18px;font-variant-numeric:tabular-nums;">
      <tr style="color:#5f6b76;font-size:11px;">
        ${headerCells.join('\n        ')}
      </tr>
      <tr style="font-weight:600;">
        ${dataCells.join('\n        ')}
      </tr>
    </table>
    ${footnote}
    ${clientDayBlock}`;
}

function pagesAndSources(data: ReportData): string {
  const { availability, topPages, readsWithoutSlug, bySource, readsWithoutSource } = data;

  let pagesContent: string;
  let pagesHeadingColor: string;
  let pagesHeadingBorder: string;

  if (availability.pageSlugs) {
    pagesHeadingColor = '#1f2933';
    pagesHeadingBorder = '#1f3a5f';
    const rows: string[] = [];
    const top10 = topPages.slice(0, 10);
    for (const p of top10) {
      rows.push(`<tr>
        <td style="padding:7px 6px;border-bottom:1px solid #eceef1;word-break:break-all;">${esc(p.slug)}</td>
        <td align="right" style="padding:7px 6px;border-bottom:1px solid #eceef1;">${p.reads}</td>
        <td align="right" style="padding:7px 6px;border-bottom:1px solid #eceef1;">${p.readers}</td>
      </tr>`);
    }
    pagesContent = `<table width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:6px;border-collapse:collapse;font-size:13px;line-height:18px;font-variant-numeric:tabular-nums;">
      <tr style="color:#5f6b76;font-size:11px;">
        <th align="left" style="padding:6px 6px;border-bottom:1px solid #d9dde2;font-weight:600;">Page</th>
        <th align="right" style="padding:6px 6px;border-bottom:1px solid #d9dde2;font-weight:600;">Reads</th>
        <th align="right" style="padding:6px 6px;border-bottom:1px solid #d9dde2;font-weight:600;">Readers</th>
      </tr>
      ${rows.join('\n      ')}
    </table>
    <div style="padding-top:6px;font-size:11px;line-height:16px;color:#5f6b76;">${readsWithoutSlug} reads named no page (searches and similar).</div>
    <div style="padding-top:6px;font-size:11px;line-height:16px;color:#5f6b76;">Searches don't name a page, so search reads are not counted here.</div>`;
  } else {
    pagesHeadingColor = '#6b7480';
    pagesHeadingBorder = '#c9ced4';
    pagesContent = `<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:8px;">
            <tr><td align="center" style="padding:22px 12px;background:#f3f4f6;border:1px dashed #c9ced4;border-radius:4px;color:#6b7480;">
              <div style="font-size:13px;line-height:18px;font-weight:700;color:#5f6b76;">Not available from current logs</div>
              <div style="font-size:11px;line-height:16px;padding-top:4px;">No log records which page was read.</div>
            </td></tr>
          </table>
    <div style="padding-top:6px;font-size:11px;line-height:16px;color:#5f6b76;">Searches don't name a page, so search reads are not counted here.</div>`;
  }

  let sourcesContent: string;
  let sourcesHeadingColor: string;
  let sourcesHeadingBorder: string;

  if (availability.sources) {
    sourcesHeadingColor = '#1f2933';
    sourcesHeadingBorder = '#1f3a5f';
    const rows: string[] = [];
    for (const s of bySource) {
      rows.push(`<tr>
        <td style="padding:7px 6px;border-bottom:1px solid #eceef1;">${esc(s.source)}</td>
        <td align="right" style="padding:7px 6px;border-bottom:1px solid #eceef1;">${s.reads}</td>
        <td align="right" style="padding:7px 6px;border-bottom:1px solid #eceef1;">${Math.round(s.share * 100)}%</td>
      </tr>`);
    }
    sourcesContent = `<table width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:6px;border-collapse:collapse;font-size:13px;line-height:18px;font-variant-numeric:tabular-nums;">
      <tr style="color:#5f6b76;font-size:11px;">
        <th align="left" style="padding:6px 6px;border-bottom:1px solid #d9dde2;font-weight:600;">Source</th>
        <th align="right" style="padding:6px 6px;border-bottom:1px solid #d9dde2;font-weight:600;">Reads</th>
        <th align="right" style="padding:6px 6px;border-bottom:1px solid #d9dde2;font-weight:600;">Share</th>
      </tr>
      ${rows.join('\n      ')}
    </table>
    <div style="padding-top:6px;font-size:11px;line-height:16px;color:#5f6b76;">${readsWithoutSource} reads named no source.</div>
    <div style="padding-top:4px;font-size:11px;line-height:16px;color:#5f6b76;">Share = reads naming the source / reads naming any source; a read can name several sources, so shares can add to more than 100%.</div>`;
  } else {
    sourcesHeadingColor = '#6b7480';
    sourcesHeadingBorder = '#c9ced4';
    sourcesContent = `<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:8px;">
            <tr><td align="center" style="padding:22px 12px;background:#f3f4f6;border:1px dashed #c9ced4;border-radius:4px;color:#6b7480;">
              <div style="font-size:13px;line-height:18px;font-weight:700;color:#5f6b76;">Not available from current logs</div>
              <div style="font-size:11px;line-height:16px;padding-top:4px;">No log records which source was read.</div>
            </td></tr>
          </table>`;
  }

  return `<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
      <tr>
        <td class="half" width="50%" valign="top" style="padding-right:10px;">
          <div style="font-size:15px;line-height:20px;font-weight:700;color:${pagesHeadingColor};border-bottom:2px solid ${pagesHeadingBorder};padding-bottom:6px;">Most-read pages</div>
          ${pagesContent}
        </td>
        <td class="half half-r" width="50%" valign="top" style="padding-left:10px;">
          <div style="font-size:15px;line-height:20px;font-weight:700;color:${sourcesHeadingColor};border-bottom:2px solid ${sourcesHeadingBorder};padding-bottom:6px;">Reads by source</div>
          ${sourcesContent}
        </td>
      </tr>
    </table>`;
}

function writersSection(data: ReportData): string {
  const { availability, writers, writerTotals } = data;

  if (!availability.writes) {
    return `<div style="font-size:15px;line-height:20px;font-weight:700;color:#1f2933;border-bottom:2px solid #1f3a5f;padding-bottom:6px;">Writers <span style="font-weight:400;color:#5f6b76;font-size:13px;">&middot; write calls logged by serve, by writer</span></div>
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:8px;">
            <tr><td align="center" style="padding:22px 12px;background:#f3f4f6;border:1px dashed #c9ced4;border-radius:4px;color:#6b7480;">
              <div style="font-size:13px;line-height:18px;font-weight:700;color:#5f6b76;">Not available from current logs</div>
              <div style="font-size:11px;line-height:16px;padding-top:4px;">No serve rows in this window.</div>
            </td></tr>
          </table>`;
  }

  const rows: string[] = [];
  const writerCount = writers.length;

  if (availability.writtenPages) {
    for (let i = 0; i < writers.length; i++) {
      const w = writers[i];
      const nameCell = w.isNew
        ? `${esc(w.display)} <span style="font-size:11px;font-weight:400;color:#3d6b4f;">(new)</span>`
        : esc(w.display);

      let readAtLeastOnce: string;
      let pctReadCell: string;

      if (w.pagesWritten === null || w.pagesWritten === 0) {
        readAtLeastOnce = '\u2014';
        pctReadCell = `<td align="center" style="padding:7px 6px;border-bottom:1px solid #eceef1;">\u2014</td>`;
      } else {
        readAtLeastOnce = `${w.pagesRead ?? 0} of ${w.pagesWritten}`;
        if (w.pctRead !== null && w.pctRead === 0) {
          pctReadCell = `<td align="center" style="padding:7px 6px;border-bottom:1px solid #eceef1;background:#fdf1ef;border-left:4px solid #b23a2e;color:#b23a2e;font-weight:700;">0%</td>`;
        } else if (w.pctRead !== null) {
          pctReadCell = `<td align="center" style="padding:7px 6px;border-bottom:1px solid #eceef1;">${Math.round(w.pctRead * 100)}%</td>`;
        } else {
          pctReadCell = `<td align="center" style="padding:7px 6px;border-bottom:1px solid #eceef1;">\u2014</td>`;
        }
      }

      rows.push(`<tr>
        <td style="padding:7px 6px;border-bottom:1px solid #eceef1;font-weight:600;">${nameCell}</td>
        <td align="right" style="padding:7px 6px;border-bottom:1px solid #eceef1;">${w.writeCalls}</td>
        <td align="center" style="padding:7px 6px;border-bottom:1px solid #eceef1;">${readAtLeastOnce}</td>
        ${pctReadCell}
      </tr>`);
    }
  } else {
    // rowspan grey block
    for (let i = 0; i < writers.length; i++) {
      const w = writers[i];
      const nameCell = w.isNew
        ? `${esc(w.display)} <span style="font-size:11px;font-weight:400;color:#3d6b4f;">(new)</span>`
        : esc(w.display);

      if (i === 0) {
        rows.push(`<tr>
        <td style="padding:7px 6px;border-bottom:1px solid #eceef1;font-weight:600;">${nameCell}</td>
        <td align="right" style="padding:7px 6px;border-bottom:1px solid #eceef1;">${w.writeCalls}</td>
        <td colspan="2" rowspan="${writerCount + 1}" align="center" valign="middle" style="padding:12px 10px;background:#f3f4f6;border-left:1px dashed #c9ced4;color:#6b7480;">
          <div style="font-size:13px;line-height:18px;font-weight:700;color:#5f6b76;">Not available</div>
          <div style="font-size:11px;line-height:16px;padding-top:3px;">Needs page-slug logging<br>(open question 3)</div>
        </td>
      </tr>`);
      } else {
        rows.push(`<tr>
        <td style="padding:7px 6px;border-bottom:1px solid #eceef1;font-weight:600;">${nameCell}</td>
        <td align="right" style="padding:7px 6px;border-bottom:1px solid #eceef1;">${w.writeCalls}</td>
      </tr>`);
      }
    }
  }

  rows.push(`<tr style="background:#f4f6f8;font-weight:700;">
        <td style="padding:7px 6px;">All writers</td>
        <td align="right" style="padding:7px 6px;">${writerTotals.writeCalls}</td>
        <td colspan="2" align="center" style="padding:7px 6px;background:#eceef1;color:#8a939c;font-weight:400;">&mdash;</td>
      </tr>`);

  let footnote = 'Write calls = successful calls of a write tool (put_page, remember, capture, update_page and similar), from serve\'s request log. One page written several times counts several times.';
  if (availability.writtenPages) {
    footnote += ' Read at least once counts the pages a writer wrote this week (gate log, by page slug) that another client read afterwards. Read at least once counts only reads that name the page; pages found only through search are not matched.';
  } else {
    footnote += ' Whether anyone later read what a writer added needs the page slug, which current logs do not record.';
  }

  // Red dashed box
  let redBox: string;
  if (availability.writtenPages) {
    let boxText: string;
    if (data.unreadTotal === 0) {
      boxText = 'Every page written this week was opened by name by another client.';
    } else {
      boxText = `${data.unreadTotal} pages written this week were not opened by name by another client.`;
    }
    let unreadList = '';
    if (data.unreadPages.length > 0) {
      const items = data.unreadPages.map(p => `<span style="font-family:monospace;font-size:11px;">${esc(p.slug)}</span> \u00b7 ${esc(p.writer)}`);
      if (data.unreadTotal > data.unreadPages.length) {
        items.push(`\u2026 and ${data.unreadTotal - data.unreadPages.length} more`);
      }
      unreadList = '<br>' + items.join('<br>');
    }
    redBox = `<div style="margin-top:14px;padding:10px 12px;border:1px dashed #d9a3a0;border-radius:4px;background:#fdf6f5;font-size:12px;line-height:17px;color:#5f6b76;">
      <span style="display:inline-block;padding:2px 8px;background:#fdf1ef;border-left:4px solid #b23a2e;color:#b23a2e;font-weight:700;">not opened by name</span>
      <span style="padding-left:6px;">${boxText}${unreadList}</span>
    </div>
    <div style="padding-top:6px;font-size:11px;line-height:16px;color:#5f6b76;">Counts only reads that name the page; pages found only through search are not matched.</div>`;
  } else {
    redBox = `<div style="margin-top:14px;padding:10px 12px;border:1px dashed #d9a3a0;border-radius:4px;background:#fdf6f5;font-size:12px;line-height:17px;color:#5f6b76;">
      <span style="display:inline-block;padding:2px 8px;background:#fdf1ef;border-left:4px solid #b23a2e;color:#b23a2e;font-weight:700;">not opened by name</span>
      <span style="padding-left:6px;">Highlight shown once open question 3 is on. It will mark pages that were written but not opened by name by another client. It can't be computed from current logs.</span>
    </div>
    <div style="padding-top:6px;font-size:11px;line-height:16px;color:#5f6b76;">Counts only reads that name the page; pages found only through search are not matched.</div>`;
  }

  return `<div style="font-size:15px;line-height:20px;font-weight:700;color:#1f2933;border-bottom:2px solid #1f3a5f;padding-bottom:6px;">Writers <span style="font-weight:400;color:#5f6b76;font-size:13px;">&middot; write calls logged by serve, by writer</span></div>
    <table width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:6px;border-collapse:collapse;font-size:13px;line-height:18px;font-variant-numeric:tabular-nums;">
      <tr style="color:#5f6b76;font-size:11px;">
        <th align="left" style="padding:6px 6px;border-bottom:1px solid #d9dde2;font-weight:600;">Writer</th>
        <th align="right" style="padding:6px 6px;border-bottom:1px solid #d9dde2;font-weight:600;">Write calls</th>
        <th align="center" style="padding:6px 6px;border-bottom:1px solid #d9dde2;font-weight:600;color:#8a939c;">Read at least once</th>
        <th align="center" style="padding:6px 6px;border-bottom:1px solid #d9dde2;font-weight:600;color:#8a939c;">% read</th>
      </tr>
      ${rows.join('\n      ')}
    </table>
    <div style="padding-top:6px;font-size:11px;line-height:16px;color:#5f6b76;">${esc(footnote)}</div>
    ${redBox}`;
}

function changesSection(data: ReportData): string {
  const { changes, windows, availability } = data;

  if (!availability.previousReads && !availability.previousWrites) {
    return `<div style="font-size:15px;line-height:20px;font-weight:700;color:#1f2933;border-bottom:2px solid #1f3a5f;padding-bottom:6px;">Changes vs last week <span style="font-weight:400;color:#5f6b76;font-size:13px;">&middot; ${esc(windows.previous.rangeLabel)}</span></div>
    <table width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:4px;border-collapse:collapse;font-size:13px;line-height:19px;">
      <tr>
        <td width="170" valign="top" style="padding:8px 8px 8px 0;border-bottom:1px solid #eceef1;color:#5f6b76;font-weight:700;">No comparison</td>
        <td valign="top" style="padding:8px 0;border-bottom:1px solid #eceef1;">No dated log data for last week.</td>
      </tr>
    </table>`;
  }

  const newReadersText = changes.newReaders.length > 0
    ? changes.newReaders.map(r => `${esc(r.display)}: ${r.reads} reads, none last week.`).join(' ')
    : 'None.';

  const wentSilentText = changes.wentSilent.length > 0
    ? changes.wentSilent.map(r => `${esc(r.display)}: 0 reads this week, ${r.lastWeek} last week.`).join(' ')
    : 'None.';

  const newWritersText = changes.newWriters.length > 0
    ? changes.newWriters.map(r => `${esc(r.display)}: first write calls this week, ${r.writeCalls}.`).join(' ')
    : 'None.';

  const t = changes.totals;
  const readsDeltaStr = t.readsDelta !== null ? ` (+${t.readsDelta})` : '';
  const writesDeltaStr = t.writesDelta !== null ? ` (+${t.writesDelta})` : '';
  const totalsText = `Reads ${t.reads} vs ${t.lastReads}${readsDeltaStr}. Write calls ${t.writes} vs ${t.lastWrites}${writesDeltaStr}.`;

  return `<div style="font-size:15px;line-height:20px;font-weight:700;color:#1f2933;border-bottom:2px solid #1f3a5f;padding-bottom:6px;">Changes vs last week <span style="font-weight:400;color:#5f6b76;font-size:13px;">&middot; ${esc(windows.previous.rangeLabel)}</span></div>
    <table width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:4px;border-collapse:collapse;font-size:13px;line-height:19px;">
      <tr>
        <td width="170" valign="top" style="padding:8px 8px 8px 0;border-bottom:1px solid #eceef1;color:#3d6b4f;font-weight:700;">New readers</td>
        <td valign="top" style="padding:8px 0;border-bottom:1px solid #eceef1;">${newReadersText}</td>
      </tr>
      <tr>
        <td valign="top" style="padding:8px 8px 8px 0;border-bottom:1px solid #eceef1;color:#8a5a12;font-weight:700;">Went silent</td>
        <td valign="top" style="padding:8px 0;border-bottom:1px solid #eceef1;">${wentSilentText}</td>
      </tr>
      <tr>
        <td valign="top" style="padding:8px 8px 8px 0;border-bottom:1px solid #eceef1;color:#1f3a5f;font-weight:700;">New writers</td>
        <td valign="top" style="padding:8px 0;border-bottom:1px solid #eceef1;">${newWritersText}</td>
      </tr>
      <tr>
        <td valign="top" style="padding:8px 8px 8px 0;color:#5f6b76;font-weight:700;">Totals</td>
        <td valign="top" style="padding:8px 0;">${totalsText}</td>
      </tr>
    </table>`;
}

function footer(options: RenderOptions): string {
  let content = 'Counted from the gate (port 8767) and serve (port 8766) logs on the 48. Clients shown by name; no addresses, tokens or query text. Standalone launchd job, Fridays 0400 ET.';
  if (options.bannerFooter) {
    content += `<br>\n      <b style="color:#6b4e00;">${esc(options.bannerFooter)}</b>: not measured from any log.`;
  }
  if (options.signOff) {
    content += `<br>\n      &mdash; ${esc(options.signOff)}`;
  }
  return `<tr><td class="px" style="padding:20px 28px 22px 28px;">
    <div style="border-top:1px solid #e3e6ea;padding-top:10px;font-size:11px;line-height:16px;color:#7a848d;">
      ${content}
    </div>
  </td></tr>`;
}

export function renderHtml(data: ReportData, options: RenderOptions): string {
  const { windows } = data;
  const headerBorderRadius = options.banner ? 'border-radius:6px 6px 0 0;' : 'border-radius:6px 6px 0 0;';

  const bannerRow = options.banner
    ? `\n  <!-- banner -->\n  <tr><td class="px" style="padding:8px 28px;background:#fff4d6;border-bottom:1px solid #efd48a;border-radius:6px 6px 0 0;font-size:12px;line-height:16px;color:#6b4e00;font-weight:700;letter-spacing:.06em;text-align:center;">${esc(options.banner)}</td></tr>\n`
    : '';

  const headerRow = `<tr><td class="px" style="padding:22px 28px 18px 28px;background:#1f3a5f;color:#ffffff;${options.banner ? '' : 'border-radius:6px 6px 0 0;'}">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" class="hd-tbl">
      <tr>
        <td style="font-size:22px;line-height:28px;font-weight:700;color:#ffffff;">gbrain readers <span style="font-weight:400;color:#b9c7da;">&middot; weekly report</span></td>
        <td class="hd-r" align="right" style="font-size:12px;line-height:18px;color:#b9c7da;">${esc(options.hostLabel)}</td>
      </tr>
      <tr>
        <td colspan="2" style="padding-top:6px;font-size:14px;line-height:20px;color:#e3e9f1;">Week ${esc(windows.current.rangeLabelYear)}<span class="hide-sm"> &middot; </span><br class="br-sm">run ${esc(windows.runLabel)}</td>
      </tr>
    </table>
  </td></tr>`;

  const kpiSection = `<tr><td class="px" style="padding:20px 28px 6px 28px;">
    ${kpiStrip(data)}
  </td></tr>`;

  const readersSectionHtml = `<tr><td class="px" style="padding:22px 28px 4px 28px;">
    ${readersSection(data)}
    ${readsByDay(data)}
  </td></tr>`;

  const pagesSourcesSection = `<tr><td class="px" style="padding:22px 28px 4px 28px;">
    ${pagesAndSources(data)}
  </td></tr>`;

  const writersSectionHtml = `<tr><td class="px" style="padding:22px 28px 4px 28px;">
    ${writersSection(data)}
  </td></tr>`;

  const changesSectionHtml = `<tr><td class="px" style="padding:22px 28px 4px 28px;">
    ${changesSection(data)}
  </td></tr>`;

  const footerHtml = footer(options);

  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>gbrain readers: weekly report</title>
<style>
  /* Only the page backdrop lives here; every email element uses inline CSS. */
  .br-sm { display: none; }
  html, body { margin: 0; padding: 0; background: #eceef1; }
  table, td, th, div { box-sizing: border-box; }
  body { padding: 24px 0 32px 0; }
  @media (max-width: 660px) {
    .card { width: 100% !important; }
  }
  @media (max-width: 480px) {
    .outer { padding-left: 0 !important; padding-right: 0 !important; }
    body { padding: 12px 0 20px 0; }
    .px { padding-left: 16px !important; padding-right: 16px !important; }
    .kpi { display: block !important; width: 100% !important; border-left: 0 !important; border-top: 1px solid #e3e6ea !important; }
    .kpi-first { border-top: 0 !important; }
    .half { display: block !important; width: 100% !important; padding-left: 0 !important; padding-right: 0 !important; }
    .half-r { padding-top: 18px !important; }
    .hd-tbl, .hd-tbl > tbody, .hd-tbl > tbody > tr, .hd-tbl > tbody > tr > td { display: block !important; width: 100% !important; }
    .hd-r { text-align: left !important; padding-top: 4px !important; white-space: nowrap !important; }
    .hide-sm { display: none !important; }
    .br-sm { display: inline !important; }
  }
</style>
</head>
<body style="margin:0;padding:24px 0 32px 0;background:#eceef1;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:#eceef1;">
<tr><td align="center" class="outer" style="padding:0 8px;">

<!-- ======== email card, 640px ======== -->
<table role="presentation" width="640" cellpadding="0" cellspacing="0" border="0" class="card" style="width:100%;max-width:640px;background:#ffffff;border:1px solid #d9dde2;border-radius:6px;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#1f2933;font-variant-numeric:tabular-nums;font-feature-settings:'tnum' 1;">
${bannerRow}
  ${headerRow}
  ${kpiSection}
  ${readersSectionHtml}
  ${pagesSourcesSection}
  ${writersSectionHtml}
  ${changesSectionHtml}
  ${footerHtml}

</table>
<!-- ======== /email card ======== -->

</td></tr>
</table>
</body>
</html>`;
}

export function renderText(data: ReportData, options: RenderOptions): string {
  const lines: string[] = [];
  const { windows, summary, availability } = data;

  lines.push(`gbrain readers \u00b7 weekly report`);
  lines.push(`Week ${windows.current.rangeLabelYear} \u00b7 run ${windows.runLabel}`);
  lines.push(`Host: ${options.hostLabel}`);
  if (options.banner) {
    lines.push(`*** ${options.banner} ***`);
  }
  lines.push('');

  // KPI line
  const readsKpi = availability.reads ? `${summary.reads} reads` : 'Not available';
  const readersKpi = availability.reads ? `${summary.readers} readers` : 'Not available';
  const writesKpi = availability.writes ? `${summary.writeCalls} write calls` : 'Not available';
  const writtenReadKpi = availability.writtenPages ? `${summary.pagesWrittenAndRead} of ${summary.pagesWritten} pages written` : 'Not available';
  const writersZeroKpi = (availability.writtenPages && summary.writersWithPages > 0) ? `${summary.writersAtZero} writers at 0% read` : 'Not available';
  lines.push(`KPIs: ${readsKpi} | ${readersKpi} | ${writesKpi} | ${writtenReadKpi} | ${writersZeroKpi}`);
  lines.push('');

  // Readers table
  lines.push('Readers \u00b7 weekly reads by client name (gate log)');
  lines.push('-'.repeat(60));
  if (availability.reads && data.readers.length > 0) {
    for (const r of data.readers) {
      const tag = r.isNew ? ' (new)' : r.isSilent ? ' (silent)' : '';
      const deltaStr = r.delta === null ? '\u2014' : r.delta > 0 ? `+${r.delta}` : r.delta < 0 ? `\u2212${Math.abs(r.delta)}` : '0';
      lines.push(`  ${r.display}${tag}: ${r.reads} reads (last week: ${r.lastWeek}, vs: ${deltaStr})`);
    }
    lines.push(`  All readers (${data.readerTotals.clientsThisWeek} this week, ${data.readerTotals.clientsLastWeek} last week): ${data.readerTotals.reads} reads`);
  } else {
    lines.push('  Not available');
  }
  lines.push('');

  // Reads by day
  lines.push('Reads by day \u00b7 all clients (gate log, dated)');
  lines.push('-'.repeat(60));
  if (availability.reads) {
    const dayParts = data.windows.current.days.map((d, i) => {
      const star = d.partial ? '*' : '';
      return `${d.dow}${star} ${d.dom}: ${data.readsByDay.perDay[i] ?? 0}`;
    });
    lines.push(`  ${dayParts.join(' | ')}`);
    lines.push(`  Total: ${data.readsByDay.total}`);
  } else {
    lines.push('  Not available');
  }
  lines.push('');

  // Top pages
  lines.push('Most-read pages');
  lines.push('-'.repeat(60));
  if (availability.pageSlugs && data.topPages.length > 0) {
    for (const p of data.topPages.slice(0, 10)) {
      lines.push(`  ${p.slug}: ${p.reads} reads, ${p.readers} readers`);
    }
  } else {
    lines.push('  Not available');
  }
  lines.push(`  Searches don't name a page, so search reads are not counted here.`);
  lines.push('');

  // Sources
  lines.push('Reads by source');
  lines.push('-'.repeat(60));
  if (availability.sources && data.bySource.length > 0) {
    for (const s of data.bySource) {
      lines.push(`  ${s.source}: ${s.reads} reads (${Math.round(s.share * 100)}%)`);
    }
    lines.push('  Share = reads naming the source / reads naming any source; a read can name several sources, so shares can add to more than 100%.');
  } else {
    lines.push('  Not available');
  }
  lines.push('');

  // Writers
  lines.push('Writers \u00b7 write calls logged by serve, by writer');
  lines.push('-'.repeat(60));
  if (availability.writes && data.writers.length > 0) {
    for (const w of data.writers) {
      const tag = w.isNew ? ' (new)' : '';
      const readInfo = availability.writtenPages && w.pagesWritten !== null && w.pagesWritten !== 0 ? `, ${w.pagesRead ?? 0} of ${w.pagesWritten} read` : '';
      lines.push(`  ${w.display}${tag}: ${w.writeCalls} write calls${readInfo}`);
    }
    lines.push(`  All writers: ${data.writerTotals.writeCalls} write calls`);
  } else {
    lines.push('  Not available');
  }
  lines.push('');

  // Not opened by name
  if (availability.writtenPages) {
    lines.push('Not opened by name');
    lines.push('-'.repeat(60));
    if (data.unreadTotal === 0) {
      lines.push('  Every page written this week was opened by name by another client.');
    } else {
      lines.push(`  ${data.unreadTotal} pages written this week were not opened by name by another client.`);
      for (const p of data.unreadPages) {
        lines.push(`    ${p.slug} \u00b7 ${p.writer}`);
      }
    }
    lines.push('  Counts only reads that name the page; pages found only through search are not matched.');
    lines.push('');
  }

  // Changes
  lines.push(`Changes vs last week \u00b7 ${windows.previous.rangeLabel}`);
  lines.push('-'.repeat(60));
  if (!availability.previousReads && !availability.previousWrites) {
    lines.push('  No comparison: No dated log data for last week.');
  } else {
    const nr = data.changes.newReaders.length > 0
      ? data.changes.newReaders.map(r => `${r.display}: ${r.reads} reads, none last week.`).join(' ')
      : 'None.';
    const ws = data.changes.wentSilent.length > 0
      ? data.changes.wentSilent.map(r => `${r.display}: 0 reads this week, ${r.lastWeek} last week.`).join(' ')
      : 'None.';
    const nw = data.changes.newWriters.length > 0
      ? data.changes.newWriters.map(r => `${r.display}: first write calls this week, ${r.writeCalls}.`).join(' ')
      : 'None.';
    lines.push(`  New readers: ${nr}`);
    lines.push(`  Went silent: ${ws}`);
    lines.push(`  New writers: ${nw}`);
    const t = data.changes.totals;
    const rd = t.readsDelta !== null ? ` (+${t.readsDelta})` : '';
    const wd = t.writesDelta !== null ? ` (+${t.writesDelta})` : '';
    lines.push(`  Totals: Reads ${t.reads} vs ${t.lastReads}${rd}. Write calls ${t.writes} vs ${t.lastWrites}${wd}.`);
  }
  lines.push('');

  // Footer
  lines.push('Counted from the gate (port 8767) and serve (port 8766) logs on the 48. Clients shown by name; no addresses, tokens or query text. Standalone launchd job, Fridays 0400 ET.');
  if (options.bannerFooter) {
    lines.push(`${options.bannerFooter}: not measured from any log.`);
  }
  if (options.signOff) {
    lines.push(`\u2014 ${options.signOff}`);
  }

  return lines.join('\n');
}

export function reportSubject(data: ReportData): string {
  return `gbrain readers weekly report: ${data.windows.current.rangeLabelYear}`;
}
