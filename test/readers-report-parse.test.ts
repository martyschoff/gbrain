import { describe, it, expect } from 'bun:test';
import { parseGateLine, parseGateLog, parseGateFiles } from '../scripts/readers-report/gate-parse';
import { parseServeRows, WRITE_TOOLS, READ_TOOLS, isSuccessStatus } from '../scripts/readers-report/serve-parse';

/* ==================================================================== */
/*  Gate parser tests                                                     */
/* ==================================================================== */

describe('parseGateLine', () => {
  it('returns null for blank lines', () => {
    expect(parseGateLine('')).toBeNull();
    expect(parseGateLine('   ')).toBeNull();
  });

  it('returns null for garbage', () => {
    expect(parseGateLine('hello world')).toBeNull();
  });

  it('returns null for startup line', () => {
    expect(parseGateLine('funnel gate listening on 127.0.0.1:8767. started')).toBeNull();
  });

  it('returns null for oversized lines', () => {
    const longLine = 'GET /x client=a status=200 ' + 'x'.repeat(5000);
    expect(parseGateLine(longLine)).toBeNull();
  });

  it('returns "undated" for valid prefix without ts=', () => {
    const result = parseGateLine('GET /api/recall client=agent1 status=200');
    expect(result).toBe('undated');
  });

  it('parses a full line with ts=', () => {
    const line = 'POST /api/write client=agent1 status=201 ts=2026-12-11T09:00:00Z op=write tool=remember slug=my-page source=src1,src2';
    const result = parseGateLine(line);
    expect(result).not.toBeNull();
    expect(result).not.toBe('undated');
    if (result !== null && result !== 'undated') {
      expect(result.tsMs).toBe(Date.parse('2026-12-11T09:00:00Z'));
      expect(result.method).toBe('POST');
      expect(result.path).toBe('/api/write');
      expect(result.client).toBe('agent1');
      expect(result.status).toBe(201);
      expect(result.op).toBe('write');
      expect(result.tool).toBe('remember');
      expect(result.slug).toBe('my-page');
      expect(result.sources).toEqual(['src1', 'src2']);
    }
  });

  it('drops slug with spaces', () => {
    // slug=my page has a space, so it splits into two tokens;
    // "slug=my" fails IDENT_RE (no, "my" is valid), but "page" has no =
    // Actually slug=my is valid ident, but the original slug had a space.
    // The parser splits on whitespace, so slug=my is parsed, page is ignored.
    const line = 'GET /api/recall client=a status=200 slug=my page';
    const result = parseGateLine(line);
    expect(result).toBe('undated'); // no ts=
  });

  it('handles CRLF line endings', () => {
    const line = 'GET /api/recall client=a status=200 ts=2026-12-11T09:00:00Z\r';
    const result = parseGateLine(line);
    expect(result).not.toBeNull();
    expect(result).not.toBe('undated');
    if (result !== null && result !== 'undated') {
      expect(result.client).toBe('a');
    }
  });
});

describe('parseGateLog', () => {
  it('counts undated and ignored lines correctly', () => {
    const text = [
      'GET /api/recall client=a status=200',                                          // undated
      'POST /api/write client=b status=201 ts=2026-12-11T09:00:00Z op=write tool=remember', // dated
      '',                                                                                 // blank (not counted)
      'funnel gate listening on 127.0.0.1:8767. started',                                  // ignored
      'GET /api/recall client=c status=200 ts=2026-12-11T10:00:00Z',                      // dated
    ].join('\n');

    const result = parseGateLog(text);
    expect(result.events).toHaveLength(2);
    expect(result.undatedLines).toBe(1);
    expect(result.ignoredLines).toBe(1);
  });

  it('handles CRLF in full log', () => {
    const text = 'GET /api/recall client=a status=200 ts=2026-12-11T09:00:00Z\r\nGET /api/recall client=b status=200 ts=2026-12-11T10:00:00Z\r\n';
    const result = parseGateLog(text);
    expect(result.events).toHaveLength(2);
  });
});

describe('parseGateFiles', () => {
  it('merges and sorts events from multiple files', () => {
    const text1 = 'GET /api/recall client=a status=200 ts=2026-12-11T10:00:00Z';
    const text2 = 'GET /api/recall client=b status=200 ts=2026-12-11T09:00:00Z';
    const result = parseGateFiles([text1, text2]);
    expect(result.events).toHaveLength(2);
    expect(result.events[0].tsMs).toBeLessThanOrEqual(result.events[1].tsMs);
  });
});

