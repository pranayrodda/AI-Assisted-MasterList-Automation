import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { makeBatch, makeBatchList, makeBatchSummary } from '../../test/fixtures';
import { jsonResponse, mockFetch, renderApp } from '../../test/utils';

function statCardText(label: string): string {
  const labelElement = screen.getByText(label);
  return labelElement.parentElement?.textContent ?? '';
}

function statValue(label: string): string {
  const labelElement = screen.getByText(label);
  return labelElement.parentElement?.children[1]?.textContent ?? '';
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
  it('derives dashboard metrics and recent activity from real backend responses', async () => {
    mockFetch((url) => {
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
      if (url.pathname === '/masterlist/batches/batch-1') {
        return jsonResponse(
          makeBatch({
            batch_id: 'batch-1',
            verification_status_summary: { pending: 5, verified: 2 },
          }),
        );
      }
      if (url.pathname === '/masterlist/batches/batch-2') {
        return jsonResponse(
          makeBatch({
            batch_id: 'batch-2',
            filename: 'rejected.xlsx',
            processing_status: 'rejected',
            verification_status_summary: { pending: 0 },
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
    expect(statValue('Pending verification')).toBe('5');
    expect(statValue('Pending SME reviews')).toBe('4');
    expect(statValue('Approved corrections')).toBe('3');

    expect(screen.getByRole('link', { name: 'completed.xlsx' })).toHaveAttribute(
      'href',
      '/batches/batch-1',
    );
    expect(screen.getByRole('link', { name: 'rejected.xlsx' })).toHaveAttribute(
      'href',
      '/batches/batch-2',
    );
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
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/');
    expect(await screen.findByText('one.xlsx')).toBeInTheDocument();

    expect(statValue('Total upload batches')).toBe('600');
    expect(screen.getAllByText('Not available')).toHaveLength(5);
    expect(
      fetchMock.mock.calls.some(([input]) => String(input).includes('/masterlist/batches/batch-1')),
    ).toBe(false);
  });

  it('shows zero metrics and an empty state when no batches exist', async () => {
    mockFetch(() =>
      jsonResponse(makeBatchList({ total: 0, limit: 500, offset: 0, batches: [] })),
    );
    renderApp('/');

    expect(await screen.findByText('No upload batches yet')).toBeInTheDocument();
    expect(statValue('Total upload batches')).toBe('0');
    expect(statValue('Completed uploads')).toBe('0');
    expect(statValue('Failed uploads')).toBe('0');
    expect(statValue('Pending verification')).toBe('0');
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
      if (url.pathname === '/masterlist/batches/batch-1') {
        return jsonResponse(makeBatch());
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
