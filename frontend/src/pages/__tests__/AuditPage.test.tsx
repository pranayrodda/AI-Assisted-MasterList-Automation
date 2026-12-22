import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { makeBatchDecisions, makeDecision, makeProposalHistory } from '../../test/fixtures';
import { jsonResponse, mockFetch, renderApp } from '../../test/utils';

describe('AuditPage', () => {
  it('renders batch decisions read-only with all audit fields and filters by action', async () => {
    const user = userEvent.setup();
    const approveDecision = makeDecision({
      action: 'APPROVE',
      reviewer_id: 'sme_001',
      reason: 'Verified against official specification.',
      previous_status: 'pending',
      new_status: 'approved',
      proposal_version: 2,
      evidence_reference: 'evref-1',
      snapshot_id: 'snap-1',
    });
    const rejectDecision = makeDecision({
      decision_id: 'decision-2',
      proposal_id: 'proposal-2',
      action: 'REJECT',
      reviewer_id: 'sme_002',
      reason: 'Wrong value.',
      previous_status: 'pending',
      new_status: 'rejected',
      evidence_reference: 'evref-2',
    });
    const fetchMock = mockFetch((url) => {
      if (url.pathname === '/masterlist/batches/batch-1/decisions') {
        const action = url.searchParams.get('action');
        if (action === 'REJECT') {
          return jsonResponse(
            makeBatchDecisions({
              action: 'REJECT',
              total: 1,
              decisions: [rejectDecision],
            }),
          );
        }
        return jsonResponse(makeBatchDecisions({ total: 1, decisions: [approveDecision] }));
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/batches/batch-1/audit');

    expect(await screen.findByText('sme_001')).toBeInTheDocument();
    const table = screen.getByRole('table');
    expect(within(table).getByText('APPROVE')).toBeInTheDocument();
    expect(within(table).getByText('Verified against official specification.')).toBeInTheDocument();
    expect(within(table).getByText('Pending')).toBeInTheDocument();
    expect(within(table).getByText('Approved')).toBeInTheDocument();
    expect(within(table).getByText('v2')).toBeInTheDocument();
    expect(within(table).getByText('evref-1')).toBeInTheDocument();
    expect(within(table).getByText('Snapshot: snap-1')).toBeInTheDocument();
    expect(
      screen.getByText(/Audit records are read-only in this UI and cannot be edited or deleted\./),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /edit/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /delete/i })).not.toBeInTheDocument();

    await user.selectOptions(screen.getByLabelText('Action filter'), 'REJECT');

    expect(await screen.findByText('sme_002')).toBeInTheDocument();
    expect(screen.getByText('Wrong value.')).toBeInTheDocument();
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(([input]) => String(input).includes('action=REJECT')),
      ).toBe(true),
    );
  });

  it('paginates batch decisions chronologically', async () => {
    const user = userEvent.setup();
    const fetchMock = mockFetch((url) => {
      if (url.pathname === '/masterlist/batches/batch-1/decisions') {
        const offset = Number(url.searchParams.get('offset') ?? '0');
        if (offset === 0) {
          return jsonResponse(
            makeBatchDecisions({
              total: 25,
              limit: 10,
              offset: 0,
              decisions: [makeDecision({ reviewer_id: 'page-one-reviewer' })],
            }),
          );
        }
        return jsonResponse(
          makeBatchDecisions({
            total: 25,
            limit: 10,
            offset: 10,
            decisions: [makeDecision({ decision_id: 'decision-11', reviewer_id: 'page-two-reviewer' })],
          }),
        );
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/batches/batch-1/audit');
    expect(await screen.findByText('page-one-reviewer')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Next page' }));

    expect(await screen.findByText('page-two-reviewer')).toBeInTheDocument();
    expect(screen.getByText('11–20')).toBeInTheDocument();
    expect(
      fetchMock.mock.calls.some(([input]) => String(input).includes('offset=10')),
    ).toBe(true);
  });

  it('loads read-only proposal decision history by proposal ID', async () => {
    const user = userEvent.setup();
    const fetchMock = mockFetch((url) => {
      if (url.pathname === '/masterlist/batches/batch-1/decisions') {
        return jsonResponse(makeBatchDecisions({ total: 0, decisions: [] }));
      }
      if (url.pathname === '/masterlist/proposals/proposal-1/history') {
        return jsonResponse(
          makeProposalHistory({
            decisions: [
              makeDecision({
                reviewer_id: 'sme_history',
                reason: 'History reason recorded earlier.',
              }),
            ],
          }),
        );
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/batches/batch-1/audit');
    expect(await screen.findByText('No decisions recorded')).toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: 'Proposal history' }));
    await user.type(screen.getByLabelText('Proposal ID'), 'proposal-1');
    await user.click(screen.getByRole('button', { name: 'Load proposal history' }));

    expect(await screen.findByText('History reason recorded earlier.')).toBeInTheDocument();
    expect(screen.getByText('sme_history')).toBeInTheDocument();
    expect(
      screen.getByText('Read-only chronological decision history. Audit records cannot be edited here.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /edit/i })).not.toBeInTheDocument();
    expect(
      fetchMock.mock.calls.some(([input]) =>
        String(input).includes('/masterlist/proposals/proposal-1/history'),
      ),
    ).toBe(true);
  });

  it('shows an error when audit decisions cannot be loaded', async () => {
    mockFetch(() =>
      jsonResponse({ detail: 'Audit records are unavailable.' }, { status: 503 }),
    );
    renderApp('/batches/batch-1/audit');

    expect(await screen.findByText('Audit records are unavailable.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
  });
});
