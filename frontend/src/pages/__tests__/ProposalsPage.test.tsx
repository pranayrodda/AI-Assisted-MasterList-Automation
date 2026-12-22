import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { makeProposal, makeProposalHistory, makeProposalList } from '../../test/fixtures';
import { jsonResponse, mockFetch, renderApp } from '../../test/utils';
import type { Proposal } from '../../types/masterlist';

const longEvidenceText =
  'Official AMD specification table row: Default TDP 360W; configurable TDP 320-400W; verified against the official product page footnote.';

function proposalsFixture(): Proposal[] {
  const statuses = [
    'VERIFIED',
    'FORMAT_DIFFERENCE',
    'PROPOSED_CHANGE',
    'CANNOT_VERIFY',
    'IDENTITY_MISMATCH',
  ];
  return statuses.map((status, index) =>
    makeProposal({
      proposal_id: `proposal-${index + 1}`,
      product_key: `AMD EPYC 900${index + 1}`,
      field_path: `field_${index + 1}`,
      original_value: `orig-${index + 1}`,
      proposed_value: `prop-${index + 1}`,
      comparison_status: status,
      evidence: {
        ...makeProposal().evidence,
        supporting_text: index === 0 ? longEvidenceText : `Supporting text ${index + 1}`,
      },
    }),
  );
}

describe('ProposalsPage', () => {
  it('renders proposals with distinct comparison statuses, source links, and review links', async () => {
    const proposals = proposalsFixture();
    mockFetch((url) => {
      if (url.pathname === '/masterlist/batches/batch-1/proposals') {
        return jsonResponse(
          makeProposalList({ total: proposals.length, limit: 10, proposals }),
        );
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/batches/batch-1/proposals');

    expect(await screen.findByText('AMD EPYC 9001')).toBeInTheDocument();
    const table = screen.getByRole('table');
    expect(within(table).getByText('Verified match')).toBeInTheDocument();
    expect(within(table).getByText('Format difference')).toBeInTheDocument();
    expect(within(table).getAllByText('Proposed change').length).toBeGreaterThan(0);
    expect(within(table).getByText('Cannot verify')).toBeInTheDocument();
    expect(within(table).getByText('Identity mismatch')).toBeInTheDocument();

    expect(screen.getAllByRole('link', { name: 'Review' })[0]).toHaveAttribute(
      'href',
      '/batches/batch-1/review?proposal_id=proposal-1',
    );
    expect(screen.getAllByRole('link', { name: 'Official source' })[0]).toHaveAttribute(
      'href',
      'https://www.amd.com/en/products/cpu/amd-epyc-9654',
    );
    expect(screen.getAllByText('Snapshot snapshot-1').length).toBe(5);
    expect(screen.getByText(/Proposals are not approved corrections until an SME records an approval decision/)).toBeInTheDocument();
  });

  it('expands evidence details with exact supporting text, snapshot reference, and evidence reference', async () => {
    const user = userEvent.setup();
    const proposals = proposalsFixture();
    mockFetch((url) => {
      if (url.pathname === '/masterlist/batches/batch-1/proposals') {
        return jsonResponse(
          makeProposalList({ total: proposals.length, limit: 10, proposals }),
        );
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/batches/batch-1/proposals');
    await screen.findByText('AMD EPYC 9001');

    expect(screen.queryByText(longEvidenceText)).not.toBeInTheDocument();
    await user.click(screen.getAllByRole('button', { name: 'View evidence' })[0]);

    expect(await screen.findByText(longEvidenceText)).toBeInTheDocument();
    expect(screen.getAllByText('Snapshot reference').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Evidence reference').length).toBeGreaterThan(0);
    expect(screen.getAllByText('evidence-ref-1').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Method: regex_table').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Evidence verified').length).toBeGreaterThan(0);
    expect(screen.getByRole('button', { name: 'Hide evidence' })).toBeInTheDocument();
  });

  it('filters proposals by comparison status using backend query parameters', async () => {
    const user = userEvent.setup();
    const proposals = proposalsFixture();
    const fetchMock = mockFetch((url) => {
      if (url.pathname === '/masterlist/batches/batch-1/proposals') {
        const comparison = url.searchParams.get('comparison_status');
        const filtered = comparison
          ? proposals.filter((item) => item.comparison_status === comparison)
          : proposals;
        return jsonResponse(
          makeProposalList({
            total: filtered.length,
            limit: 10,
            comparison_status: comparison,
            proposals: filtered,
          }),
        );
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/batches/batch-1/proposals');
    await screen.findByText('AMD EPYC 9001');

    await user.selectOptions(
      screen.getByLabelText('Comparison status'),
      'PROPOSED_CHANGE',
    );

    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(([input]) =>
          String(input).includes('comparison_status=PROPOSED_CHANGE'),
        ),
      ).toBe(true),
    );
    expect(await screen.findByText('AMD EPYC 9003')).toBeInTheDocument();
    const filteredTable = screen.getByRole('table');
    expect(within(filteredTable).queryByText('Verified match')).not.toBeInTheDocument();
    expect(within(filteredTable).queryByText('Format difference')).not.toBeInTheDocument();
  });

  it('opens proposal review history in a read-only dialog', async () => {
    const user = userEvent.setup();
    const proposals = proposalsFixture();
    mockFetch((url) => {
      if (url.pathname === '/masterlist/batches/batch-1/proposals') {
        return jsonResponse(
          makeProposalList({ total: proposals.length, limit: 10, proposals }),
        );
      }
      if (url.pathname === '/masterlist/proposals/proposal-1/history') {
        return jsonResponse(makeProposalHistory());
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/batches/batch-1/proposals');
    await screen.findByText('AMD EPYC 9001');

    await user.click(screen.getAllByRole('button', { name: 'View review history' })[0]);

    const dialog = await screen.findByRole('dialog', { name: 'Proposal review history' });
    expect(await within(dialog).findByText('Read-only chronological decision history. Audit records cannot be edited here.')).toBeInTheDocument();
    expect(within(dialog).getByText('Confirmed against official specification page.')).toBeInTheDocument();
    expect(within(dialog).getByText('sme_001')).toBeInTheDocument();
    expect(within(dialog).queryByRole('button', { name: /edit/i })).not.toBeInTheDocument();
    expect(within(dialog).queryByRole('button', { name: /delete/i })).not.toBeInTheDocument();

    await user.click(within(dialog).getByRole('button', { name: 'Close' }));
    expect(screen.queryByRole('dialog', { name: 'Proposal review history' })).not.toBeInTheDocument();
  });

  it('shows an empty state when no proposals exist', async () => {
    mockFetch(() => jsonResponse(makeProposalList({ total: 0, proposals: [] })));
    renderApp('/batches/batch-1/proposals');

    expect(await screen.findByText('No proposals found')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Go to verification' })).toHaveAttribute(
      'href',
      '/batches/batch-1/verify',
    );
  });

  it('shows an API error on the proposals page and supports retry', async () => {
    const user = userEvent.setup();
    let calls = 0;
    mockFetch((url) => {
      if (url.pathname === '/masterlist/batches/batch-1/proposals') {
        calls += 1;
        if (calls === 1) {
          return jsonResponse({ detail: 'Proposal service is unavailable.' }, { status: 503 });
        }
        return jsonResponse(makeProposalList({ proposals: [makeProposal()] }));
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/batches/batch-1/proposals');
    expect(await screen.findByText('Proposal service is unavailable.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('AMD EPYC 9654')).toBeInTheDocument();
  });
});
