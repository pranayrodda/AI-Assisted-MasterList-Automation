import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { jsonResponse, mockFetch, renderApp } from '../../test/utils';

function statValue(label: string): string {
  const labelElement = screen.getByText(label);
  return labelElement.parentElement?.children[1]?.textContent ?? '';
}

function mockOverview(overrides: { published?: boolean; version?: number | null; jobs?: unknown[] } = {}) {
  return mockFetch((url) => {
    if (url.pathname === '/masterlist/published/current') {
      return jsonResponse({
        published: overrides.published ?? true,
        version: overrides.version ?? 2,
        category: 'CPU',
        last_updated: '2026-12-28T02:05:00Z',
        published_by: 'sme-alice',
        sha256: 'abc',
        content_hash: 'def',
        filename: 'masterlist_v2.xlsx',
        download_url: '/masterlist/published/versions/2/download',
        columns: ['CPUModel', 'Model'],
        total_rows: 164,
        rows: [],
        changelog: [],
        previous_versions: [],
      });
    }
    if (url.pathname === '/masterlist/registry/summary') {
      return jsonResponse({
        total: 100,
        allowlisted: 80,
        blocked: 20,
        by_kind: {},
        by_status: {},
        by_list_type: {},
        by_domain: {},
        by_extractor: {},
        by_block_reason: {},
        sources: [],
        sources_limit: 1,
        sources_offset: 0,
      });
    }
    if (url.pathname === '/masterlist/catalog/proposals') {
      const st = url.searchParams.get('review_status');
      return jsonResponse({
        total: st === 'pending' ? 7 : 1,
        limit: 1,
        offset: 0,
        proposals: [],
      });
    }
    if (url.pathname === '/masterlist/jobs') {
      return jsonResponse({
        scheduler: {
          enabled: false,
          hour: 2,
          minute: 0,
          schedule: '02:00',
          timezone: 'UTC',
          next_run_at: '2026-12-29T02:00:00+00:00',
          running: false,
        },
        total: (overrides.jobs ?? []).length,
        limit: 5,
        offset: 0,
        jobs: overrides.jobs ?? [
          {
            job_id: 'job-123',
            trigger: 'manual',
            status: 'completed',
            started_at: '2026-12-28T02:00:00Z',
            finished_at: '2026-12-28T02:01:00Z',
            refresh: false,
            user_agent: 'MasterList-Catalog-Discovery/1.0',
            urls_total: 8,
            urls_deduplicated: 8,
            urls_skipped_duplicate: 0,
            sources_successful: 142,
            sources_failed: 0,
            sources_skipped: 0,
            products_discovered: 134,
            new_proposals: 6,
            changed_proposals: 1,
            unchanged_count: 511,
            run_id: 'run-1',
            draft_filename: 'masterlist_draft_job-123.xlsx',
            draft_sha256: 'sha',
            errors: [],
          },
        ],
      });
    }
    throw new Error(`Unexpected request ${url.pathname}`);
  });
}

describe('Dashboard', () => {
  it('displays published version, pending updates, sources, schedule, and latest job', async () => {
    mockOverview();
    renderApp('/');

    expect(await screen.findByText('job-123')).toBeInTheDocument();
    expect(statValue('Published version')).toBe('v2');
    expect(statValue('Pending SME updates')).toBe('7');
    expect(statValue('Official sources')).toBe('80');
    expect(statValue('Daily schedule')).toBe('02:00');
    expect(screen.getByText('134')).toBeInTheDocument();
  });

  it('shows Not available and error alert with retry when backend is down', async () => {
    const user = userEvent.setup();
    let failed = true;
    mockFetch((url) => {
      if (failed) {
        return jsonResponse({ detail: 'Backend unavailable.' }, { status: 503 });
      }
      if (url.pathname === '/masterlist/published/current') {
        return jsonResponse({
          published: false,
          version: null,
          category: 'CPU',
          last_updated: null,
          published_by: null,
          sha256: null,
          content_hash: null,
          filename: null,
          download_url: null,
          columns: [],
          total_rows: 0,
          rows: [],
          changelog: [],
          previous_versions: [],
        });
      }
      if (url.pathname === '/masterlist/registry/summary') {
        return jsonResponse({
          total: 0,
          allowlisted: 0,
          blocked: 0,
          by_kind: {},
          by_status: {},
          by_list_type: {},
          by_domain: {},
          by_extractor: {},
          by_block_reason: {},
          sources: [],
          sources_limit: 1,
          sources_offset: 0,
        });
      }
      if (url.pathname === '/masterlist/catalog/proposals') {
        return jsonResponse({ total: 0, limit: 1, offset: 0, proposals: [] });
      }
      return jsonResponse({
        scheduler: {
          enabled: false,
          hour: 2,
          minute: 0,
          schedule: '02:00',
          timezone: 'UTC',
          next_run_at: '2026-12-29T02:00:00+00:00',
          running: false,
        },
        total: 0,
        limit: 5,
        offset: 0,
        jobs: [],
      });
    });

    renderApp('/');
    expect(await screen.findByText('Backend unavailable.')).toBeInTheDocument();
    expect(statValue('Pending SME updates')).toBe('Not available');

    failed = false;
    await user.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText(/No discovery jobs have run yet/)).toBeInTheDocument();
  });
});
