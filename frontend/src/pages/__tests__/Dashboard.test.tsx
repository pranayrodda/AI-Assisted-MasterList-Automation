import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it } from 'vitest';
import { forgetRecentDiscovery, rememberDiscovery } from '../../services/discoverySession';
import {
  makeBatchList,
  makeBatchSummary,
  makeDashboardMetrics,
  makeDiscoveryJob,
} from '../../test/fixtures';
import { jsonResponse, mockFetch, renderApp } from '../../test/utils';

afterEach(() => {
  forgetRecentDiscovery();
});

function statCardText(label: string): string {
  const labelElement = screen.getByText(label);
  return labelElement.parentElement?.textContent ?? '';
}

function statValue(label: string): string {
  const labelElement = screen.getByText(label);
  return labelElement.parentElement?.children[1]?.textContent ?? '';
}

function requestedPaths(fetchMock: ReturnType<typeof mockFetch>): string[] {
  return fetchMock.mock.calls.map(
    ([input]) => new URL(String(input), 'http://localhost').pathname,
  );
}

function proposalResponse(total: number) {
  return jsonResponse({
    batch_id: 'batch-1',
    total,
    limit: 1,
    offset: 0,
    comparison_status: null,
    review_status: null,
    proposals: [],
  });
}

describe('Dashboard', () => {
  it('shows verification readiness and review metrics from real backend responses', async () => {
    const fetchMock = mockFetch((url) => {
      if (url.pathname === '/masterlist/batches') {
        return jsonResponse(
          makeBatchList({
            total: 2,
            limit: 500,
            offset: 0,
            batches: [
              makeBatchSummary({
                batch_id: 'batch-1',
                filename: 'completed.xlsx',
                processing_status: 'completed',
              }),
              makeBatchSummary({
                batch_id: 'batch-2',
                filename: 'rejected.xlsx',
                processing_status: 'rejected',
              }),
            ],
          }),
        );
      }
      if (url.pathname === '/masterlist/dashboard/metrics') {
        return jsonResponse(
          makeDashboardMetrics({
            total_entries: 5,
            verifiable_pending: 2,
            verified_or_processed: 1,
            not_verifiable: 2,
            not_verifiable_reasons: {
              no_source_url: 1,
              unsupported_list_type: 1,
              domain_not_allowlisted: 0,
              no_extractor_for_source: 0,
            },
            pending_verification: 5,
          }),
        );
      }
      if (url.pathname === '/masterlist/batches/batch-1/proposals') {
        return proposalResponse(
          url.searchParams.get('review_status') === 'approved' ? 2 : 4,
        );
      }
      if (url.pathname === '/masterlist/batches/batch-2/proposals') {
        return proposalResponse(
          url.searchParams.get('review_status') === 'approved' ? 1 : 0,
        );
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/');

    expect(await screen.findByText('completed.xlsx')).toBeInTheDocument();
    expect(statValue('Total upload batches')).toBe('2');
    expect(statValue('Completed uploads')).toBe('1');
    expect(statValue('Failed uploads')).toBe('1');
    expect(statCardText('Failed uploads')).toContain('Includes 1 validation-rejected upload');
    expect(statValue('Rows uploaded')).toBe('5');
    expect(statValue('Ready to verify')).toBe('2');
    expect(statCardText('Ready to verify')).toContain('1 already verified or processed');
    expect(statValue('Cannot be verified yet')).toBe('2');
    expect(statCardText('Cannot be verified yet')).toContain('No source URL');
    expect(statCardText('Cannot be verified yet')).toContain('Unsupported list type');
    expect(statValue('Pending SME reviews')).toBe('4');
    expect(statValue('Approved corrections')).toBe('3');
    expect(screen.queryByText('Pending verification')).not.toBeInTheDocument();

    expect(screen.getByRole('link', { name: 'completed.xlsx' })).toHaveAttribute(
      'href',
      '/batches/batch-1',
    );
    expect(screen.getByRole('link', { name: 'rejected.xlsx' })).toHaveAttribute(
      'href',
      '/batches/batch-2',
    );
    expect(requestedPaths(fetchMock)).not.toContain('/masterlist/batches/batch-1');
    expect(screen.getByText(/Reviewer IDs are request-supplied and unauthenticated/)).toBeInTheDocument();
  });

  it('shows Not available for metrics that cannot be derived from an incomplete batch listing', async () => {
    const fetchMock = mockFetch((url) => {
      if (url.pathname === '/masterlist/batches') {
        return jsonResponse(
          makeBatchList({
            total: 600,
            limit: 500,
            offset: 0,
            batches: [
              makeBatchSummary({
                batch_id: 'batch-1',
                filename: 'one.xlsx',
                processing_status: 'completed',
              }),
            ],
          }),
        );
      }
      if (url.pathname === '/masterlist/dashboard/metrics') {
        return jsonResponse(
          makeDashboardMetrics({
            total_entries: 5,
            verifiable_pending: 2,
            verified_or_processed: 1,
            not_verifiable: 2,
          }),
        );
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/');
    expect(await screen.findByText('one.xlsx')).toBeInTheDocument();

    expect(statValue('Total upload batches')).toBe('600');
    expect(statValue('Rows uploaded')).toBe('5');
    expect(statValue('Ready to verify')).toBe('2');
    expect(statValue('Cannot be verified yet')).toBe('2');
    // 6 discovery cards (no discovery run in this session) + 4 verification
    // metrics that cannot be derived from the incomplete batch listing.
    expect(screen.getAllByText('Not available')).toHaveLength(10);
    expect(requestedPaths(fetchMock)).not.toContain('/masterlist/batches/batch-1');
    expect(
      requestedPaths(fetchMock).some((path) => path.startsWith('/masterlist/discovery')),
    ).toBe(false);
  });

  it('fills the discovery cards from the most recent session discovery', async () => {
    rememberDiscovery({
      discovery_id: 'disc-1',
      category: 'CPUModel',
      filename: 'cpu_model_export.json',
      created_at: '2026-01-15T10:00:00.000Z',
    });
    const fetchMock = mockFetch((url) => {
      if (url.pathname === '/masterlist/batches') {
        return jsonResponse(makeBatchList({ total: 0, limit: 500, offset: 0, batches: [] }));
      }
      if (url.pathname === '/masterlist/dashboard/metrics') {
        return jsonResponse(makeDashboardMetrics());
      }
      if (url.pathname === '/masterlist/discovery/disc-1') {
        return jsonResponse(makeDiscoveryJob());
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/');

    expect(await screen.findByText('No upload batches yet')).toBeInTheDocument();
    expect(requestedPaths(fetchMock)).toContain('/masterlist/discovery/disc-1');

    expect(statValue('Discovery Jobs')).toBe('Not available');
    expect(statValue('Existing Matches')).toBe('3');
    expect(statCardText('Existing Matches')).toContain('Exact and normalized reference matches');
    expect(screen.getByText(/most recent discovery run in this session/)).toBeInTheDocument();
    expect(statValue('Possible Aliases')).toBe('1');
    expect(statValue('Possible New Entries')).toBe('0');
    expect(statValue('Unresolved Values')).toBe('1');
    expect(statValue('Missing Reference Data')).toBe('0');
    expect(screen.getByRole('link', { name: 'View latest discovery result' })).toHaveAttribute(
      'href',
      '/discover/disc-1',
    );
  });

  it('falls back to Not available when the session discovery cannot be loaded', async () => {
    rememberDiscovery({ discovery_id: 'disc-1', category: 'CPUModel' });
    mockFetch((url) => {
      if (url.pathname === '/masterlist/batches') {
        return jsonResponse(makeBatchList({ total: 0, limit: 500, offset: 0, batches: [] }));
      }
      if (url.pathname === '/masterlist/dashboard/metrics') {
        return jsonResponse(
          makeDashboardMetrics({ total_entries: 5, verifiable_pending: 2, not_verifiable: 2 }),
        );
      }
      if (url.pathname === '/masterlist/discovery/disc-1') {
        return jsonResponse({ detail: 'Discovery result is unavailable.' }, { status: 503 });
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/');

    expect(await screen.findByText('No upload batches yet')).toBeInTheDocument();
    expect(statValue('Existing Matches')).toBe('Not available');
    expect(statValue('Possible Aliases')).toBe('Not available');
    expect(screen.queryByRole('link', { name: 'View latest discovery result' })).not.toBeInTheDocument();
    expect(screen.queryByText('Discovery result is unavailable.')).not.toBeInTheDocument();

    // Verification metrics still load from their own endpoints.
    expect(statValue('Rows uploaded')).toBe('5');
    expect(statValue('Ready to verify')).toBe('2');
    expect(statValue('Cannot be verified yet')).toBe('2');
  });

  it('shows zero metrics and an empty state when no batches exist', async () => {
    mockFetch((url) => {
      if (url.pathname === '/masterlist/dashboard/metrics') {
        return jsonResponse(
          makeDashboardMetrics({
            total_entries: 0,
            verifiable_pending: 0,
            verified_or_processed: 0,
            not_verifiable: 0,
            pending_verification: 0,
          }),
        );
      }
      return jsonResponse(makeBatchList({ total: 0, limit: 500, offset: 0, batches: [] }));
    });
    renderApp('/');

    expect(await screen.findByText('No upload batches yet')).toBeInTheDocument();
    expect(statValue('Total upload batches')).toBe('0');
    expect(statValue('Completed uploads')).toBe('0');
    expect(statValue('Failed uploads')).toBe('0');
    expect(statValue('Rows uploaded')).toBe('0');
    expect(statValue('Ready to verify')).toBe('0');
    expect(statValue('Cannot be verified yet')).toBe('0');
    expect(statValue('Pending SME reviews')).toBe('0');
    expect(statValue('Approved corrections')).toBe('0');
  });

  it('shows an API error and retries the dashboard load', async () => {
    const user = userEvent.setup();
    let calls = 0;
    mockFetch((url) => {
      if (url.pathname === '/masterlist/batches') {
        calls += 1;
        if (calls === 1) {
          return jsonResponse({ detail: 'Dashboard data is unavailable.' }, { status: 503 });
        }
        return jsonResponse(
          makeBatchList({
            total: 1,
            limit: 500,
            offset: 0,
            batches: [makeBatchSummary({ batch_id: 'batch-1', filename: 'recovered.xlsx' })],
          }),
        );
      }
      if (url.pathname === '/masterlist/dashboard/metrics') {
        return jsonResponse(makeDashboardMetrics());
      }
      if (url.pathname === '/masterlist/batches/batch-1/proposals') {
        return proposalResponse(0);
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/');
    expect(await screen.findByText('Dashboard data is unavailable.')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('recovered.xlsx')).toBeInTheDocument();
  });
});
