import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import {
  makeCatalogFinding,
  makeCatalogRecallGap,
  makeCatalogRun,
} from '../../test/fixtures';
import type {
  CatalogFindingListResponse,
  CatalogRecallGapListResponse,
} from '../../types/catalog';
import { binaryResponse, jsonResponse, mockFetch, renderApp } from '../../test/utils';

function summarySection(): HTMLElement {
  const section = screen.getByText('Run summary').closest('section');
  if (!section) throw new Error('Run summary section was not rendered');
  return section;
}

function metricValue(label: string): string {
  const labelElement = within(summarySection()).getByText(label);
  return labelElement.parentElement?.children[1]?.textContent ?? '';
}

function stubDownload() {
  const createObjectURL = vi.fn(() => 'blob:mock-catalog-report');
  const revokeObjectURL = vi.fn();
  Object.defineProperty(URL, 'createObjectURL', { writable: true, value: createObjectURL });
  Object.defineProperty(URL, 'revokeObjectURL', { writable: true, value: revokeObjectURL });
  const clickSpy = vi
    .spyOn(HTMLAnchorElement.prototype, 'click')
    .mockImplementation(() => undefined);
  return { createObjectURL, revokeObjectURL, clickSpy };
}

function proposalFinding() {
  return makeCatalogFinding({
    category: 'new_product',
    model: 'AMD EPYC 9754',
    field: 'model',
    old_value: '',
    new_value: 'AMD EPYC 9754',
    evidence_snippet: 'AMD EPYC 9754\n128',
  });
}

function findingsResponse(
  overrides: Partial<CatalogFindingListResponse> = {},
): CatalogFindingListResponse {
  return {
    run_id: 'run-abc123',
    category: null,
    page: 1,
    page_size: 25,
    total: 2,
    findings: [makeCatalogFinding(), proposalFinding()],
    ...overrides,
  };
}

function gapsResponse(
  overrides: Partial<CatalogRecallGapListResponse> = {},
): CatalogRecallGapListResponse {
  return {
    run_id: 'run-abc123',
    total: 2,
    recall_gaps: [
      makeCatalogRecallGap(),
      makeCatalogRecallGap({
        model: 'AMD EPYC 8124',
        source_url: 'https://www.amd.com/en/products/processors/server/epyc/7002/amd-epyc-8124',
        reason: 'possible_naming_mismatch',
        candidate_suggestion: 'AMD EPYC 8124P (0.89)',
      }),
    ],
    ...overrides,
  };
}

