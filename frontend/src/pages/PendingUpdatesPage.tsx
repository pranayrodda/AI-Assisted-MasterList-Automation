import { useCallback, useEffect, useState } from 'react';
import { EmptyState } from '../components/common/EmptyState';
import { ErrorAlert } from '../components/common/ErrorAlert';
import { LoadingSkeleton } from '../components/common/LoadingSkeleton';
import { Notice, PageHeader } from '../components/common/PageHeader';
import { StatusBadge, statusTone } from '../components/common/StatusBadge';
import { useReviewer } from '../hooks/ReviewerContext';
import { errorMessage } from '../services/api';
import { masterlistApi } from '../services/masterlistApi';
import type { CatalogProposal } from '../types/catalog';
import { humanizeStatus } from '../utils/format';

function makeRequestId(proposalId: string, action: string): string {
  return `ui-${proposalId}-${action}-${Date.now()}`;
}

export function PendingUpdatesPage() {
  const { reviewerId, setReviewerId } = useReviewer();
  const [proposals, setProposals] = useState<CatalogProposal[]>([]);
  const [filter, setFilter] = useState<string>('pending');
  const [listTypeFilter, setListTypeFilter] = useState<string>('all');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [reasonById, setReasonById] = useState<Record<string, string>>({});

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await masterlistApi.listCatalogProposals({
        review_status: filter === 'all' ? undefined : filter,
        list_type: listTypeFilter === 'all' ? undefined : listTypeFilter,
        limit: 200,
      });
      setProposals(response.proposals);
    } catch (err) {
      setError(errorMessage(err));
      setProposals([]);
    } finally {
      setLoading(false);
    }
  }, [filter, listTypeFilter]);

  useEffect(() => {
    void load();
  }, [load]);

  const decide = async (
    proposal: CatalogProposal,
    action: 'APPROVE' | 'REJECT' | 'REQUEST_CHANGES',
  ) => {
    if (!reviewerId.trim()) {
      setError('Enter an SME Reviewer ID before recording a decision.');
      return;
    }
    const reason = (reasonById[proposal.proposal_id] || '').trim();
    if (action !== 'APPROVE' && !reason) {
      setError('A reason is required when rejecting or requesting changes.');
      return;
    }
    setBusyId(proposal.proposal_id);
    setError(null);
    setMessage(null);
    try {
      await masterlistApi.decideCatalogProposal(proposal.proposal_id, {
        action,
        reviewer_id: reviewerId.trim(),
        reason: reason || undefined,
        request_id: makeRequestId(proposal.proposal_id, action),
        expected_proposal_version: proposal.proposal_version,
      });
      setMessage(`Recorded ${action} for ${proposal.model} (${proposal.field}).`);
      await load();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div>
      <PageHeader
        eyebrow="SME Review"
        title="Pending Updates"
        description="Review source-backed proposals for new products and changed factual values. Nothing is published automatically; approved items are applied only when publishing on the MasterList screen."
      />

      {error ? <ErrorAlert message={error} onRetry={load} /> : null}
      {message ? <Notice tone="success">{message}</Notice> : null}

      <div className="card card-body mb-6 flex flex-wrap items-end justify-between gap-4">
        <div className="flex flex-wrap items-end gap-4">
          <label className="text-xs font-medium text-slate-700">
            SME Reviewer ID (POC-only, unauthenticated)
            <input
              type="text"
              value={reviewerId}
              onChange={(e) => setReviewerId(e.target.value)}
              placeholder="e.g. sme-jane"
              className="input mt-1 block w-60"
            />
          </label>
          <label className="text-xs font-medium text-slate-700">
            Status filter
            <select
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              className="input mt-1 block w-44"
            >
              <option value="pending">Pending</option>
              <option value="approved">Approved</option>
              <option value="rejected">Rejected</option>
              <option value="needs_changes">Needs changes</option>
              <option value="all">All</option>
            </select>
          </label>
          <label className="text-xs font-medium text-slate-700">
            Category filter
            <select
              value={listTypeFilter}
              onChange={(e) => setListTypeFilter(e.target.value)}
              className="input mt-1 block w-44"
            >
              <option value="all">All</option>
              <option value="CPU">AMD CPU</option>
              <option value="Cloud instance">AWS instanceType</option>
            </select>
          </label>
        </div>
        <button type="button" className="btn" onClick={() => void load()}>
          Refresh
        </button>
      </div>

      {loading ? (
        <LoadingSkeleton rows={4} label="Loading pending updates" />
      ) : proposals.length === 0 ? (
        <div className="card">
          <EmptyState
            title="No proposals match this filter"
            description="Run the scheduled or manual discovery job on Job History to generate evidence-backed proposals."
          />
        </div>
      ) : (
        <div className="space-y-4">
          {proposals.map((proposal) => {
            const isTerminal =
              proposal.review_status === 'approved' || proposal.review_status === 'rejected';
            const busy = busyId === proposal.proposal_id;
            return (
              <article key={proposal.proposal_id} className="card card-body space-y-3">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <h2 className="text-base font-semibold text-slate-900">
                        {proposal.model}
                      </h2>
                      <StatusBadge tone={proposal.proposal_type === 'add' ? 'amber' : 'blue'}>
                        {proposal.proposal_label || (proposal.proposal_type === 'add' ? 'Proposal only' : 'Proposed update')}
                      </StatusBadge>
                      <StatusBadge tone={statusTone(proposal.review_status)}>
                        {humanizeStatus(proposal.review_status)}
                      </StatusBadge>
                    </div>
                    <p className="mt-1 text-xs text-slate-500">
                      SKU: <span className="font-mono">{proposal.sku}</span> • Field:{' '}
                      <span className="font-mono">{proposal.reference_column || proposal.field}</span> • Run:{' '}
                      <span className="font-mono">{proposal.run_id}</span> • v{proposal.proposal_version}
                    </p>
                  </div>
                  {proposal.source_url ? (
                    <a
                      href={proposal.source_url}
                      target="_blank"
                      rel="noreferrer"
                      className="text-xs font-medium text-blue-700 hover:underline"
                    >
                      Official source ↗
                    </a>
                  ) : null}
                </div>

                <div className="grid gap-3 sm:grid-cols-2">
                  <div className="rounded-lg bg-slate-50 p-3 text-xs">
                    <p className="font-semibold text-slate-500">Current value</p>
                    <p className="mt-1 font-mono text-slate-800">{proposal.old_value || '(none)'}</p>
                  </div>
                  <div className="rounded-lg bg-blue-50 p-3 text-xs">
                    <p className="font-semibold text-blue-700">Proposed value</p>
                    <p className="mt-1 font-mono text-blue-900">{proposal.proposed_value}</p>
                  </div>
                </div>

                <div className="rounded-lg border border-slate-200 bg-white p-3 text-xs">
                  <p className="font-semibold text-slate-600">Stored snapshot evidence</p>
                  <pre className="mt-1 whitespace-pre-wrap font-mono text-slate-700">
                    {proposal.evidence_snippet}
                  </pre>
                  <p className="mt-1 font-mono text-[11px] text-slate-400">
                    snapshot: {proposal.snapshot_hash}
                  </p>
                </div>

                {!isTerminal ? (
                  <div className="flex flex-wrap items-center gap-3 pt-1">
                    <input
                      type="text"
                      value={reasonById[proposal.proposal_id] || ''}
                      onChange={(e) =>
                        setReasonById((prev) => ({ ...prev, [proposal.proposal_id]: e.target.value }))
                      }
                      placeholder="Reason (required for reject / request changes)"
                      className="input min-w-[16rem] flex-1"
                    />
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      disabled={busy}
                      onClick={() => void decide(proposal, 'APPROVE')}
                    >
                      Approve
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm"
                      disabled={busy}
                      onClick={() => void decide(proposal, 'REQUEST_CHANGES')}
                    >
                      Request changes
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm text-red-700"
                      disabled={busy}
                      onClick={() => void decide(proposal, 'REJECT')}
                    >
                      Reject
                    </button>
                  </div>
                ) : (
                  <p className="text-xs text-slate-500">
                    Decided by <span className="font-medium">{proposal.reviewed_by || 'unknown'}</span>.
                  </p>
                )}
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
}
