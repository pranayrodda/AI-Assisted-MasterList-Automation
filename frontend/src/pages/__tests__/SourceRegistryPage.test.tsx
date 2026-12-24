import { screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { makeRegistrySummary } from '../../test/fixtures';
import { jsonResponse, mockFetch, renderApp } from '../../test/utils';

function statValue(label: string): string {
  const labelElement = screen.getByText(label);
  return labelElement.parentElement?.children[1]?.textContent ?? '';
}

function statCardText(label: string): string {
  const labelElement = screen.getByText(label);
  return labelElement.parentElement?.textContent ?? '';
}

describe('SourceRegistryPage', () => {
  it('shows a loading state while the registry summary loads', async () => {
    mockFetch(() => new Promise<Response>(() => {}));

    renderApp('/source-registry');

    expect(await screen.findByRole('status', { name: 'Loading source registry' })).toBeInTheDocument();
  });

  it('shows the No run yet empty state with the CLI command when the registry is empty', async () => {
    mockFetch((url) => {
      if (url.pathname === '/masterlist/registry/summary') {
        return jsonResponse(
          makeRegistrySummary({
            total: 0,
            allowlisted: 0,
            blocked: 0,
            by_kind: {},
            by_status: {},
            by_list_type: {},
            by_domain: {},
            by_extractor: {},
            by_block_reason: {},
            sources: [],
          }),
        );
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/source-registry');

    expect(await screen.findByText('No run yet')).toBeInTheDocument();
    expect(screen.getByText('python backend/run_catalog_report.py')).toBeInTheDocument();
  });

  it('shows a clear error state instead of zeros when the registry API is unavailable', async () => {
    mockFetch((url) => {
      if (url.pathname === '/masterlist/registry/summary') {
        return jsonResponse({ detail: 'Registry API is unavailable.' }, { status: 503 });
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/source-registry');

    expect(await screen.findByText('Registry API is unavailable.')).toBeInTheDocument();
    // The error state replaces the empty state instead of showing zeros.
    expect(screen.queryByText('No run yet')).not.toBeInTheDocument();
    expect(screen.queryByText('Total sources')).not.toBeInTheDocument();
    expect(screen.queryByText('0')).not.toBeInTheDocument();
  });

  it('shows totals, breakdowns, and the read-only sources table', async () => {
    const fetchMock = mockFetch((url) => {
      if (url.pathname === '/masterlist/registry/summary') {
        return jsonResponse(makeRegistrySummary());
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/source-registry');

    expect(await screen.findByText('Showing 2 of 2 registered sources.')).toBeInTheDocument();

    expect(statValue('Total sources')).toBe('2');
    expect(statValue('Allowlisted')).toBe('1');
    expect(statValue('Blocked')).toBe('1');
    expect(statCardText('Blocked')).toContain('Recorded and never fetched');

    for (const title of [
      'By domain',
      'By kind',
      'By status',
      'By list type',
      'By extractor',
      'By blocked reason',
    ]) {
      expect(screen.getByText(title)).toBeInTheDocument();
    }
    expect(screen.getAllByText('domain_not_allowed').length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText('amd_cpu').length).toBeGreaterThanOrEqual(2);

    const activeRow = screen.getByRole('link', { name: /www\.amd\.com/ }).closest('tr');
    expect(activeRow).toHaveTextContent('amd.com');
    expect(activeRow).toHaveTextContent('product');
    expect(activeRow).toHaveTextContent('CPU');
    expect(activeRow).toHaveTextContent('active');
    expect(activeRow).toHaveTextContent('amd_cpu');

    const blockedRow = screen.getByRole('link', { name: /techpowerup/ }).closest('tr');
    expect(blockedRow).toHaveTextContent('www.techpowerup.com');
    expect(blockedRow).toHaveTextContent('catalog');
    expect(blockedRow).toHaveTextContent('blocked');
    expect(blockedRow).toHaveTextContent('domain_not_allowed');

    expect(screen.getByText(/recorded as blocked and are never fetched/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Catalog report' })).toHaveAttribute(
      'href',
      '/catalog-report',
    );

    // Read-only monitoring: every request is a GET.
    expect(
      fetchMock.mock.calls.every(([, init]) => (init?.method ?? 'GET') === 'GET'),
    ).toBe(true);
  });
});
