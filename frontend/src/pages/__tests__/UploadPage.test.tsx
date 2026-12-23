import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { makeBatch, makeEntryList, makeUploadResponse } from '../../test/fixtures';
import { jsonResponse, mockFetch, renderApp } from '../../test/utils';
import { validateMasterlistFile } from '../UploadPage';

describe('UploadPage', () => {
  it('validates file extension, emptiness, and the 20 MB size limit', () => {
    expect(validateMasterlistFile(new File(['{}'], 'data.json'))).toBeNull();
    expect(validateMasterlistFile(new File(['x'], 'data.xlsx'))).toBeNull();
    expect(validateMasterlistFile(new File(['x'], 'data.csv'))).toMatch(/Only \.xlsx and \.json/);
    expect(validateMasterlistFile(new File([], 'empty.json'))).toMatch(/empty/i);

    const oversized = new File(['x'], 'large.xlsx');
    Object.defineProperty(oversized, 'size', { value: 20 * 1024 * 1024 + 1 });
    expect(validateMasterlistFile(oversized)).toMatch(/20 MB/);
  });

  it('offers the OS list type', () => {
    mockFetch(() => jsonResponse({}, { status: 500 }));
    renderApp('/upload');

    expect(screen.getByRole('option', { name: 'OS' })).toBeInTheDocument();
  });

  it('shows a client-side validation error for unsupported files and does not call the API', async () => {
    const user = userEvent.setup({ applyAccept: false });
    const fetchMock = mockFetch(() => jsonResponse({}, { status: 500 }));
    renderApp('/upload');

    await user.upload(
      screen.getByLabelText('MasterList file'),
      new File(['a,b'], 'notes.csv', { type: 'text/csv' }),
    );

    expect(await screen.findByText('Only .xlsx and .json files are supported.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Upload MasterList' })).toBeDisabled();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('uploads a valid file with list type and idempotency key, then navigates to batch details', async () => {
    const user = userEvent.setup();
    const fetchMock = mockFetch((url, init) => {
      if (url.pathname === '/masterlist/upload' && init.method === 'POST') {
        return jsonResponse(
          makeUploadResponse({
            batch_id: 'batch-1',
            filename: 'masterlist.xlsx',
            list_type: 'CPU',
            row_count: 2,
            processing_status: 'completed',
          }),
          { status: 201 },
        );
      }
      if (url.pathname === '/masterlist/batches/batch-1') {
        return jsonResponse(makeBatch({ filename: 'masterlist.xlsx' }));
      }
      if (url.pathname === '/masterlist/batches/batch-1/entries') {
        return jsonResponse(makeEntryList());
      }
      throw new Error(`Unexpected request ${init.method ?? 'GET'} ${url.pathname}${url.search}`);
    });

    renderApp('/upload');
    const file = new File(['{"records": []}'], 'masterlist.xlsx', {
      type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    });
    await user.upload(screen.getByLabelText('MasterList file'), file);
    await user.selectOptions(screen.getByLabelText(/List type/i), 'CPU');

    expect(screen.getByText('masterlist.xlsx')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Upload MasterList' }));

    expect(await screen.findByText('Upload status: Completed')).toBeInTheDocument();
    expect(screen.getAllByText(/Batch ID:/).length).toBeGreaterThan(0);
    expect(screen.getByText(/List type: CPU/)).toBeInTheDocument();

    const uploadCall = fetchMock.mock.calls.find(([input]) =>
      String(input).includes('/masterlist/upload'),
    );
    expect(uploadCall).toBeTruthy();
    const [, init] = uploadCall as unknown as [RequestInfo, RequestInit];
    expect(init.method).toBe('POST');
    expect(init.body).toBeInstanceOf(FormData);
    const form = init.body as FormData;
    expect((form.get('file') as File).name).toBe('masterlist.xlsx');
    expect(form.get('list_type')).toBe('CPU');
    const headers = new Headers(init.headers);
    expect(headers.get('Idempotency-Key')).toBeTruthy();
  });

  it('shows rejected upload details returned by a 422 validation response', async () => {
    const user = userEvent.setup();
    mockFetch((url, init) => {
      if (url.pathname === '/masterlist/upload' && init.method === 'POST') {
        return jsonResponse(
          {
            batch_id: 'batch-rejected',
            filename: 'bad.xlsx',
            list_type: 'CPU',
            row_count: 1,
            processing_status: 'rejected',
            upload_timestamp: '2026-01-15T10:00:00.000Z',
            failure_reason: null,
            validation_errors: ['Missing required column: product'],
          },
          { status: 422 },
        );
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/upload');
    await user.upload(
      screen.getByLabelText('MasterList file'),
      new File(['x'], 'bad.xlsx'),
    );
    await user.click(screen.getByRole('button', { name: 'Upload MasterList' }));

    expect(await screen.findByText('Upload status: Rejected')).toBeInTheDocument();
    expect(screen.getByText('batch-rejected')).toBeInTheDocument();
    expect(screen.getByText('Missing required column: product')).toBeInTheDocument();
    expect(screen.getByText(/rejected during validation/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Upload MasterList' })).toBeInTheDocument();
  });

  it('renders API upload failures without navigating', async () => {
    const user = userEvent.setup();
    mockFetch((url, init) => {
      if (url.pathname === '/masterlist/upload' && init.method === 'POST') {
        return jsonResponse({ detail: 'Upload storage is unavailable.' }, { status: 503 });
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/upload');
    await user.upload(
      screen.getByLabelText('MasterList file'),
      new File(['x'], 'masterlist.xlsx'),
    );
    await user.click(screen.getByRole('button', { name: 'Upload MasterList' }));

    expect(await screen.findByText('Upload failed')).toBeInTheDocument();
    expect(screen.getByText('Upload storage is unavailable.')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText('Upload status: Completed')).not.toBeInTheDocument());
  });
});
