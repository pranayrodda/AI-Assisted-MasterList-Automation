import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import {
  makeBatch,
  makeEntry,
  makeEntryList,
  makeUploadResponse,
  makeVerificationBreakdown,
} from '../../test/fixtures';
import { jsonResponse, mockFetch, renderApp } from '../../test/utils';

describe('BatchDetailsPage', () => {
  it('renders batch metadata, verification breakdown, entries, and workflow actions', async () => {
    const user = userEvent.setup();
    mockFetch((url) => {
      if (url.pathname === '/masterlist/batches/batch-1') {
        return jsonResponse(
          makeBatch({
            filename: 'cpu-list.xlsx',
            list_type: 'CPU',
            processing_status: 'completed',
            total_entries: 3,
            verification_status_summary: { pending: 3 },
            verification_breakdown: makeVerificationBreakdown({
              total_entries: 3,
              verifiable_pending: 1,
              verified_or_processed: 1,
              not_verifiable: 1,
              not_verifiable_reasons: {
                no_source_url: 1,
                unsupported_list_type: 0,
                domain_not_allowlisted: 0,
                no_extractor_for_source: 0,
              },
            }),
          }),
        );
      }
      if (url.pathname === '/masterlist/batches/batch-1/entries') {
        return jsonResponse(makeEntryList({ total: 1, entries: [makeEntry()] }));
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/batches/batch-1');

    expect(await screen.findByRole('heading', { name: 'cpu-list.xlsx' })).toBeInTheDocument();
    expect(screen.getByText('Batch ID: batch-1')).toBeInTheDocument();
    expect(screen.getByText('Total entries')).toBeInTheDocument();
    expect(screen.queryByText('Verification status summary')).not.toBeInTheDocument();
    expect(screen.getByText('Verification breakdown')).toBeInTheDocument();
    expect(screen.getByText('Rows uploaded')).toBeInTheDocument();
    expect(screen.getByText('Ready to verify')).toBeInTheDocument();
    expect(screen.getByText('Verified or processed')).toBeInTheDocument();
    expect(screen.getByText('Cannot be verified yet')).toBeInTheDocument();
    expect(screen.getByText('No source URL')).toBeInTheDocument();
    expect(screen.getAllByText('Pending').length).toBeGreaterThan(0);

    expect(screen.getAllByText('AMD EPYC 9654').length).toBeGreaterThan(0);
    expect(screen.getByText('product:')).toBeInTheDocument();
    expect(screen.getByText('360W')).toBeInTheDocument();
    expect(screen.getByText('View all 5 original fields')).toBeInTheDocument();
    await user.click(screen.getByText('View all 5 original fields'));

    const sourceLink = screen.getByRole('link', {
      name: 'https://www.amd.com/en/products/cpu/amd-epyc-9654',
    });
    expect(sourceLink).toHaveAttribute(
      'href',
      'https://www.amd.com/en/products/cpu/amd-epyc-9654',
    );

    expect(screen.getByRole('link', { name: 'Start source verification' })).toHaveAttribute(
      'href',
      '/batches/batch-1/verify',
    );
    expect(screen.getByRole('link', { name: 'View correction proposals' })).toHaveAttribute(
      'href',
      '/batches/batch-1/proposals',
    );
    expect(screen.getByRole('link', { name: 'View review history' })).toHaveAttribute(
      'href',
      '/batches/batch-1/audit',
    );
    expect(screen.getByRole('link', { name: 'Export approved MasterList' })).toHaveAttribute(
      'href',
      '/batches/batch-1/export',
    );
  });

  it('shows the upload confirmation flash from navigation state', async () => {
    mockFetch((url) => {
      if (url.pathname === '/masterlist/batches/batch-1') {
        return jsonResponse(makeBatch({ filename: 'uploaded.xlsx' }));
      }
      if (url.pathname === '/masterlist/batches/batch-1/entries') {
        return jsonResponse(makeEntryList());
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp({
      pathname: '/batches/batch-1',
      state: {
        uploadResult: makeUploadResponse({
          batch_id: 'batch-1',
          filename: 'uploaded.xlsx',
          processing_status: 'completed',
          list_type: 'CPU',
          row_count: 2,
        }),
      },
    });

    expect(await screen.findByText('Upload status: Completed')).toBeInTheDocument();
    expect(screen.getByText(/List type:/)).toBeInTheDocument();
    expect(screen.getByText(/Records: 2/)).toBeInTheDocument();
  });

  it('paginates uploaded entries', async () => {
    const user = userEvent.setup();
    const fetchMock = mockFetch((url) => {
      if (url.pathname === '/masterlist/batches/batch-1') {
        return jsonResponse(makeBatch());
      }
      if (url.pathname === '/masterlist/batches/batch-1/entries') {
        const offset = Number(url.searchParams.get('offset') ?? '0');
        if (offset === 0) {
          return jsonResponse(
            makeEntryList({
              total: 45,
              limit: 20,
              offset: 0,
              entries: [makeEntry({ row_number: 1, product_key: 'Row One' })],
            }),
          );
        }
        return jsonResponse(
          makeEntryList({
            total: 45,
            limit: 20,
            offset: 20,
            entries: [makeEntry({ row_number: 21, product_key: 'Row Twenty One' })],
          }),
        );
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/batches/batch-1');
    expect(await screen.findByText('Row One')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Next page' }));
    expect(await screen.findByText('Row Twenty One')).toBeInTheDocument();
    expect(
      fetchMock.mock.calls.some(([input]) => String(input).includes('/entries?limit=20&offset=20')),
    ).toBe(true);
  });

  it('disables start verification and explains why when a batch has no verifiable rows', async () => {
    mockFetch((url) => {
      if (url.pathname === '/masterlist/batches/batch-os') {
        return jsonResponse(
          makeBatch({
            batch_id: 'batch-os',
            filename: 'OS_data.xlsx',
            list_type: 'OS',
            total_entries: 3,
            verification_status_summary: { pending: 3 },
            verification_breakdown: makeVerificationBreakdown({
              total_entries: 3,
              verifiable_pending: 0,
              verified_or_processed: 0,
              not_verifiable: 3,
              not_verifiable_reasons: {
                no_source_url: 0,
                unsupported_list_type: 3,
                domain_not_allowlisted: 0,
                no_extractor_for_source: 0,
              },
            }),
          }),
        );
      }
      if (url.pathname === '/masterlist/batches/batch-os/entries') {
        return jsonResponse(makeEntryList({ batch_id: 'batch-os', total: 0, entries: [] }));
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/batches/batch-os');

    expect(await screen.findByRole('heading', { name: 'OS_data.xlsx' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Start source verification' })).toBeDisabled();
    expect(
      screen.queryByRole('link', { name: 'Start source verification' }),
    ).not.toBeInTheDocument();
    expect(
      screen.getByText(/No verifiable rows: this list type is stored only\./),
    ).toBeInTheDocument();
    expect(screen.getByText('Unsupported list type')).toBeInTheDocument();
    expect(screen.getByText('Verification breakdown')).toBeInTheDocument();
  });

  it('shows batch details API errors with retry', async () => {
    const user = userEvent.setup();
    let attempts = 0;
    mockFetch((url) => {
      if (url.pathname === '/masterlist/batches/batch-1') {
        attempts += 1;
        if (attempts === 1) {
          return jsonResponse({ detail: 'Batch details are unavailable.' }, { status: 503 });
        }
        return jsonResponse(makeBatch({ filename: 'recovered-batch.xlsx' }));
      }
      if (url.pathname === '/masterlist/batches/batch-1/entries') {
        return jsonResponse(makeEntryList());
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/batches/batch-1');
    expect(await screen.findByText('Batch details are unavailable.')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('heading', { name: 'recovered-batch.xlsx' })).toBeInTheDocument();
  });
});
