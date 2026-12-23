import { act, fireEvent, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { AnalysisResponse, FetchJob } from '../../types/masterlist';
import { makeBatch, makeVerificationBreakdown } from '../../test/fixtures';
import { jsonResponse, mockFetch, renderApp } from '../../test/utils';

const TS = '2026-01-15T10:00:00.000Z';

function makeJob(overrides: Partial<FetchJob> = {}): FetchJob {
  return {
    job_id: 'job-1',
    batch_id: 'batch-1',
    status: 'processing',
    total_sources: 2,
    completed: 1,
    failed: 0,
    cached: 0,
    error_summary: {},
    created_at: TS,
    ...overrides,
  };
}

const analysisResponse: AnalysisResponse = {
  batch_id: 'batch-1',
  status: 'completed',
  entries_total: 5,
  entries_analyzed: 4,
  entries_skipped: 1,
  skip_reasons: { missing_source_url: 1 },
  snapshots_used: 2,
  extractions_created: 2,
  extractions_reused: 0,
  proposals_created: 3,
  proposals_existing: 1,
  proposal_status_summary: { proposed_change: 3 },
  review_groups_total: 1,
  review_groups_created: 1,
  review_groups_updated: 0,
};

describe('VerificationPage', () => {
  it('starts a fetch job, displays progress, polls until completed, then stops polling', async () => {
    vi.useFakeTimers();
    try {
      let jobFetches = 0;
      const fetchMock = mockFetch((url, init) => {
        if (url.pathname === '/masterlist/batches/batch-1') {
          return jsonResponse(makeBatch());
        }
        if (
          url.pathname === '/masterlist/batches/batch-1/fetch-sources' &&
          init.method === 'POST'
        ) {
          return jsonResponse(
            { job_id: 'job-1', status: 'queued', total_sources: 2 },
            { status: 202 },
          );
        }
        if (url.pathname === '/masterlist/fetch-jobs/job-1') {
          jobFetches += 1;
          if (jobFetches === 1) {
            return jsonResponse(makeJob({ status: 'processing', completed: 1 }));
          }
          return jsonResponse(
            makeJob({
              status: 'completed',
              completed: 1,
              failed: 1,
              cached: 0,
              error_summary: { http_403: 1 },
              completed_at: TS,
            }),
          );
        }
        throw new Error(`Unexpected request ${init.method ?? 'GET'} ${url.pathname}`);
      });

      renderApp('/batches/batch-1/verify');
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0);
      });

      expect(screen.getByText('Verification breakdown')).toBeInTheDocument();
      expect(screen.getByText('Rows uploaded')).toBeInTheDocument();
      fireEvent.click(screen.getByRole('button', { name: 'Start source verification' }));
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0);
      });

      const jobLine = screen.getByText(/Job ID:/);
      expect(jobLine.textContent).toContain('job-1');
      expect(screen.getByText('Total sources')).toBeInTheDocument();

      await act(async () => {
        await vi.advanceTimersByTimeAsync(1600);
      });

      expect(screen.getByRole('heading', { name: 'Specification analysis' })).toBeInTheDocument();
      expect(screen.getByText('Safe error summary')).toBeInTheDocument();
      expect(screen.getByText(/Completed at/)).toBeInTheDocument();
      expect(jobFetches).toBe(2);

      const callsAfterCompletion = fetchMock.mock.calls.length;
      await act(async () => {
        await vi.advanceTimersByTimeAsync(5000);
      });
      expect(fetchMock.mock.calls.length).toBe(callsAfterCompletion);
      expect(jobFetches).toBe(2);
    } finally {
      vi.useRealTimers();
    }
  });

  it('cleans up polling on unmount', async () => {
    vi.useFakeTimers();
    try {
      let jobFetches = 0;
      mockFetch((url) => {
        if (url.pathname === '/masterlist/batches/batch-1') {
          return jsonResponse(makeBatch());
        }
        if (url.pathname === '/masterlist/fetch-jobs/job-1') {
          jobFetches += 1;
          return jsonResponse(makeJob({ status: 'queued', completed: 0 }));
        }
        throw new Error(`Unexpected request ${url.pathname}`);
      });

      const { unmount } = renderApp('/batches/batch-1/verify?job_id=job-1');
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(jobFetches).toBe(1);

      unmount();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(6000);
      });
      expect(jobFetches).toBe(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it('displays safe failure details and does not enable analysis for a failed job', async () => {
    mockFetch((url) => {
      if (url.pathname === '/masterlist/batches/batch-1') {
        return jsonResponse(makeBatch());
      }
      if (url.pathname === '/masterlist/fetch-jobs/job-failed') {
        return jsonResponse(
          makeJob({
            job_id: 'job-failed',
            status: 'failed',
            total_sources: 2,
            completed: 0,
            failed: 2,
            error_summary: { timeout: 2 },
            failure_reason: 'source_fetch_failed',
            completed_at: TS,
          }),
        );
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/batches/batch-1/verify?job_id=job-failed');

    expect(await screen.findByText(/Job ID:/)).toBeInTheDocument();
    expect(screen.getByText(/Job failure reason: Source Fetch Failed/)).toBeInTheDocument();
    expect(screen.getByText('Timeout: 2')).toBeInTheDocument();
    expect(screen.getByText(/Source fetching failed\./)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Trigger analysis' })).not.toBeInTheDocument();
  });

  it('shows an error when the fetch job cannot be started', async () => {
    mockFetch((url, init) => {
      if (url.pathname === '/masterlist/batches/batch-1') {
        return jsonResponse(makeBatch());
      }
      if (
        url.pathname === '/masterlist/batches/batch-1/fetch-sources' &&
        init.method === 'POST'
      ) {
        return jsonResponse({ detail: 'Source verification is unavailable.' }, { status: 503 });
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/batches/batch-1/verify');
    fireEvent.click(await screen.findByRole('button', { name: 'Start source verification' }));

    expect(await screen.findByText('Source verification is unavailable.')).toBeInTheDocument();
  });

  it('triggers analysis only after a completed fetch job and shows the result', async () => {
    const fetchMock = mockFetch((url, init) => {
      if (url.pathname === '/masterlist/batches/batch-1') {
        return jsonResponse(makeBatch());
      }
      if (url.pathname === '/masterlist/fetch-jobs/job-done') {
        return jsonResponse(
          makeJob({
            job_id: 'job-done',
            status: 'completed',
            total_sources: 1,
            completed: 1,
            completed_at: TS,
          }),
        );
      }
      if (
        url.pathname === '/masterlist/batches/batch-1/analyze' &&
        init.method === 'POST'
      ) {
        return jsonResponse(analysisResponse);
      }
      throw new Error(`Unexpected request ${init.method ?? 'GET'} ${url.pathname}`);
    });

    renderApp('/batches/batch-1/verify?job_id=job-done');

    const analyzeButton = await screen.findByRole('button', { name: 'Trigger analysis' });
    const requestBefore = fetchMock.mock.calls.length;
    fireEvent.click(analyzeButton);

    expect(await screen.findByText('Analysis status: Completed')).toBeInTheDocument();
    expect(screen.getByText('Entries analyzed')).toBeInTheDocument();
    expect(screen.getByText('Proposals created')).toBeInTheDocument();
    expect(screen.getByText(/Skip reasons:/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'View correction proposals' })).toHaveAttribute(
      'href',
      '/batches/batch-1/proposals',
    );
    expect(fetchMock.mock.calls.length).toBeGreaterThan(requestBefore);
  });

  it('disables source verification and explains why when a batch has no verifiable rows', async () => {
    const fetchMock = mockFetch((url) => {
      if (url.pathname === '/masterlist/batches/batch-os') {
        return jsonResponse(
          makeBatch({
            batch_id: 'batch-os',
            filename: 'OS_data.xlsx',
            list_type: 'OS',
            total_entries: 4,
            verification_status_summary: { pending: 4 },
            verification_breakdown: makeVerificationBreakdown({
              total_entries: 4,
              verifiable_pending: 0,
              verified_or_processed: 0,
              not_verifiable: 4,
              not_verifiable_reasons: {
                no_source_url: 0,
                unsupported_list_type: 4,
                domain_not_allowlisted: 0,
                no_extractor_for_source: 0,
              },
            }),
          }),
        );
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/batches/batch-os/verify');

    expect(
      await screen.findByText('No verifiable rows: this list type is stored only.'),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Start source verification' })).toBeDisabled();
    expect(screen.getByText('Verification breakdown')).toBeInTheDocument();
    expect(screen.getByText('Rows uploaded')).toBeInTheDocument();
    expect(screen.getByText('Cannot be verified yet')).toBeInTheDocument();
    expect(screen.getByText('Unsupported list type')).toBeInTheDocument();
    expect(
      fetchMock.mock.calls.some(([input]) => String(input).includes('/fetch-sources')),
    ).toBe(false);
  });
});
