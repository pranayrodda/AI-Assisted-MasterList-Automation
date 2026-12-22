import { useCallback, useEffect, useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useReviewer } from '../../hooks/ReviewerContext';
import { errorMessage, getErrorStatus } from '../../services/api';
import { masterlistApi } from '../../services/masterlistApi';
import type { Proposal, ReviewAction } from '../../types/masterlist';
import { formatValue, generateRequestId, humanizeStatus } from '../../utils/format';
import { ConfirmDialog } from '../common/ConfirmDialog';
import { EmptyState } from '../common/EmptyState';
import { ErrorAlert } from '../common/ErrorAlert';
import { LoadingSkeleton } from '../common/LoadingSkeleton';
import { Notice } from '../common/PageHeader';
import {
  StatusBadge,
  comparisonLabel,
  comparisonTone,
  statusTone,
} from '../common/StatusBadge';
import { ProposalEvidenceDetails } from '../proposals/ProposalEvidenceDetails';

interface PendingDecision {
  action: ReviewAction;
  reason: string;
  requestId: string;
}

const DIALOG_COPY: Record<ReviewAction, { title: string; confirm: string; tone: 'success' | 'danger' | 'warning' }> = {
  APPROVE: { title: 'Confirm proposal approval', confirm: 'Confirm approval', tone: 'success' },
  REJECT: { title: 'Confirm proposal rejection', confirm: 'Confirm rejection', tone: 'danger' },
  REQUEST_CHANGES: { title: 'Confirm request for changes', confirm: 'Confirm request changes', tone: 'warning' },
};

