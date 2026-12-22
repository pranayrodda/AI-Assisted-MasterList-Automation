import { describe, expect, it, vi } from 'vitest';
import { binaryResponse, jsonResponse, mockFetch } from '../../test/utils';
import { safeExternalUrl } from '../../utils/format';
import { ApiError, errorMessage, getErrorStatus } from '../api';
import { masterlistApi } from '../masterlistApi';

async function captureError(action: () => Promise<unknown>): Promise<ApiError> {
  try {
    await action();
  } catch (err) {
    expect(err).toBeInstanceOf(ApiError);
    return err as ApiError;
  }
  throw new Error('Expected the API call to reject.');
}

describe('api error handling', () => {
  it('surfaces a 503 service error with the backend detail message', async () => {
    mockFetch(() =>
      jsonResponse({ detail: 'Batch history is temporarily unavailable.' }, { status: 503 }),
    );

    const error = await captureError(() => masterlistApi.listBatches());

    expect(error.status).toBe(503);
    expect(error.message).toBe('Batch history is temporarily unavailable.');
    expect(getErrorStatus(error)).toBe(503);
    expect(errorMessage(error)).toBe('Batch history is temporarily unavailable.');
  });

  it('formats FastAPI 422 validation error arrays into readable messages', async () => {
    mockFetch(() =>
      jsonResponse(
        {
          detail: [
            {
              loc: ['body', 'format'],
              msg: 'Input should be xlsx or json',
            },
          ],
        },
        { status: 422 },
      ),
    );

    const error = await captureError(() =>
      masterlistApi.createExport('batch-1', { format: 'xlsx', include_audit: true }),
    );

    expect(error.status).toBe(422);
    expect(error.message).toContain('body.format: Input should be xlsx or json');
  });

  it('maps network failures to a friendly unreachable-server ApiError', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new TypeError('Failed to fetch');
      }),
    );

    const error = await captureError(() => masterlistApi.getBatch('batch-1'));

    expect(error.status).toBe(0);
    expect(error.message).toMatch(/API server could not be reached/);
  });

  it('preserves structured 409 export conflict details on the ApiError', async () => {
    const conflict = {
      message: 'Export blocked: approved corrections have conflicts.',
      batch_id: 'batch-1',
      conflict_count: 1,
      conflicts: [
        {
          code: 'approved_value_stale',
          message: 'Approved value no longer matches.',
          proposal_id: 'proposal-1',
        },
      ],
    };
    mockFetch(() => jsonResponse({ detail: conflict }, { status: 409 }));

    const error = await captureError(() =>
      masterlistApi.createExport('batch-1', { format: 'json', include_audit: false }),
    );

    expect(error.status).toBe(409);
    expect(error.detail).toEqual(conflict);
    expect(error.message).toBe(conflict.message);
  });

  it('downloads binary exports and parses the UTF-8 Content-Disposition filename', async () => {
    mockFetch((url) => {
      if (url.pathname === '/masterlist/exports/export-1/download') {
        return binaryResponse(new Blob(['binary-data']), {
          headers: {
            'content-type': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            'content-disposition': "attachment; filename*=UTF-8''masterlist%20export.xlsx",
          },
        });
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    const result = await masterlistApi.downloadExport('export-1');

    expect(result.filename).toBe('masterlist export.xlsx');
    expect(result.blob).toBeInstanceOf(Blob);
  });

  it('surfaces download failures as ApiError with status', async () => {
    mockFetch(() =>
      jsonResponse({ detail: 'Export file was not found.' }, { status: 404 }),
    );

    const error = await captureError(() => masterlistApi.downloadExport('missing-export'));

    expect(error.status).toBe(404);
    expect(error.message).toBe('Export file was not found.');
  });
});

describe('safeExternalUrl', () => {
  it('allows only http and https URLs', () => {
    expect(safeExternalUrl('https://www.amd.com/en/products/cpu/amd-epyc-9654')).toBe(
      'https://www.amd.com/en/products/cpu/amd-epyc-9654',
    );
    expect(safeExternalUrl('http://example.com/path')).toBe('http://example.com/path');
    expect(safeExternalUrl('javascript:alert(1)')).toBeNull();
    expect(safeExternalUrl('data:text/html,<script>alert(1)</script>')).toBeNull();
    expect(safeExternalUrl('not a url')).toBeNull();
    expect(safeExternalUrl(null)).toBeNull();
  });
});
