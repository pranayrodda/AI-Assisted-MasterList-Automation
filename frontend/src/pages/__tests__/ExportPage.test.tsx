import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { makeExportResult, makeProposal, makeProposalList } from '../../test/fixtures';
import { binaryResponse, jsonResponse, mockFetch, renderApp } from '../../test/utils';

function stubDownload() {
  const createObjectURL = vi.fn(() => 'blob:mock-download');
  const revokeObjectURL = vi.fn();
  Object.defineProperty(URL, 'createObjectURL', { writable: true, value: createObjectURL });
  Object.defineProperty(URL, 'revokeObjectURL', { writable: true, value: revokeObjectURL });
  const clickSpy = vi
    .spyOn(HTMLAnchorElement.prototype, 'click')
    .mockImplementation(() => undefined);
  return { createObjectURL, revokeObjectURL, clickSpy };
}

describe('ExportPage', () => {
  it('creates an XLSX export, shows the summary and approved corrections, and downloads the file', async () => {
    const user = userEvent.setup();
    const { clickSpy, createObjectURL } = stubDownload();
    const fetchMock = mockFetch((url, init) => {
      const method = init.method ?? 'GET';
      if (url.pathname === '/masterlist/batches/batch-1/export' && method === 'POST') {
        return jsonResponse(makeExportResult());
      }
      if (url.pathname === '/masterlist/batches/batch-1/proposals' && method === 'GET') {
        if (url.searchParams.get('review_status') !== 'approved') {
          throw new Error('Expected corrections to be loaded with review_status=approved');
        }
        return jsonResponse(
          makeProposalList({
            total: 1,
            limit: 100,
            review_status: 'approved',
            proposals: [makeProposal({ review_status: 'approved' })],
          }),
        );
      }
      if (url.pathname === '/masterlist/exports/export-1/download' && method === 'GET') {
        return binaryResponse(new Blob(['xlsx-bytes']), {
          headers: {
            'content-type':
              'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            'content-disposition': 'attachment; filename="masterlist_batch-1.xlsx"',
          },
        });
      }
      throw new Error(`Unexpected request ${method} ${url.pathname}`);
    });

    renderApp('/batches/batch-1/export');

    expect(
      screen.getByText(/does not modify uploaded entries, verification snapshots, review decisions, or any production MongoDB dataset/),
    ).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Export approved MasterList' }));

    expect(await screen.findByRole('heading', { name: 'Export summary' })).toBeInTheDocument();
    expect(screen.getAllByText(/export-1/).length).toBeGreaterThan(0);
    expect(screen.getByText('content-hash-abc')).toBeInTheDocument();
    expect(screen.getByText('decision-hash-xyz')).toBeInTheDocument();
    expect(screen.getByText('audit-ref-1')).toBeInTheDocument();
    expect(screen.getByText('decision-1')).toBeInTheDocument();
    expect(await screen.findByText('AMD EPYC 9654')).toBeInTheDocument();
    expect(screen.getByText('360 W')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Download XLSX' })).toBeEnabled();

    const exportCall = fetchMock.mock.calls.find(
      ([input, init]) =>
        String(input).includes('/masterlist/batches/batch-1/export') &&
        (init as RequestInit | undefined)?.method === 'POST',
    );
    expect(exportCall).toBeTruthy();
    const body = JSON.parse(String((exportCall as unknown as [RequestInfo, RequestInit])[1].body));
    expect(body.format).toBe('xlsx');
    expect(body.include_audit).toBe(true);
    expect(typeof body.request_id).toBe('string');
    expect(body.request_id.length).toBeGreaterThan(0);
    expect(
      fetchMock.mock.calls.some(([input]) =>
        String(input).includes('/masterlist/batches/batch-1/proposals?limit=100&offset=0&review_status=approved'),
      ),
    ).toBe(true);

    await user.click(screen.getByRole('button', { name: 'Download XLSX' }));

    expect(await screen.findByText('Download started: masterlist_batch-1.xlsx')).toBeInTheDocument();
    expect(createObjectURL).toHaveBeenCalled();
    expect(clickSpy).toHaveBeenCalled();
    expect(
      fetchMock.mock.calls.some(([input]) =>
        String(input).includes('/masterlist/exports/export-1/download'),
      ),
    ).toBe(true);
  });

  it('creates a JSON export without the audit report and handles zero corrections', async () => {
    const user = userEvent.setup();
    const fetchMock = mockFetch((url, init) => {
      const method = init.method ?? 'GET';
      if (url.pathname === '/masterlist/batches/batch-1/export' && method === 'POST') {
        return jsonResponse(
          makeExportResult({
            export_id: 'export-json',
            format: 'json',
            include_audit: false,
            correction_count: 0,
            approved_decision_ids: [],
            download_url: '/masterlist/exports/export-json/download',
          }),
        );
      }
      throw new Error(`Unexpected request ${method} ${url.pathname}`);
    });

    renderApp('/batches/batch-1/export');
    await user.selectOptions(screen.getByLabelText('Export format'), 'json');
    await user.click(screen.getByLabelText('Include audit report in export'));
    await user.click(screen.getByRole('button', { name: 'Export approved MasterList' }));

    expect(await screen.findByRole('heading', { name: 'Export summary' })).toBeInTheDocument();
    expect(await screen.findByText('No approved corrections applied')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Download JSON' })).toBeInTheDocument();

    const exportCall = fetchMock.mock.calls.find(
      ([input, init]) =>
        String(input).includes('/masterlist/batches/batch-1/export') &&
        (init as RequestInit | undefined)?.method === 'POST',
    );
    const body = JSON.parse(String((exportCall as unknown as [RequestInfo, RequestInit])[1].body));
    expect(body.format).toBe('json');
    expect(body.include_audit).toBe(false);
    expect(typeof body.request_id).toBe('string');
    expect(
      fetchMock.mock.calls.some(([input]) =>
        String(input).includes('/masterlist/batches/batch-1/proposals'),
      ),
    ).toBe(false);
  });

  it('renders a 409 export conflict summary with conflicting proposal details', async () => {
    const user = userEvent.setup();
    mockFetch((url, init) => {
      if (
        url.pathname === '/masterlist/batches/batch-1/export' &&
        init.method === 'POST'
      ) {
        return jsonResponse(
          {
            detail: {
              message: 'Export blocked: approved corrections have conflicts.',
              batch_id: 'batch-1',
              conflict_count: 1,
              conflicts: [
                {
                  code: 'approved_value_stale',
                  message: 'Approved value no longer matches the original field.',
                  proposal_id: 'proposal-99',
                  uploaded_entry_id: 'entry-99',
                  field_path: 'tdp',
                },
              ],
            },
          },
          { status: 409 },
        );
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/batches/batch-1/export');
    await user.click(screen.getByRole('button', { name: 'Export approved MasterList' }));

    expect(
      await screen.findByRole('heading', { name: 'Export blocked by conflicts' }),
    ).toBeInTheDocument();
    expect(screen.getByText('Export blocked: approved corrections have conflicts.')).toBeInTheDocument();
    expect(screen.getByText(/Conflicts: 1/)).toBeInTheDocument();
    expect(screen.getByText('approved_value_stale')).toBeInTheDocument();
    expect(screen.getByText('Approved value no longer matches the original field.')).toBeInTheDocument();
    expect(screen.getByText('proposal-99')).toBeInTheDocument();
    expect(screen.getByText('entry-99')).toBeInTheDocument();
    expect(screen.getByText('tdp')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Export summary' })).not.toBeInTheDocument();
  });

  it('shows a clear error for an incomplete batch returned as a 409', async () => {
    const user = userEvent.setup();
    mockFetch((url, init) => {
      if (
        url.pathname === '/masterlist/batches/batch-1/export' &&
        init.method === 'POST'
      ) {
        return jsonResponse(
          { detail: 'MasterList batch must be completed before it can be exported.' },
          { status: 409 },
        );
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/batches/batch-1/export');
    await user.click(screen.getByRole('button', { name: 'Export approved MasterList' }));

    expect(await screen.findByText('Export could not be created')).toBeInTheDocument();
    expect(
      screen.getByText('MasterList batch must be completed before it can be exported.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Export blocked by conflicts' })).not.toBeInTheDocument();
  });

  it('shows download failures without claiming success', async () => {
    const user = userEvent.setup();
    mockFetch((url, init) => {
      const method = init.method ?? 'GET';
      if (url.pathname === '/masterlist/batches/batch-1/export' && method === 'POST') {
        return jsonResponse(makeExportResult({ correction_count: 0, approved_decision_ids: [] }));
      }
      if (url.pathname === '/masterlist/exports/export-1/download' && method === 'GET') {
        return jsonResponse({ detail: 'Export download file is missing.' }, { status: 404 });
      }
      throw new Error(`Unexpected request ${method} ${url.pathname}`);
    });

    renderApp('/batches/batch-1/export');
    await user.click(screen.getByRole('button', { name: 'Export approved MasterList' }));
    const downloadButton = await screen.findByRole('button', { name: 'Download XLSX' });
    await user.click(downloadButton);

    expect(await screen.findByText('Download failed')).toBeInTheDocument();
    expect(screen.getByText('Export download file is missing.')).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.queryByText(/Download started:/)).not.toBeInTheDocument(),
    );
  });
});
