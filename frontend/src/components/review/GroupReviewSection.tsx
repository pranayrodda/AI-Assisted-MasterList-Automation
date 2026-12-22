import { useCallback, useEffect, useState } from 'react';
import { useReviewer } from '../../hooks/ReviewerContext';
import { errorMessage, getErrorStatus } from '../../services/api';
import { masterlistApi } from '../../services/masterlistApi';
import type { ReviewAction, ReviewGroup } from '../../types/masterlist';
import { formatValue, generateRequestId, humanizeStatus } from '../../utils/format';
import { ConfirmDialog } from '../common/ConfirmDialog';
import { EmptyState } from '../common/EmptyState';
import { ErrorAlert } from '../common/ErrorAlert';
import { LoadingSkeleton } from '../common/LoadingSkeleton';
import { Notice } from '../common/PageHeader';
import { Pagination } from '../common/Pagination';
import {
  StatusBadge,
  comparisonLabel,
  comparisonTone,
  statusTone,
} from '../common/StatusBadge';
import { ProposalEvidenceDetails } from '../proposals/ProposalEvidenceDetails';

interface PendingGroupDecision {
  group: ReviewGroup;
  action: ReviewAction;
  reason: string;
  requestId: string;
  expectedProposalVersion?: number;
}

const GROUP_PAGE_SIZE = 10;

const GROUP_DIALOG_COPY: Record<ReviewAction, { title: string; confirm: string; tone: 'success' | 'danger' | 'warning' }> = {
  APPROVE: { title: 'Confirm group approval', confirm: 'Confirm group approval', tone: 'success' },
  REJECT: { title: 'Confirm group rejection', confirm: 'Confirm group rejection', tone: 'danger' },
  REQUEST_CHANGES: { title: 'Confirm group request for changes', confirm: 'Confirm group request changes', tone: 'warning' },
};

function expectedVersionFor(group: ReviewGroup): number | undefined {
  const values = Object.values(group.proposal_versions ?? {});
  if (values.length === 0) return undefined;
  const first = values[0];
  if (!Number.isInteger(first) || first < 1) return undefined;
  return values.every((value) => value === first) ? first : undefined;
}