export function IndividualReviewSection({
  batchId,
  refreshSignal = 0,
}: {
  batchId: string;
  refreshSignal?: number;
}) {
  const { reviewerId } = useReviewer();
  const [searchParams] = useSearchParams();
  const initialProposalId = searchParams.get('proposal_id') ?? '';

  const [filter, setFilter] = useState(initialProposalId ? '' : 'pending');
  const [proposals, setProposals] = useState<Proposal[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [selectedProposal, setSelectedProposal] = useState<Proposal | null>(null);
  const [reason, setReason] = useState('');
  const [formError, setFormError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [conflictMessage, setConflictMessage] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);
  const [pendingDecision, setPendingDecision] = useState<PendingDecision | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const loadProposals = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const result = await masterlistApi.listProposals(batchId, {
        limit: 50,
        offset: 0,
        review_status: filter || undefined,
      });
      setProposals(result.proposals);
      setTotal(result.total);
    } catch (err) {
      setLoadError(errorMessage(err));
      setProposals([]);
      setTotal(0);
    } finally {
      setLoading(false);
    }
  }, [batchId, filter]);

  useEffect(() => {
    void loadProposals();
  }, [loadProposals]);

  useEffect(() => {
    if (selectedProposal) return;
    if (initialProposalId) {
      const match = proposals.find((item) => item.proposal_id === initialProposalId);
      if (match) {
        setSelectedProposal(match);
        return;
      }
    }
    if (proposals.length > 0) setSelectedProposal(proposals[0]);
  }, [proposals, selectedProposal, initialProposalId]);

  const refreshSelected = useCallback(
    async (proposalId: string) => {
      try {
        const all = await masterlistApi.listProposals(batchId, { limit: 500, offset: 0 });
        const match = all.proposals.find((item) => item.proposal_id === proposalId);
        if (match) setSelectedProposal(match);
      } catch {
        // The visible conflict message already asks the user to refresh.
      }
    },
    [batchId],
  );

  useEffect(() => {
    if (refreshSignal === 0) return;
    void loadProposals();
    if (selectedProposal) void refreshSelected(selectedProposal.proposal_id);
    // Refresh when a group decision changes member proposals.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refreshSignal]);

  const proposeDecision = (action: ReviewAction) => {
    setFormError(null);
    setActionError(null);
    setConflictMessage(null);
    setSuccessMessage(null);
    if (!selectedProposal) return;
    if (selectedProposal.review_status !== 'pending') {
      setFormError('Only pending proposals can receive a decision.');
      return;
    }
    if (!reviewerId.trim()) {
      setFormError('Reviewer ID is required before recording a decision.');
      return;
    }
    const trimmedReason = reason.trim();
    if ((action === 'REJECT' || action === 'REQUEST_CHANGES') && !trimmedReason) {
      setFormError('A reason is required when rejecting or requesting changes.');
      return;
    }
    setPendingDecision({
      action,
      reason: trimmedReason,
      requestId: generateRequestId(),
    });
  };

  const confirmDecision = async () => {
    if (!pendingDecision || !selectedProposal || submitting) return;
    setSubmitting(true);
    setActionError(null);
    setConflictMessage(null);
    setSuccessMessage(null);
    try {
      const updated = await masterlistApi.decideProposal(selectedProposal.proposal_id, {
        action: pendingDecision.action,
        reviewer_id: reviewerId.trim(),
        reason: pendingDecision.reason || null,
        expected_proposal_version: selectedProposal.proposal_version,
        request_id: pendingDecision.requestId,
      });
      setSelectedProposal(updated);
      setPendingDecision(null);
      setReason('');
      setSuccessMessage(
        `Decision recorded: ${humanizeStatus(updated.review_status)} for proposal version v${updated.proposal_version}.`,
      );
      await loadProposals();
    } catch (err) {
      setPendingDecision(null);
      if (getErrorStatus(err) === 409) {
        setConflictMessage(
          `${errorMessage(err)} Proposals were refreshed; review the latest version before trying again.`,
        );
        await Promise.all([loadProposals(), refreshSelected(selectedProposal.proposal_id)]);
      } else {
        setActionError(errorMessage(err));
      }
    } finally {
      setSubmitting(false);
    }
  };

  const isPending = selectedProposal?.review_status === 'pending';
  const dialogCopy = pendingDecision ? DIALOG_COPY[pendingDecision.action] : null;
  const filterCountLabel = useMemo(
    () => `${total} proposal${total === 1 ? '' : 's'} match the current filter`,
    [total],
  );

  return (
    <section className="space-y-4" aria-labelledby="individual-review-heading">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 id="individual-review-heading" className="text-xl font-semibold text-slate-900">
            Individual SME review
          </h2>
          <p className="mt-1 text-sm text-slate-500">
            Record approve, reject, or request-changes decisions on one proposal at a time. Suggestions are never treated as approved until a decision is recorded.
          </p>
        </div>
        <div>
          <label htmlFor="individual-review-filter" className="label">
            Show proposals
          </label>
          <select
            id="individual-review-filter"
            className="input w-52"
            value={filter}
            onChange={(event) => {
              setFilter(event.target.value);
              setSelectedProposal(null);
              setFormError(null);
              setActionError(null);
              setConflictMessage(null);
              setSuccessMessage(null);
            }}
          >
            <option value="pending">Pending</option>
            <option value="">All review statuses</option>
            <option value="approved">Approved</option>
            <option value="rejected">Rejected</option>
            <option value="needs_changes">Needs changes</option>
          </select>
        </div>
      </div>

      {conflictMessage ? (
        <ErrorAlert title="HTTP 409 conflict — reloaded latest state" message={conflictMessage} />
      ) : null}
      {actionError ? <ErrorAlert title="Decision could not be recorded" message={actionError} /> : null}
      {successMessage ? <Notice tone="success">{successMessage}</Notice> : null}

      <div className="grid gap-5 xl:grid-cols-[minmax(0,22rem)_1fr]">
        <div className="card overflow-hidden">
          <div className="border-b border-slate-200 px-4 py-3">
            <p className="text-sm font-semibold text-slate-900">Proposals</p>
            <p className="text-xs text-slate-500">{filterCountLabel}</p>
          </div>
          {loading ? (
            <LoadingSkeleton rows={3} label="Loading proposals for review" />
          ) : loadError ? (
            <div className="p-3">
              <ErrorAlert message={loadError} onRetry={loadProposals} />
            </div>
          ) : proposals.length === 0 ? (
            <EmptyState
              title="No proposals to review"
              description="No proposals match this filter. Run analysis or change the filter."
            />
          ) : (
            <ul className="divide-y divide-slate-100">
              {proposals.map((proposal) => {
                const selected = selectedProposal?.proposal_id === proposal.proposal_id;
                return (
                  <li key={proposal.proposal_id}>
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedProposal(proposal);
                        setReason('');
                        setFormError(null);
                        setActionError(null);
                        setConflictMessage(null);
                        setSuccessMessage(null);
                      }}
                      aria-label={`Select proposal ${proposal.product_key ?? ''} ${proposal.field_path}`}
                      className={`w-full px-4 py-3 text-left transition ${
                        selected ? 'bg-blue-50 ring-1 ring-inset ring-blue-200' : 'hover:bg-slate-50'
                      }`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <p className="text-sm font-medium text-slate-900">{proposal.product_key || '—'}</p>
                        <StatusBadge tone={statusTone(proposal.review_status)}>
                          {humanizeStatus(proposal.review_status)}
                        </StatusBadge>
                      </div>
                      <p className="mt-1 font-mono text-xs text-slate-600">{proposal.field_path}</p>
                      <p className="mt-1 text-xs text-slate-500">
                        {formatValue(proposal.original_value)} → {formatValue(proposal.proposed_value)}
                      </p>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        {selectedProposal ? (
          <div className="card card-body space-y-5">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <h3 className="text-lg font-semibold text-slate-900">
                  {selectedProposal.product_key || 'Unknown product'}
                </h3>
                <p className="font-mono text-xs text-slate-500">{selectedProposal.proposal_id}</p>
              </div>
              <div className="flex flex-wrap gap-2">
                <StatusBadge tone={comparisonTone(selectedProposal.comparison_status)}>
                  {comparisonLabel(selectedProposal.comparison_status)}
                </StatusBadge>
                <StatusBadge tone={statusTone(selectedProposal.review_status)}>
                  {humanizeStatus(selectedProposal.review_status)}
                </StatusBadge>
              </div>
            </div>

            <dl className="grid gap-4 sm:grid-cols-2">
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                <dt className="text-xs font-semibold uppercase tracking-wide text-slate-500">Original value</dt>
                <dd className="mt-1 break-words text-sm font-medium text-slate-900">
                  {formatValue(selectedProposal.original_value)}
                </dd>
              </div>
              <div className="rounded-lg border border-blue-200 bg-blue-50 p-3">
                <dt className="text-xs font-semibold uppercase tracking-wide text-blue-700">Proposed value</dt>
                <dd className="mt-1 break-words text-sm font-semibold text-slate-900">
                  {formatValue(selectedProposal.proposed_value)}
                </dd>
              </div>
              <div>
                <dt className="text-xs font-semibold uppercase tracking-wide text-slate-500">Field</dt>
                <dd className="mt-1 font-mono text-sm text-slate-800">{selectedProposal.field_path}</dd>
              </div>
              <div>
                <dt className="text-xs font-semibold uppercase tracking-wide text-slate-500">Product identity</dt>
                <dd className="mt-1 text-sm text-slate-800">
                  {selectedProposal.product_key || '—'} • row {selectedProposal.row_number ?? '—'}
                </dd>
              </div>
              <div>
                <dt className="text-xs font-semibold uppercase tracking-wide text-slate-500">Proposal version</dt>
                <dd className="mt-1 text-sm font-semibold text-slate-800">v{selectedProposal.proposal_version}</dd>
              </div>
              <div>
                <dt className="text-xs font-semibold uppercase tracking-wide text-slate-500">Reviewer ID</dt>
                <dd className="mt-1 text-sm text-slate-800">{reviewerId.trim() || 'Not entered above'}</dd>
              </div>
            </dl>

            <div>
              <h4 className="mb-2 text-sm font-semibold text-slate-900">Evidence</h4>
              <ProposalEvidenceDetails
                evidence={selectedProposal.evidence}
                sourceUrl={selectedProposal.source_url}
                snapshotId={selectedProposal.snapshot_id}
                evidenceReference={selectedProposal.evidence_reference}
                parserVersion={selectedProposal.parser_version}
              />
            </div>

            {!isPending ? (
              <Notice tone="warning">
                This proposal is no longer pending ({humanizeStatus(selectedProposal.review_status)}). Terminal decisions cannot be changed for this proposal version.
              </Notice>
            ) : null}

            <div>
              <label htmlFor="decision-reason" className="label">
                Reason <span className="font-normal text-slate-500">(required for reject or request changes)</span>
              </label>
              <textarea
                id="decision-reason"
                className="input min-h-[88px]"
                value={reason}
                onChange={(event) => setReason(event.target.value)}
                maxLength={2000}
                disabled={!isPending}
                placeholder="Record the rationale for this decision"
              />
            </div>

            {formError ? (
              <div role="alert" className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">
                {formError}
              </div>
            ) : null}

            <div className="flex flex-wrap gap-2 border-t border-slate-200 pt-4">
              <button
                type="button"
                className="btn btn-success"
                onClick={() => proposeDecision('APPROVE')}
                disabled={!isPending || submitting}
              >
                Approve proposal
              </button>
              <button
                type="button"
                className="btn btn-danger"
                onClick={() => proposeDecision('REJECT')}
                disabled={!isPending || submitting}
              >
                Reject proposal
              </button>
              <button
                type="button"
                className="btn btn-warning"
                onClick={() => proposeDecision('REQUEST_CHANGES')}
                disabled={!isPending || submitting}
              >
                Request changes
              </button>
            </div>
          </div>
        ) : (
          <div className="card">
            <EmptyState
              title="Select a proposal"
              description="Choose a proposal from the list to inspect its evidence and record a decision."
            />
          </div>
        )}
      </div>

      <ConfirmDialog
        open={Boolean(pendingDecision)}
        title={dialogCopy?.title ?? 'Confirm decision'}
        confirmLabel={dialogCopy?.confirm ?? 'Confirm'}
        tone={dialogCopy?.tone ?? 'primary'}
        busy={submitting}
        onConfirm={confirmDecision}
        onCancel={() => {
          if (!submitting) setPendingDecision(null);
        }}
      >
        {pendingDecision && selectedProposal ? (
          <div className="space-y-3">
            <div className="grid gap-2 rounded-lg border border-slate-200 bg-slate-50 p-3">
              <p>
                <span className="font-semibold">Product:</span> {selectedProposal.product_key || '—'}
              </p>
              <p>
                <span className="font-semibold">Field:</span>{' '}
                <span className="font-mono">{selectedProposal.field_path}</span>
              </p>
              <p>
                <span className="font-semibold">Original:</span> {formatValue(selectedProposal.original_value)}
              </p>
              <p>
                <span className="font-semibold">Proposed:</span> {formatValue(selectedProposal.proposed_value)}
              </p>
              <p>
                <span className="font-semibold">Proposal version:</span> v{selectedProposal.proposal_version}
              </p>
              <p>
                <span className="font-semibold">Reviewer ID:</span> {reviewerId.trim()}
              </p>
              <p>
                <span className="font-semibold">Action:</span>{' '}
                {pendingDecision.action === 'APPROVE'
                  ? 'Approve'
                  : pendingDecision.action === 'REJECT'
                    ? 'Reject'
                    : 'Request changes'}
              </p>
              {pendingDecision.reason ? (
                <p className="whitespace-pre-wrap">
                  <span className="font-semibold">Reason:</span> {pendingDecision.reason}
                </p>
              ) : null}
            </div>
            {pendingDecision.action === 'APPROVE' ? (
              <p>
                This records an approval decision only. Export will apply approved corrections to generated copies, not to uploaded entries or production databases.
              </p>
            ) : (
              <p>This records an append-only review decision. The decision cannot be edited or deleted.</p>
            )}
          </div>
        ) : null}
      </ConfirmDialog>
    </section>
  );
}