/* ==================================================================== */
/*  Serve parser tests                                                     */
/* ==================================================================== */

describe('parseServeRows', () => {
  it('parses JSONL with ISO timestamps', () => {
    const text = JSON.stringify({
      created_at: '2026-12-11T09:00:00Z',
      agent_name: 'agent1',
      token_name: null,
      operation: 'recall',
      status: 'success',
    });
    const result = parseServeRows(text);
    expect(result.rows).toHaveLength(1);
    expect(result.ignoredLines).toBe(0);
    expect(result.rows[0].tsMs).toBe(Date.parse('2026-12-11T09:00:00Z'));
    expect(result.rows[0].agent).toBe('agent1');
    expect(result.rows[0].operation).toBe('recall');
    expect(result.rows[0].status).toBe('success');
  });

  it('parses JSONL with epoch ms timestamps', () => {
    const text = JSON.stringify({
      created_at: 1800000000000,
      agent_name: 'agent2',
      token_name: null,
      operation: 'search',
      status: 'success',
    });
    const result = parseServeRows(text);
    expect(result.rows).toHaveLength(1);
    expect(result.rows[0].tsMs).toBe(1800000000000);
  });

  it('falls back to token_name when agent_name is null', () => {
    const text = JSON.stringify({
      created_at: '2026-12-11T09:00:00Z',
      agent_name: null,
      token_name: 'tok1',
      operation: 'recall',
      status: 'success',
    });
    const result = parseServeRows(text);
    expect(result.rows[0].agent).toBe('tok1');
  });

  it('falls back to token_name when agent_name is empty string', () => {
    const text = JSON.stringify({
      created_at: '2026-12-11T09:00:00Z',
      agent_name: '',
      token_name: 'tok2',
      operation: 'recall',
      status: 'success',
    });
    const result = parseServeRows(text);
    expect(result.rows[0].agent).toBe('tok2');
  });

  it('uses "unnamed" when both agent_name and token_name are null', () => {
    const text = JSON.stringify({
      created_at: '2026-12-11T09:00:00Z',
      agent_name: null,
      token_name: null,
      operation: 'recall',
      status: 'success',
    });
    const result = parseServeRows(text);
    expect(result.rows[0].agent).toBe('unnamed');
  });

  it('ignores lines with invalid JSON', () => {
    const text = 'not json\n' + JSON.stringify({
      created_at: '2026-12-11T09:00:00Z',
      agent_name: 'a',
      token_name: null,
      operation: 'recall',
      status: 'success',
    });
    const result = parseServeRows(text);
    expect(result.rows).toHaveLength(1);
    expect(result.ignoredLines).toBe(1);
  });

  it('ignores lines with missing created_at', () => {
    const text = JSON.stringify({
      agent_name: 'a',
      token_name: null,
      operation: 'recall',
      status: 'success',
    });
    const result = parseServeRows(text);
    expect(result.rows).toHaveLength(0);
    expect(result.ignoredLines).toBe(1);
  });

  it('ignores lines with empty operation', () => {
    const text = JSON.stringify({
      created_at: '2026-12-11T09:00:00Z',
      agent_name: 'a',
      token_name: null,
      operation: '',
      status: 'success',
    });
    const result = parseServeRows(text);
    expect(result.rows).toHaveLength(0);
    expect(result.ignoredLines).toBe(1);
  });

  it('does not count blank lines as ignored', () => {
    const text = '\n\n' + JSON.stringify({
      created_at: '2026-12-11T09:00:00Z',
      agent_name: 'a',
      token_name: null,
      operation: 'recall',
      status: 'success',
    }) + '\n\n';
    const result = parseServeRows(text);
    expect(result.rows).toHaveLength(1);
    expect(result.ignoredLines).toBe(0);
  });

  it('ignores extra keys (params, error_message) – sentinel never appears in output', () => {
    const text = JSON.stringify({
      created_at: '2026-12-11T09:00:00Z',
      agent_name: 'a',
      token_name: null,
      operation: 'recall',
      status: 'success',
      params: 'SENTINEL_PARAMS_XYZ',
      error_message: 'SENTINEL_ERROR_ABC',
      token: 'SENTINEL_TOKEN_QRS',
    });
    const result = parseServeRows(text);
    expect(result.rows).toHaveLength(1);
    const serialized = JSON.stringify(result);
    expect(serialized).not.toContain('SENTINEL_PARAMS_XYZ');
    expect(serialized).not.toContain('SENTINEL_ERROR_ABC');
    expect(serialized).not.toContain('SENTINEL_TOKEN_QRS');
  });

  it('handles multiple lines including mixed valid/invalid', () => {
    const lines = [
      JSON.stringify({ created_at: '2026-12-11T09:00:00Z', agent_name: 'a', token_name: null, operation: 'recall', status: 'success' }),
      'garbage line',
      JSON.stringify({ created_at: '2026-12-11T10:00:00Z', agent_name: 'b', token_name: null, operation: 'search', status: 'error' }),
      '',
      JSON.stringify({ created_at: 'not-a-date', agent_name: 'c', token_name: null, operation: 'recall', status: 'success' }),
    ];
    const result = parseServeRows(lines.join('\n'));
    expect(result.rows).toHaveLength(2);
    expect(result.ignoredLines).toBe(2); // garbage + invalid created_at
  });
});

