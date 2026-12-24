import { screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { makeBatchList, makeBatchSummary } from '../../test/fixtures';
import { jsonResponse, mockFetch, renderApp } from '../../test/utils';

const CATALOG_LINKS: Array<[string, string]> = [
  ['Catalog Report', '/catalog-report'],
  ['Source Registry', '/source-registry'],
];

const PRIMARY_LINKS: Array<[string, string]> = [
  ['Dashboard', '/'],
  ['Discover Entries (analyst upload)', '/discover'],
  ['Discovery History', '/discover/history'],
];

const VERIFICATION_LINKS: Array<[string, string]> = [
  ['Batch History', '/batches'],
  ['Upload Reference List', '/upload'],
  ['Correction Proposals', '/proposals'],
  ['SME Review', '/review'],
  ['Audit History', '/audit'],
  ['Export', '/export'],
];

describe('navigation', () => {
  it('groups primary discovery, reference verification, and reference navigation', () => {
    mockFetch(() => jsonResponse({}, { status: 500 }));
    renderApp('/discover');

    const nav = screen.getByRole('navigation', { name: 'Main navigation' });
    const catalogHeading = within(nav).getByText('Catalog Discovery');
    expect(catalogHeading).toBeInTheDocument();
    expect(within(nav).getByText('Primary workflow')).toBeInTheDocument();
    expect(within(nav).getByText('Reference verification')).toBeInTheDocument();
    expect(within(nav).getByText('Reference')).toBeInTheDocument();

    // Catalog Discovery comes first, before the primary workflow.
    expect(
      catalogHeading.compareDocumentPosition(within(nav).getByText('Primary workflow')) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();

    for (const [label, href] of CATALOG_LINKS) {
      expect(within(nav).getByRole('link', { name: label })).toHaveAttribute('href', href);
    }
    for (const [label, href] of PRIMARY_LINKS) {
      expect(within(nav).getByRole('link', { name: label })).toHaveAttribute('href', href);
    }
    for (const [label, href] of VERIFICATION_LINKS) {
      expect(within(nav).getByRole('link', { name: label })).toHaveAttribute('href', href);
    }
    expect(within(nav).getByRole('link', { name: 'Reference Baseline' })).toHaveAttribute(
      'href',
      '/reference-baseline',
    );
  });

  it('keeps the existing reference-verification upload screen reachable', () => {
    mockFetch(() => jsonResponse({}, { status: 500 }));
    renderApp('/upload');

    expect(screen.getByRole('heading', { name: 'Upload MasterList' })).toBeInTheDocument();
    expect(screen.getByLabelText('MasterList file')).toBeInTheDocument();
  });

  it('keeps the existing batch history screen reachable', async () => {
    mockFetch(() => jsonResponse(makeBatchList({ total: 0, batches: [] })));
    renderApp('/batches');

    expect(await screen.findByRole('heading', { name: 'Batch history' })).toBeInTheDocument();
  });

  it('routes verification sections through a batch picker to the existing screens', async () => {
    mockFetch((url) => {
      if (url.pathname === '/masterlist/batches') {
        return jsonResponse(
          makeBatchList({
            total: 1,
            limit: 50,
            batches: [makeBatchSummary({ batch_id: 'batch-1', filename: 'reference.xlsx' })],
          }),
        );
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/proposals');

    expect(await screen.findByRole('heading', { name: 'Correction Proposals' })).toBeInTheDocument();
    expect(await screen.findByText('reference.xlsx')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'View proposals' })).toHaveAttribute(
      'href',
      '/batches/batch-1/proposals',
    );
  });

  it('keeps batch-scoped verification routes intact', async () => {
    mockFetch((url) => {
      if (url.pathname === '/masterlist/batches') {
        return jsonResponse(makeBatchList({ total: 0, batches: [] }));
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/batches');

    expect(await screen.findByRole('heading', { name: 'Batch history' })).toBeInTheDocument();
    expect(screen.getByText('No upload batches')).toBeInTheDocument();
  });
});
