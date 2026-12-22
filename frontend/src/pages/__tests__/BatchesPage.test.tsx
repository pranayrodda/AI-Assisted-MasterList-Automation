import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { makeBatchList, makeBatchSummary } from '../../test/fixtures';
import { jsonResponse, mockFetch, renderApp } from '../../test/utils';

describe('BatchesPage', () => {
  it('renders batch history rows from the real batches endpoint', async () => {
    const fetchMock = mockFetch((url) => {
      if (url.pathname === '/masterlist/batches') {
        return jsonResponse(
          makeBatchList({
            total: 1,
            limit: 10,
            offset: 0,
            batches: [
              makeBatchSummary({
                batch_id: 'batch-abc12345',
                filename: 'cpu-list.xlsx',
                list_type: 'CPU',
                row_count: 3,
                processing_status: 'completed',
              }),
            ],
          }),
        );
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/batches');

    expect(await screen.findByText('cpu-list.xlsx')).toBeInTheDocument();
    expect(screen.getByText('CPU')).toBeInTheDocument();
    expect(screen.getByText('3')).toBeInTheDocument();
    expect(screen.getByText('Completed')).toBeInTheDocument();
    const detailsLink = screen.getByRole('link', { name: 'View details for batch cpu-list.xlsx' });
    expect(detailsLink).toHaveAttribute('href', '/batches/batch-abc12345');
    expect(fetchMock).toHaveBeenCalled();
    const [input] = fetchMock.mock.calls[0] as unknown as [RequestInfo];
    expect(String(input)).toContain('/masterlist/batches?limit=10&offset=0');
  });

  it('paginates by requesting the next offset', async () => {
    const user = userEvent.setup();
    const fetchMock = mockFetch((url) => {
      if (url.pathname === '/masterlist/batches') {
        const offset = Number(url.searchParams.get('offset') ?? '0');
        if (offset === 0) {
          return jsonResponse(
            makeBatchList({
              total: 12,
              limit: 10,
              offset: 0,
              batches: [makeBatchSummary({ batch_id: 'b1', filename: 'first-page.xlsx' })],
            }),
          );
        }
        return jsonResponse(
          makeBatchList({
            total: 12,
            limit: 10,
            offset: 10,
            batches: [makeBatchSummary({ batch_id: 'b2', filename: 'second-page.xlsx' })],
          }),
        );
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/batches');
    expect(await screen.findByText('first-page.xlsx')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Next page' }));

    expect(await screen.findByText('second-page.xlsx')).toBeInTheDocument();
    expect(screen.getByText('11–12')).toBeInTheDocument();
    expect(
      fetchMock.mock.calls.some(([input]) => String(input).includes('offset=10')),
    ).toBe(true);
  });

  it('shows an empty state when no batches exist', async () => {
    mockFetch(() => jsonResponse(makeBatchList({ total: 0, batches: [] })));
    renderApp('/batches');

    expect(await screen.findByText('No upload batches')).toBeInTheDocument();
    expect(screen.getByText(/Upload an XLSX or JSON MasterList/)).toBeInTheDocument();
  });

  it('shows an API error and retries successfully', async () => {
    const user = userEvent.setup();
    let calls = 0;
    mockFetch((url) => {
      if (url.pathname === '/masterlist/batches') {
        calls += 1;
        if (calls === 1) {
          return jsonResponse({ detail: 'Batch history is unavailable.' }, { status: 503 });
        }
        return jsonResponse(makeBatchList({ batches: [makeBatchSummary({ filename: 'recovered.xlsx' })] }));
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/batches');
    expect(await screen.findByText('Batch history is unavailable.')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('recovered.xlsx')).toBeInTheDocument();
  });
});