describe('CatalogReportPage', () => {
  it('shows a loading state while catalog runs load', async () => {
    mockFetch(() => new Promise<Response>(() => {}));

    renderApp('/catalog-report');

    expect(await screen.findByRole('status', { name: 'Loading catalog runs' })).toBeInTheDocument();
  });

  it('shows the No run yet empty state with the CLI command when no runs exist', async () => {
    mockFetch((url) => {
      if (url.pathname === '/masterlist/catalog/runs') {
        return jsonResponse({ total: 0, limit: 50, offset: 0, runs: [] });
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/catalog-report');

    expect(await screen.findByText('No run yet')).toBeInTheDocument();
    expect(screen.getByText('python backend/run_catalog_report.py')).toBeInTheDocument();
  });

  it('shows a clear error state when the catalog API is unavailable and recovers on retry', async () => {
    const user = userEvent.setup();
    let calls = 0;
    mockFetch((url) => {
      if (url.pathname === '/masterlist/catalog/runs') {
        calls += 1;
        if (calls === 1) {
          return jsonResponse({ detail: 'Catalog API is unavailable.' }, { status: 503 });
        }
        return jsonResponse({ total: 0, limit: 50, offset: 0, runs: [] });
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/catalog-report');

    expect(await screen.findByText('Catalog API is unavailable.')).toBeInTheDocument();
    // The error state replaces the empty state instead of showing zeros.
    expect(screen.queryByText('No run yet')).not.toBeInTheDocument();
    expect(screen.queryByText('Run summary')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('No run yet')).toBeInTheDocument();
  });

  it('shows run metrics, findings, recall gaps, and downloads the stored report', async () => {
    const user = userEvent.setup();
    const { clickSpy, createObjectURL } = stubDownload();
    const fetchMock = mockFetch((url) => {
      const path = url.pathname;
      if (path === '/masterlist/catalog/runs') {
        return jsonResponse({ total: 1, limit: 50, offset: 0, runs: [makeCatalogRun()] });
      }
      if (path === '/masterlist/catalog/runs/run-abc123/findings') {
        return jsonResponse(findingsResponse({ category: url.searchParams.get('category') }));
      }
      if (path === '/masterlist/catalog/runs/run-abc123/recall-gaps') {
        return jsonResponse(gapsResponse());
      }
      if (path === '/masterlist/catalog/runs/run-abc123/download') {
        return binaryResponse(new Blob(['xlsx-bytes']), {
          headers: {
            'content-type':
              'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            'content-disposition': 'attachment; filename="catalog_change_report_run-abc123.xlsx"',
            'x-report-sha256': 'a2ae504e',
          },
        });
      }
      throw new Error(`Unexpected request ${path}`);
    });

    renderApp('/catalog-report');

    expect(await screen.findByText('AMD EPYC 9654')).toBeInTheDocument();

    expect(metricValue('Products discovered')).toBe('134');
    expect(metricValue('Matched to existing')).toBe('128');
    expect(metricValue('New product proposals')).toBe('6');
    expect(metricValue('Existing changed')).toBe('1');
    expect(metricValue('Unverifiable')).toBe('0');
    expect(metricValue('Recall')).toBe('128/163 (78.53%)');
    expect(screen.getByText(/Report SHA-256: /)).toBeInTheDocument();
    expect(
      screen.getByText(/Monitoring only: this page never triggers fetches and never approves anything/),
    ).toBeInTheDocument();

    const verifiedRow = screen.getByText('AMD EPYC 9654').closest('tr');
    expect(verifiedRow).toHaveTextContent('Existing verified');
    expect(verifiedRow).toHaveTextContent('core_count');
    // The model and the new value both show "AMD EPYC 9754" in the same row.
    const proposalRow = screen.getAllByText('AMD EPYC 9754')[0].closest('tr');
    expect(proposalRow).toHaveTextContent('New product');
    expect(proposalRow).toHaveTextContent('Proposal only, not verified by an SME');

    expect(screen.getByText('AMD EPYC 7281')).toBeInTheDocument();
    expect(screen.getByText('not_in_configured_catalogs')).toBeInTheDocument();
    expect(screen.getByText('AMD EPYC 8124P (0.89)')).toBeInTheDocument();
    expect(screen.getByText('possible_naming_mismatch')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Download XLSX report' }));
    expect(
      await screen.findByText('Download started: catalog_change_report_run-abc123.xlsx'),
    ).toBeInTheDocument();
    expect(createObjectURL).toHaveBeenCalled();
    expect(clickSpy).toHaveBeenCalled();

    // Read-only monitoring: every request is a GET.
    expect(
      fetchMock.mock.calls.every(([, init]) => (init?.method ?? 'GET') === 'GET'),
    ).toBe(true);
  });

  it('filters findings by category through the backend endpoint', async () => {
    const user = userEvent.setup();
    const fetchMock = mockFetch((url) => {
      const path = url.pathname;
      if (path === '/masterlist/catalog/runs') {
        return jsonResponse({ total: 1, limit: 50, offset: 0, runs: [makeCatalogRun()] });
      }
      if (path === '/masterlist/catalog/runs/run-abc123/findings') {
        const category = url.searchParams.get('category');
        return jsonResponse(
          findingsResponse({
            category,
            findings: category === 'new_product' ? [proposalFinding()] : [makeCatalogFinding(), proposalFinding()],
            total: category === 'new_product' ? 1 : 2,
          }),
        );
      }
      if (path === '/masterlist/catalog/runs/run-abc123/recall-gaps') {
        return jsonResponse(gapsResponse());
      }
      throw new Error(`Unexpected request ${path}`);
    });

    renderApp('/catalog-report');
    expect(await screen.findByText('AMD EPYC 9654')).toBeInTheDocument();

    const filterGroup = screen.getByRole('group', { name: 'Findings category filter' });
    const newProductFilter = within(filterGroup).getByRole('button', { name: 'New product' });
    await user.click(newProductFilter);

    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some(([input]) => String(input).includes('category=new_product')),
      ).toBe(true);
    });
    expect(newProductFilter).toHaveAttribute('aria-pressed', 'true');
    await waitFor(() => {
      expect(screen.queryByText('AMD EPYC 9654')).not.toBeInTheDocument();
    });
    expect(screen.getAllByText('AMD EPYC 9754').length).toBeGreaterThan(0);
  });

  it('switches between stored runs with the run selector', async () => {
    const user = userEvent.setup();
    mockFetch((url) => {
      const path = url.pathname;
      if (path === '/masterlist/catalog/runs') {
        return jsonResponse({
          total: 2,
          limit: 50,
          offset: 0,
          runs: [
            makeCatalogRun(),
            makeCatalogRun({ run_id: 'run-older', report_available: false }),
          ],
        });
      }
      if (path === '/masterlist/catalog/runs/run-abc123/findings') {
        return jsonResponse(findingsResponse());
      }
      if (path === '/masterlist/catalog/runs/run-abc123/recall-gaps') {
        return jsonResponse(gapsResponse());
      }
      if (path === '/masterlist/catalog/runs/run-older/findings') {
        return jsonResponse(
          findingsResponse({
            run_id: 'run-older',
            findings: [makeCatalogFinding({ run_id: 'run-older', model: 'AMD EPYC 9005' })],
            total: 1,
          }),
        );
      }
      if (path === '/masterlist/catalog/runs/run-older/recall-gaps') {
        return jsonResponse(gapsResponse({ run_id: 'run-older', recall_gaps: [], total: 0 }));
      }
      throw new Error(`Unexpected request ${path}`);
    });

    renderApp('/catalog-report');
    expect(await screen.findByText('AMD EPYC 9654')).toBeInTheDocument();

    const selector = screen.getByRole('combobox', { name: 'Catalog run' });
    expect(within(selector).getAllByRole('option')).toHaveLength(2);
    await user.selectOptions(selector, 'run-older');

    expect(await screen.findByText('AMD EPYC 9005')).toBeInTheDocument();
    expect(screen.queryByText('AMD EPYC 9654')).not.toBeInTheDocument();
    expect(screen.getByText('No recall gaps')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Download XLSX report' })).toBeDisabled();
  });
});