export function GroupReviewSection({
  batchId,
  onDecisionCommitted,
}: {
  batchId: string;
  onDecisionCommitted?: () => void;
}) {
  const { reviewerId } = useReviewer();
  const [statusFilter, setStatusFilter] = useState('pending');
  const [page, setPage] = useState(1);
  const [groups, setGroups] = useState<ReviewGroup[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [reasons, setReasons] = useState<Record<string, string>>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);
  const [pendingDecision, setPendingDecision] = useState<PendingGroupDecision | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const loadGroups = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const result = await masterlistApi.listReviewGroups({
        batch_id: batchId,
        status: statusFilter || undefined,
        limit: GROUP_PAGE_SIZE,
        offset: (page - 1) * GROUP_PAGE_SIZE,
      });
      setGroups(result.groups);
      setTotal(result.total);
    } catch (err) {
      setLoadError(errorMessage(err));
      setGroups([]);
      setTotal(0);
    } finally {
      setLoading(false);
    }
  }, [batchId, statusFilter, page]);

  useEffect(() => {
    void loadGroups();
  }, [loadGroups]);

  const proposeGroupDecision = (group: ReviewGroup, action: ReviewAction) => {
    setFormError(null);
    setActionError(null);
    setSuccessMessage(null);
    if (group.group_status !== 'pending') {
      setFormError('Only pending groups can receive a decision.');
      return;
    }
    if (!reviewerId.trim()) {
      setFormError('Reviewer ID is required before recording a group decision.');
      return;
    }
    const groupReason = (reasons[group.group_id] ?? '').trim();
    if ((action === 'REJECT' || action === 'REQUEST_CHANGES') && !groupReason) {
      setFormError('A reason is required when rejecting or requesting changes for a group.');
      return;
    }
    setPendingDecision({
      group,
      action,
      reason: groupReason,
      requestId: generateRequestId(),
      expectedProposalVersion: expectedVersionFor(group),
    });
  };

  const confirmDecision = async () => {
    if (!pendingDecision || submitting) return;
    const { group, action, reason, requestId, expectedProposalVersion } = pendingDecision;
    setSubmitting(true);
    setActionError(null);
    setSuccessMessage(null);
    try {
      const result = await masterlistApi.decideReviewGroup(group.group_id, {
        action,
        reviewer_id: reviewerId.trim(),
        reason: reason || null,
        request_id: requestId,
        ...(expectedProposalVersion !== undefined
          ? { expected_proposal_version: expectedProposalVersion }
          : {}),
      });
      setPendingDecision(null);
      setReasons((current) => ({ ...current, [group.group_id]: '' }));
      setSuccessMessage(
        `Group decision recorded: ${humanizeStatus(result.group_status)} (${result.affected_proposal_count} affected proposal${result.affected_proposal_count === 1 ? '' : 's'}).`,
      );
      await loadGroups();
      onDecisionCommitted?.();
    } catch (err) {
      setPendingDecision(null);
      const status = getErrorStatus(err);
      if (status === 409 || status === 503) {
        setActionError(
          `${errorMessage(err)} The review groups were refreshed. No partial group approval is shown as successful.`,
        );
        await loadGroups();
        onDecisionCommitted?.();
      } else {
        setActionError(errorMessage(err));
      }
    } finally {
      setSubmitting(false);
    }
  };

  const dialogCopy = pendingDecision ? GROUP_DIALOG_COPY[pendingDecision.action] : null;

  return (
    <section className="space-y-4" aria-labelledby="group-review-heading">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 id="group-review-heading" className="text-xl font-semibold text-slate-900">
            Grouped SME review
          </h2>
          <p className="mt-1 max-w-3xl text-sm text-slate-500">
            Groups are generated by the backend from compatible proposals sharing identity, field, values, and evidence. The frontend never groups records independently.
          </p>
        </div>
        <div>
          <label htmlFor="group-status-filter" className="label">
            Group status
          </label>
          <select
            id="group-status-filter"
            className="input w-52"
            value={statusFilter}
            onChange={(event) => {
              setStatusFilter(event.target.value);
              setPage(1);
              setFormError(null);
              setActionError(null);
              setSuccessMessage(null);
            }}
          >
            <option value="pending">Pending</option>
            <option value="">All group statuses</option>
            <option value="approved">Approved</option>
            <option value="rejected">Rejected</option>
            <option value="needs_changes">Needs changes</option>
            <option value="mixed">Mixed</option>
          </select>
        </div>
      </div>

      {actionError ? (
        <ErrorAlert
          title={
            /partial|rolled back|conflict|out of date|no longer/i.test(actionError)
              ? 'Group decision conflict or partial failure'
              : 'Group decision could not be recorded'
          }
          message={actionError}
        />
      ) : null}
      {successMessage ? <Notice tone="success">{successMessage}</Notice> : null}
      {formError ? (
        <div role="alert" className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">
          {formError}
        </div>
      ) : null}

      {loading ? (
        <div className="card">
          <LoadingSkeleton rows={4} label="Loading review groups" />
        </div>
      ) : loadError ? (
        <ErrorAlert message={loadError} onRetry={loadGroups} />
      ) : groups.length === 0 ? (
        <div className="card">
          <EmptyState
            title="No review groups found"
            description="No backend-generated groups match this status filter."
          />
        </div>
      ) : (
        <>
          <div className="space-y-4">
            {groups.map((group) => {
              const enabled = group.group_status === 'pending';
              const evidence = (group.evidence_summary ?? null) as Record<string, unknown> | null;
              const reasonId = `group-reason-${group.group_id}`;
              return (
                <article key={group.group_id} className="card card-body">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <h3 className="text-base font-semibold text-slate-900">
                        {group.product_key || 'Unknown product'} • {group.field_path}
                      </h3>
                      <p className="break-all font-mono text-xs text-slate-500">
                        Group ID: {group.group_id}
                      </p>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <StatusBadge tone={statusTone(group.group_status)}>
                        {humanizeStatus(group.group_status)}
                      </StatusBadge>
                      <StatusBadge tone={comparisonTone(group.comparison_status)}>
                        {comparisonLabel(group.comparison_status)}
                      </StatusBadge>
                      <StatusBadge tone="blue">
                        {group.affected_proposal_count} affected proposal
                        {group.affected_proposal_count === 1 ? '' : 's'}
                      </StatusBadge>
                      <StatusBadge tone="neutral">
                        {group.affected_record_count} record
                        {group.affected_record_count === 1 ? '' : 's'}
                      </StatusBadge>
                    </div>
                  </div>

                  <dl className="mt-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                    <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                      <dt className="text-xs font-semibold uppercase tracking-wide text-slate-500">Original value</dt>
                      <dd className="mt-1 break-words text-sm font-medium text-slate-900">
                        {formatValue(group.original_value)}
                      </dd>
                    </div>
                    <div className="rounded-lg border border-blue-200 bg-blue-50 p-3">
                      <dt className="text-xs font-semibold uppercase tracking-wide text-blue-700">Proposed value</dt>
                      <dd className="mt-1 break-words text-sm font-semibold text-slate-900">
                        {formatValue(group.proposed_value)}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-xs font-semibold uppercase tracking-wide text-slate-500">Field</dt>
                      <dd className="mt-1 font-mono text-sm text-slate-800">{group.field_path}</dd>
                    </div>
                    <div>
                      <dt className="text-xs font-semibold uppercase tracking-wide text-slate-500">Product identity</dt>
                      <dd className="mt-1 text-sm text-slate-800">{group.product_key || '—'}</dd>
                    </div>
                  </dl>

                  <div className="mt-4">
                    <h4 className="mb-2 text-sm font-semibold text-slate-900">Supporting evidence</h4>
                    <ProposalEvidenceDetails
                      evidence={evidence}
                      sourceUrl={
                        group.evidence_summary?.source_url ??
                        (typeof evidence?.source_url === 'string' ? evidence.source_url : null)
                      }
                      snapshotId={group.evidence_summary?.snapshot_id ?? null}
                      evidenceReference={group.evidence_summary?.evidence_reference ?? null}
                      parserVersion={group.evidence_summary?.parser_version ?? null}
                    />
                  </div>

                  {!enabled ? (
                    <p className="mt-4 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
                      This group is not pending ({humanizeStatus(group.group_status)}); group actions are disabled.
                    </p>
                  ) : null}

                  <div className="mt-4">
                    <label htmlFor={reasonId} className="label">
                      Reason for group {group.group_id}{' '}
                      <span className="font-normal text-slate-500">
                        (required for reject or request changes)
                      </span>
                    </label>
                    <textarea
                      id={reasonId}
                      className="input min-h-[72px]"
                      value={reasons[group.group_id] ?? ''}
                      onChange={(event) =>
                        setReasons((current) => ({
                          ...current,
                          [group.group_id]: event.target.value,
                        }))
                      }
                      maxLength={2000}
                      disabled={!enabled}
                      placeholder="Reason for the group decision"
                    />
                  </div>

                  <div className="mt-4 flex flex-wrap gap-2 border-t border-slate-200 pt-4">
                    <button
                      type="button"
                      className="btn btn-success"
                      onClick={() => proposeGroupDecision(group, 'APPROVE')}
                      disabled={!enabled || submitting}
                    >
                      Approve group
                    </button>
                    <button
                      type="button"
                      className="btn btn-danger"
                      onClick={() => proposeGroupDecision(group, 'REJECT')}
                      disabled={!enabled || submitting}
                    >
                      Reject group
                    </button>
                    <button
                      type="button"
                      className="btn btn-warning"
                      onClick={() => proposeGroupDecision(group, 'REQUEST_CHANGES')}
                      disabled={!enabled || submitting}
                    >
                      Request group changes
                    </button>
                  </div>
                </article>
              );
            })}
          </div>
          <div className="card">
            <Pagination
              page={page}
              pageSize={GROUP_PAGE_SIZE}
              total={total}
              onPageChange={setPage}
            />
          </div>
        </>
      )}

      <ConfirmDialog
        open={Boolean(pendingDecision)}
        title={dialogCopy?.title ?? 'Confirm group decision'}
        confirmLabel={dialogCopy?.confirm ?? 'Confirm'}
        tone={dialogCopy?.tone ?? 'primary'}
        busy={submitting}
        onConfirm={confirmDecision}
        onCancel={() => {
          if (!submitting) setPendingDecision(null);
        }}
      >
        {pendingDecision ? (
          <div className="space-y-3">
            <div className="grid gap-2 rounded-lg border border-slate-200 bg-slate-50 p-3">
              <p>
                <span className="font-semibold">Group:</span>{' '}
                <span className="break-all font-mono text-xs">{pendingDecision.group.group_id}</span>
              </p>
              <p>
                <span className="font-semibold">Product:</span>{' '}
                {pendingDecision.group.product_key || '—'}
              </p>
              <p>
                <span className="font-semibold">Field:</span>{' '}
                <span className="font-mono">{pendingDecision.group.field_path}</span>
              </p>
              <p>
                <span className="font-semibold">Affected proposals:</span>{' '}
                {pendingDecision.group.affected_proposal_count}
              </p>
              <p>
                <span className="font-semibold">Original value:</span>{' '}
                {formatValue(pendingDecision.group.original_value)}
              </p>
              <p>
                <span className="font-semibold">Proposed value:</span>{' '}
                {formatValue(pendingDecision.group.proposed_value)}
              </p>
              <p>
                <span className="font-semibold">Reviewer ID:</span> {reviewerId.trim()}
              </p>
              {pendingDecision.reason ? (
                <p className="whitespace-pre-wrap">
                  <span className="font-semibold">Reason:</span> {pendingDecision.reason}
                </p>
              ) : null}
            </div>
            <p>
              Approving this group records one decision for every affected proposal. If any member cannot be updated, the backend rolls back or returns a conflict; partial group approval is never shown as successful.
            </p>
          </div>
        ) : null}
      </ConfirmDialog>
    </section>
  );
}
