import { screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { makeBatchList, makeBatchSummary } from '../../test/fixtures';
import { jsonResponse, mockFetch, renderApp } from '../../test/utils';

const PRIMARY_FIVE: Array<[string, string]> = [
  ['Dashboard', '/'],
  ['Source Registry', '/source-registry'],
  ['MasterList', '/masterlist'],
  ['Pending Updates', '/pending-updates'],
  ['Job History', '/job-history'],
];

describe('navigation', () => {
  it('shows only the five primary source-driven screens in primary navigation', () => {
    mockFetch(() => jsonResponse({}, { status: 500 }));
    renderApp('/source-registry');

    const nav = screen.getByRole('navigation', { name: 'Main navigation' });
    const links = within(nav).getAllByRole('link');
    expect(links).toHaveLength(5);

    for (const [label, href] of PRIMARY_FIVE) {
      expect(within(nav).getByRole('link', { name: label })).toHaveAttribute('href', href);
    }

    // Legacy upload-based screens are moved out of primary navigation.
    expect(within(nav).queryByRole('link', { name: /Upload Reference List/i })).not.toBeInTheDocument();
    expect(within(nav).queryByRole('link', { name: /Discover Entries/i })).not.toBeInTheDocument();
    expect(within(nav).queryByRole('link', { name: /Batch History/i })).not.toBeInTheDocument();
  });

  it('keeps legacy upload-based verification routes reachable directly', () => {
    mockFetch(() => jsonResponse({}, { status: 500 }));
    renderApp('/upload');

    expect(screen.getByRole('heading', { name: 'Upload MasterList' })).toBeInTheDocument();
    expect(screen.getByLabelText('MasterList file')).toBeInTheDocument();
  });

  it('keeps the existing batch history route reachable directly', async () => {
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
});
