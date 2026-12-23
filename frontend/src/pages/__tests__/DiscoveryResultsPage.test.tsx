import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { forgetRecentDiscovery } from '../../services/discoverySession';
import { makeDiscoveryJob } from '../../test/fixtures';
import { binaryResponse, jsonResponse, mockFetch, renderApp } from '../../test/utils';

function statValue(label: string): string {
  const labelElement = screen.getByText(label);
  return labelElement.parentElement?.children[1]?.textContent ?? '';
}

function classificationCount(label: string): string {
  const badge = screen.getByText(label);
  const row = badge.closest('tr');
  return row?.lastElementChild?.textContent ?? '';
}

function stubDownload() {
  const createObjectURL = vi.fn(() => 'blob:mock-discovery');
  const revokeObjectURL = vi.fn();
  Object.defineProperty(URL, 'createObjectURL', { writable: true, value: createObjectURL });
  Object.defineProperty(URL, 'revokeObjectURL', { writable: true, value: revokeObjectURL });
  const clickSpy = vi
    .spyOn(HTMLAnchorElement.prototype, 'click')
    .mockImplementation(() => undefined);
  return { createObjectURL, revokeObjectURL, clickSpy };
}

describe('DiscoveryResultsPage', () => {
  it('shows the discovery summary, classification badges, and reference approval warning', async () => {
    forgetRecentDiscovery();
    mockFetch((url) => {
      if (url.pathname === '/masterlist/discovery/disc-1') {
        return jsonResponse(makeDiscoveryJob());
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/discover/disc-1');

    expect(await screen.findByRole('heading', { name: 'Discovery results' })).toBeInTheDocument();
    expect(screen.getByText('disc-1')).toBeInTheDocument();
    expect(screen.getByText('cpu_model_export.json')).toBeInTheDocument();
    expect(screen.getAllByText('CPUModel').length).toBeGreaterThan(0);
    expect(screen.getByText('Completed')).toBeInTheDocument();
    expect(statValue('Total input rows')).toBe('6');
    expect(statValue('Distinct values')).toBe('5');
    expect(statValue('Total affected frequency')).toBe('12');
    expect(statValue('Registry version')).toBe('1');

    expect(classificationCount('Exact match')).toBe('2');
    expect(classificationCount('Normalized match')).toBe('1');
    expect(classificationCount('Possible alias')).toBe('1');
    expect(classificationCount('No reference data')).toBe('0');

    expect(screen.getByText('configured_masterlist_reference')).toBeInTheDocument();
    expect(screen.getByText('MasterList_v3_CPUModel.xlsx')).toBeInTheDocument();
    expect(screen.getByText('Approval not verified')).toBeInTheDocument();
    expect(screen.getByText(/Do not treat these values as SME-approved/)).toBeInTheDocument();
    expect(screen.getByText(/A fuzzy candidate is never a/)).toBeInTheDocument();
    expect(screen.queryByText(/Missing reference data/)).not.toBeInTheDocument();
  });

  it('reports missing reference data as a dependency, not a new product', async () => {
    mockFetch(() =>
      jsonResponse(
        makeDiscoveryJob({
          classification_counts: { NO_REFERENCE_DATA: 3 },
          reference_status: 'missing',
          reference: {
            source: 'configured_masterlist_reference',
            workbook: null,
            source_files: [],
            status: 'missing',
            approval_status: 'approval_not_verified',
            candidate_count: 0,
            alias_count: 0,
            issues: [{ code: 'reference_file_missing', detail: 'No reference workbook for OS was found.' }],
            categories: {},
            registry_version: '1',
          },
        }),
      ),
    );

    renderApp('/discover/disc-1');

    expect(await screen.findByText('Missing reference data')).toBeInTheDocument();
    expect(screen.getByText(/this is not evidence that a product is new/)).toBeInTheDocument();
    expect(classificationCount('No reference data')).toBe('3');
    expect(screen.getByText('Missing')).toBeInTheDocument();
  });

  it('downloads the generated XLSX report', async () => {
    const user = userEvent.setup();
    const { clickSpy, createObjectURL } = stubDownload();
    const fetchMock = mockFetch((url, init) => {
      const method = init.method ?? 'GET';
      if (url.pathname === '/masterlist/discovery/disc-1' && method === 'GET') {
        return jsonResponse(makeDiscoveryJob());
      }
      if (url.pathname === '/masterlist/discovery/disc-1/download' && method === 'GET') {
        return binaryResponse(new Blob(['xlsx-bytes']), {
          headers: {
            'content-type':
              'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            'content-disposition': 'attachment; filename="masterlist_discovery_disc-1.xlsx"',
          },
        });
      }
      throw new Error(`Unexpected request ${method} ${url.pathname}`);
    });

    renderApp('/discover/disc-1');
    await user.click(await screen.findByRole('button', { name: 'Download XLSX report' }));

    expect(
      await screen.findByText('Download started: masterlist_discovery_disc-1.xlsx'),
    ).toBeInTheDocument();
    expect(createObjectURL).toHaveBeenCalled();
    expect(clickSpy).toHaveBeenCalled();
    expect(
      fetchMock.mock.calls.some(([input]) =>
        String(input).includes('/masterlist/discovery/disc-1/download'),
      ),
    ).toBe(true);
  });

  it('shows download failures without claiming success', async () => {
    const user = userEvent.setup();
    stubDownload();
    mockFetch((url, init) => {
      const method = init.method ?? 'GET';
      if (url.pathname === '/masterlist/discovery/disc-1' && method === 'GET') {
        return jsonResponse(makeDiscoveryJob());
      }
      if (url.pathname === '/masterlist/discovery/disc-1/download' && method === 'GET') {
        return jsonResponse(
          { detail: 'Discovery report is available only for completed jobs.' },
          { status: 409 },
        );
      }
      throw new Error(`Unexpected request ${method} ${url.pathname}`);
    });

    renderApp('/discover/disc-1');
    await user.click(await screen.findByRole('button', { name: 'Download XLSX report' }));

    expect(await screen.findByText('Download failed')).toBeInTheDocument();
    expect(
      screen.getByText('Discovery report is available only for completed jobs.'),
    ).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.queryByText(/Download started:/)).not.toBeInTheDocument(),
    );
  });

  it('disables the report download while processing is not complete', async () => {
    mockFetch(() =>
      jsonResponse(
        makeDiscoveryJob({ status: 'processing', report_download_url: null }),
      ),
    );

    renderApp('/discover/disc-1');

    expect(await screen.findByText('Report not available')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Download XLSX report' })).toBeDisabled();
    expect(
      screen.getByText(/becomes available only when processing status is completed/),
    ).toBeInTheDocument();
  });

  it('shows a not-found state for an unknown discovery id', async () => {
    mockFetch(() =>
      jsonResponse({ detail: 'MasterList discovery job was not found.' }, { status: 404 }),
    );

    renderApp('/discover/missing');

    expect(await screen.findByText('Discovery result not found')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Discover entries' })).toHaveAttribute(
      'href',
      '/discover',
    );
  });

  it('shows an API error and retries the discovery result', async () => {
    const user = userEvent.setup();
    let calls = 0;
    mockFetch(() => {
      calls += 1;
      if (calls === 1) {
        return jsonResponse({ detail: 'MasterList discovery is unavailable.' }, { status: 503 });
      }
      return jsonResponse(makeDiscoveryJob());
    });

    renderApp('/discover/disc-1');

    expect(await screen.findByText('MasterList discovery is unavailable.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('disc-1')).toBeInTheDocument();
  });
});
