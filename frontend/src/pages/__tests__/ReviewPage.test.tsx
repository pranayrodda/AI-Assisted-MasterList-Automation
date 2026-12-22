import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import {
  makeDecision,
  makeProposal,
  makeProposalList,
  makeReviewGroup,
  makeReviewGroupList,
} from '../../test/fixtures';
import type { Proposal, ReviewGroup } from '../../types/masterlist';
import { jsonBody, jsonResponse, mockFetch, renderApp } from '../../test/utils';

function proposalsFor(reviewStatus?: string | null): Proposal[] {
  const all = [makeProposal()];
  return reviewStatus ? all.filter((item) => item.review_status === reviewStatus) : all;
}

describe('ReviewPage', () => {
  it('labels reviewer identity as POC-only and records an individual approval after confirmation', async () => {
    const user = userEvent.setup();
    let proposals = [makeProposal()];
    const fetchMock = mockFetch((url, init) => {
      const method = init.method ?? 'GET';
      if (url.pathname === '/masterlist/batches/batch-1/proposals' && method === 'GET') {
        const reviewStatus = url.searchParams.get('review_status');
        const filtered = reviewStatus
          ? proposals.filter((item) => item.review_status === reviewStatus)
          : proposals;
        return jsonResponse(
          makeProposalList({
            total: filtered.length,
            limit: Number(url.searchParams.get('limit') ?? '50'),
            review_status: reviewStatus,
            proposals: filtered,
          }),
        );
      }
      if (url.pathname === '/masterlist/review-groups' && method === 'GET') {
        return jsonResponse(makeReviewGroupList({ total: 0, groups: [] }));
      }
      if (url.pathname === '/masterlist/proposals/proposal-1/decision' && method === 'POST') {
        const decision = makeDecision();
        proposals = [
          {
            ...proposals[0],
            review_status: 'approved',
            reviewed_by: 'sme_001',
            latest_decision_id: decision.decision_id,
          },
        ];
        return jsonResponse({
          ...proposals[0],
          decision,
          idempotent: false,
        });
      }
      throw new Error(`Unexpected request ${method} ${url.pathname}`);
    });

    renderApp('/batches/batch-1/review');

    expect(
      await screen.findByText(/backend records the reviewer ID supplied in each request without authentication/i),
    ).toBeInTheDocument();
    await screen.findByRole('button', { name: 'Approve proposal' });

    await user.click(screen.getByRole('button', { name: 'Approve proposal' }));
    expect(
      await screen.findByText('Reviewer ID is required before recording a decision.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();

    await user.type(screen.getByLabelText('Reviewer ID (POC only)'), 'sme_001');
    await user.click(screen.getByRole('button', { name: 'Approve proposal' }));

    const dialog = await screen.findByRole('dialog', { name: 'Confirm proposal approval' });
    expect(within(dialog).getByText(/Proposal version:/)).toBeInTheDocument();
    expect(within(dialog).getByText(/v2/)).toBeInTheDocument();
    expect(within(dialog).getByText(/Reviewer ID:/)).toBeInTheDocument();
    expect(within(dialog).getByText(/AMD EPYC 9654/)).toBeInTheDocument();

    await user.click(within(dialog).getByRole('button', { name: 'Confirm approval' }));

    expect(
      await screen.findByText('Decision recorded: Approved for proposal version v2.'),
    ).toBeInTheDocument();

    const decisionCalls = fetchMock.mock.calls.filter(([input]) =>
      String(input).includes('/masterlist/proposals/proposal-1/decision'),
    );
    expect(decisionCalls).toHaveLength(1);
    const [, init] = decisionCalls[0] as unknown as [RequestInfo, RequestInit];
    const body = jsonBody<Record<string, unknown>>(init);
    expect(body.action).toBe('APPROVE');
    expect(body.reviewer_id).toBe('sme_001');
    expect(body.reason).toBeNull();
    expect(body.expected_proposal_version).toBe(2);
    expect(typeof body.request_id).toBe('string');
    expect((body.request_id as string).length).toBeGreaterThan(0);
  });

  it('requires a reason for rejection and records the rejection with expected version', async () => {
    const user = userEvent.setup();
    let proposals = [makeProposal()];
    const fetchMock = mockFetch((url, init) => {
      const method = init.method ?? 'GET';
      if (url.pathname === '/masterlist/batches/batch-1/proposals' && method === 'GET') {
        const reviewStatus = url.searchParams.get('review_status');
        const filtered = reviewStatus
          ? proposals.filter((item) => item.review_status === reviewStatus)
          : proposals;
        return jsonResponse(
          makeProposalList({
            total: filtered.length,
            limit: Number(url.searchParams.get('limit') ?? '50'),
            review_status: reviewStatus,
            proposals: filtered,
          }),
        );
      }
      if (url.pathname === '/masterlist/review-groups' && method === 'GET') {
        return jsonResponse(makeReviewGroupList({ total: 0, groups: [] }));
      }
      if (url.pathname === '/masterlist/proposals/proposal-1/decision' && method === 'POST') {
        const decision = makeDecision({
          action: 'REJECT',
          reason: 'Incorrect TDP value',
          new_status: 'rejected',
        });
        proposals = [
          {
            ...proposals[0],
            review_status: 'rejected',
            reviewed_by: 'sme_002',
            latest_decision_id: decision.decision_id,
          },
        ];
        return jsonResponse({ ...proposals[0], decision, idempotent: false });
      }
      throw new Error(`Unexpected request ${method} ${url.pathname}`);
    });

    renderApp('/batches/batch-1/review');
    await screen.findByRole('button', { name: 'Reject proposal' });
    await user.type(screen.getByLabelText('Reviewer ID (POC only)'), 'sme_002');

    await user.click(screen.getByRole('button', { name: 'Reject proposal' }));
    expect(
      await screen.findByText('A reason is required when rejecting or requesting changes.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(
      fetchMock.mock.calls.some(([input]) => String(input).includes('/decision')),
    ).toBe(false);

    await user.type(
      screen.getByLabelText(/Reason \(required for reject or request changes\)/i),
      'Incorrect TDP value',
    );
    await user.click(screen.getByRole('button', { name: 'Reject proposal' }));

    const dialog = await screen.findByRole('dialog', { name: 'Confirm proposal rejection' });
    await user.click(within(dialog).getByRole('button', { name: 'Confirm rejection' }));

    expect(
      await screen.findByText('Decision recorded: Rejected for proposal version v2.'),
    ).toBeInTheDocument();

    const decisionCall = fetchMock.mock.calls.find(([input]) =>
      String(input).includes('/masterlist/proposals/proposal-1/decision'),
    );
    const [, init] = decisionCall as unknown as [RequestInfo, RequestInit];
    const body = jsonBody<Record<string, unknown>>(init);
    expect(body.action).toBe('REJECT');
    expect(body.reason).toBe('Incorrect TDP value');
    expect(body.expected_proposal_version).toBe(2);
    expect(body.reviewer_id).toBe('sme_002');
  });

  it('handles a 409 version conflict by reloading the latest proposal state', async () => {
    const user = userEvent.setup();
    let conflicted = false;
    const fetchMock = mockFetch((url, init) => {
      const method = init.method ?? 'GET';
      if (url.pathname === '/masterlist/batches/batch-1/proposals' && method === 'GET') {
        const reviewStatus = url.searchParams.get('review_status');
        const current = makeProposal({ proposal_version: conflicted ? 3 : 2 });
        const filtered = reviewStatus ? [current].filter((item) => item.review_status === reviewStatus) : [current];
        return jsonResponse(
          makeProposalList({
            total: filtered.length,
            limit: Number(url.searchParams.get('limit') ?? '50'),
            review_status: reviewStatus,
            proposals: filtered,
          }),
        );
      }
      if (url.pathname === '/masterlist/review-groups' && method === 'GET') {
        return jsonResponse(makeReviewGroupList({ total: 0, groups: [] }));
      }
      if (url.pathname === '/masterlist/proposals/proposal-1/decision' && method === 'POST') {
        conflicted = true;
        return jsonResponse(
          { detail: 'Proposal version conflict; reload the proposal and retry.' },
          { status: 409 },
        );
      }
      throw new Error(`Unexpected request ${method} ${url.pathname}`);
    });

    renderApp('/batches/batch-1/review');
    await screen.findByRole('button', { name: 'Approve proposal' });
    await user.type(screen.getByLabelText('Reviewer ID (POC only)'), 'sme_001');
    await user.click(screen.getByRole('button', { name: 'Approve proposal' }));
    const dialog = await screen.findByRole('dialog', { name: 'Confirm proposal approval' });
    await user.click(within(dialog).getByRole('button', { name: 'Confirm approval' }));

    expect(
      await screen.findByText('HTTP 409 conflict — reloaded latest state'),
    ).toBeInTheDocument();
    expect(screen.getByText(/Proposal version conflict; reload the proposal and retry\./)).toBeInTheDocument();
    expect(screen.getByText(/Proposals were refreshed; review the latest version before trying again\./)).toBeInTheDocument();
    await waitFor(() => expect(screen.getAllByText(/v3/).length).toBeGreaterThan(0));
    expect(screen.queryByText(/Decision recorded:/)).not.toBeInTheDocument();
    expect(
      fetchMock.mock.calls.filter(([input]) =>
        String(input).includes('/masterlist/batches/batch-1/proposals'),
      ).length,
    ).toBeGreaterThan(2);
  });

  it('displays group evidence and affected counts and confirms a group decision', async () => {
    const user = userEvent.setup();
    const group = makeReviewGroup();
    let groupFetches = 0;
    const fetchMock = mockFetch((url, init) => {
      const method = init.method ?? 'GET';
      if (url.pathname === '/masterlist/batches/batch-1/proposals' && method === 'GET') {
        return jsonResponse(makeProposalList({ proposals: proposalsFor(url.searchParams.get('review_status')) }));
      }
      if (url.pathname === '/masterlist/review-groups' && method === 'GET') {
        groupFetches += 1;
        return jsonResponse(makeReviewGroupList({ total: 1, groups: [group] }));
      }
      if (
        url.pathname === '/masterlist/review-groups/group-1/decision' &&
        method === 'POST'
      ) {
        return jsonResponse({
          ...makeReviewGroup({ group_status: 'approved', review_status: 'approved' }),
          decisions: [makeDecision({ scope: 'group', group_id: 'group-1' })],
          idempotent: false,
        });
      }
      throw new Error(`Unexpected request ${method} ${url.pathname}`);
    });

    renderApp('/batches/batch-1/review');
    await screen.findByText(/Group ID: group-1/);
    const groupCard = screen.getByText(/Group ID: group-1/).closest('article');
    expect(groupCard).not.toBeNull();
    const scoped = within(groupCard as HTMLElement);
    expect(scoped.getByText('2 affected proposals')).toBeInTheDocument();
    expect(scoped.getByText('1 record')).toBeInTheDocument();
    expect(scoped.getByText('Default TDP: 360W')).toBeInTheDocument();
    expect(scoped.getByText('Exact supporting text')).toBeInTheDocument();
    expect(scoped.getAllByText(/AMD EPYC 9654/).length).toBeGreaterThan(0);
    expect(
      screen.getByText(/The frontend never groups records independently/),
    ).toBeInTheDocument();

    await user.type(screen.getByLabelText('Reviewer ID (POC only)'), 'sme_001');
    const groupFetchesBefore = groupFetches;
    await user.click(screen.getByRole('button', { name: 'Approve group' }));

    const dialog = await screen.findByRole('dialog', { name: 'Confirm group approval' });
    expect(within(dialog).getByText(/Affected proposals:/)).toBeInTheDocument();
    expect(within(dialog).getByText(/2/, { selector: 'p' })).toBeInTheDocument();
    expect(within(dialog).getByText(/Group:/)).toBeInTheDocument();

    await user.click(within(dialog).getByRole('button', { name: 'Confirm group approval' }));

    expect(
      await screen.findByText('Group decision recorded: Approved (2 affected proposals).'),
    ).toBeInTheDocument();

    const groupCall = fetchMock.mock.calls.find(([input]) =>
      String(input).includes('/masterlist/review-groups/group-1/decision'),
    );
    const [, init] = groupCall as unknown as [RequestInfo, RequestInit];
    const body = jsonBody<Record<string, unknown>>(init);
    expect(body.action).toBe('APPROVE');
    expect(body.reviewer_id).toBe('sme_001');
    expect(body.expected_proposal_version).toBe(2);
    expect(typeof body.request_id).toBe('string');
    await waitFor(() => expect(groupFetches).toBeGreaterThan(groupFetchesBefore));
  });

  it('handles group decision conflicts and reloads group state without showing success', async () => {
    const user = userEvent.setup();
    let groupFetches = 0;
    const group: ReviewGroup = makeReviewGroup();
    const fetchMock = mockFetch((url, init) => {
      const method = init.method ?? 'GET';
      if (url.pathname === '/masterlist/batches/batch-1/proposals' && method === 'GET') {
        return jsonResponse(makeProposalList({ proposals: proposalsFor(url.searchParams.get('review_status')) }));
      }
      if (url.pathname === '/masterlist/review-groups' && method === 'GET') {
        groupFetches += 1;
        return jsonResponse(makeReviewGroupList({ total: 1, groups: [group] }));
      }
      if (
        url.pathname === '/masterlist/review-groups/group-1/decision' &&
        method === 'POST'
      ) {
        return jsonResponse(
          { detail: 'Group decision conflict: a proposal was modified concurrently; no group decision was applied.' },
          { status: 409 },
        );
      }
      throw new Error(`Unexpected request ${method} ${url.pathname}`);
    });

    renderApp('/batches/batch-1/review');
    await screen.findByText(/Group ID: group-1/);
    await user.type(screen.getByLabelText('Reviewer ID (POC only)'), 'sme_001');
    const groupFetchesBefore = groupFetches;

    await user.click(screen.getByRole('button', { name: 'Approve group' }));
    const dialog = await screen.findByRole('dialog', { name: 'Confirm group approval' });
    await user.click(within(dialog).getByRole('button', { name: 'Confirm group approval' }));

    expect(
      await screen.findByText('Group decision conflict or partial failure'),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/The review groups were refreshed\. No partial group approval is shown as successful\./),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Group decision recorded:/)).not.toBeInTheDocument();
    await waitFor(() => expect(groupFetches).toBeGreaterThan(groupFetchesBefore));
    expect(
      fetchMock.mock.calls.filter(([input]) =>
        String(input).includes('/masterlist/review-groups/group-1/decision'),
      ),
    ).toHaveLength(1);
  });
});