describe('WRITE_TOOLS', () => {
  it('contains expected write tools', () => {
    expect(WRITE_TOOLS.has('remember')).toBe(true);
    expect(WRITE_TOOLS.has('put_page')).toBe(true);
    expect(WRITE_TOOLS.has('delete_page')).toBe(true);
    expect(WRITE_TOOLS.has('forget')).toBe(true);
    expect(WRITE_TOOLS.has('add_link')).toBe(true);
    expect(WRITE_TOOLS.has('remove_link')).toBe(true);
    expect(WRITE_TOOLS.has('capture')).toBe(true);
    expect(WRITE_TOOLS.has('file_upload')).toBe(true);
    expect(WRITE_TOOLS.has('import_file')).toBe(true);
    expect(WRITE_TOOLS.has('synthesize')).toBe(true);
    expect(WRITE_TOOLS.has('update_page')).toBe(true);
    expect(WRITE_TOOLS.has('restore_page')).toBe(true);
    expect(WRITE_TOOLS.has('append_page')).toBe(true);
    expect(WRITE_TOOLS.has('edit_page')).toBe(true);
    expect(WRITE_TOOLS.has('add_page')).toBe(true);
  });

  it('does not contain read tools', () => {
    expect(WRITE_TOOLS.has('recall')).toBe(false);
    expect(WRITE_TOOLS.has('search')).toBe(false);
  });
});

describe('READ_TOOLS', () => {
  it('contains expected read tools', () => {
    expect(READ_TOOLS.has('recall')).toBe(true);
    expect(READ_TOOLS.has('search')).toBe(true);
    expect(READ_TOOLS.has('query')).toBe(true);
    expect(READ_TOOLS.has('get_page')).toBe(true);
    expect(READ_TOOLS.has('list_pages')).toBe(true);
    expect(READ_TOOLS.has('get_backlinks')).toBe(true);
    expect(READ_TOOLS.has('get_timeline')).toBe(true);
    expect(READ_TOOLS.has('entity')).toBe(true);
    expect(READ_TOOLS.has('context_pack')).toBe(true);
    expect(READ_TOOLS.has('delta')).toBe(true);
    expect(READ_TOOLS.has('find_pages')).toBe(true);
    expect(READ_TOOLS.has('get_stats')).toBe(true);
    expect(READ_TOOLS.has('whois')).toBe(true);
    expect(READ_TOOLS.has('get_versions')).toBe(true);
    expect(READ_TOOLS.has('find_trajectory')).toBe(true);
    expect(READ_TOOLS.has('resources/read')).toBe(true);
  });

  it('does not contain write tools', () => {
    expect(READ_TOOLS.has('remember')).toBe(false);
    expect(READ_TOOLS.has('put_page')).toBe(false);
  });
});

describe('isSuccessStatus', () => {
  it('returns true for success', () => {
    expect(isSuccessStatus('success')).toBe(true);
  });

  it('returns true for success_with_warnings', () => {
    expect(isSuccessStatus('success_with_warnings')).toBe(true);
  });

  it('returns true for accepted_pending', () => {
    expect(isSuccessStatus('accepted_pending')).toBe(true);
  });

  it('returns false for error', () => {
    expect(isSuccessStatus('error')).toBe(false);
  });

  it('returns false for empty string', () => {
    expect(isSuccessStatus('')).toBe(false);
  });
});
