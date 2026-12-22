import { useCallback, useEffect, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { EmptyState } from '../components/common/EmptyState';
import { ErrorAlert } from '../components/common/ErrorAlert';
import { LoadingSkeleton } from '../components/common/LoadingSkeleton';
import { Notice, PageHeader } from '../components/common/PageHeader';
import { Pagination } from '../components/common/Pagination';
import {
  StatusBadge,
  comparisonLabel,
  comparisonTone,
  statusTone,
} from '../components/common/StatusBadge';
import { ProposalEvidenceDetails } from '../components/proposals/ProposalEvidenceDetails';
import { ProposalHistoryDialog } from '../components/proposals/ProposalHistoryDialog';
import { errorMessage } from '../services/api';
import { masterlistApi } from '../services/masterlistApi';
import type { Proposal, ProposalListResponse } from '../types/masterlist';
import { formatValue, humanizeStatus, safeExternalUrl, truncate } from '../utils/format';

const PAGE_SIZE = 10;

const COMPARISON_OPTIONS = [
  'VERIFIED',
  'FORMAT_DIFFERENCE',
  'PROPOSED_CHANGE',
  'CANNOT_VERIFY',
  'IDENTITY_MISMATCH',
];

const REVIEW_OPTIONS = ['pending', 'approved', 'rejected', 'needs_changes'];

export function ProposalsPage() {
  const { batchId = '' } = useParams();
  const [searchParams, setSearchParams] = useSearchParams();
  const parsedPage = Number(searchParams.get('page') ?? '1');
  const page = Number.isInteger(parsedPage) && parsedPage > 0 ? parsedPage : 1;
  const comparisonStatus = searchParams.get('comparison_status') ?? '';
  const reviewStatus = searchParams.get('review_status') ?? '';

  const [data, setData] = useState<ProposalListResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [historyProposalId, setHistoryProposalId] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!batchId) return;
    setLoading(true);
    setError(null);
    try {
      setData(
        await masterlistApi.listProposals(batchId, {
          limit: PAGE_SIZE,
          offset: (page - 1) * PAGE_SIZE,
          comparison_status: comparisonStatus || undefined,
          review_status: reviewStatus || undefined,
        }),
      );
    } catch (err) {
      setError(errorMessage(err));
      setData(null);
    } finally {
      setLoading(false);
    }
  }, [batchId, page, comparisonStatus, reviewStatus]);

  useEffect(() => {
    void load();
  }, [load]);

  const updateParams = (updates: Record<string, string | null>) => {
    const next = new URLSearchParams(searchParams);
    for (const [key, value] of Object.entries(updates)) {
      if (!value) next.delete(key);
      else next.set(key, value);
    }
    setSearchParams(next);
  };

  const changePage = (nextPage: number) => {
    updateParams({ page: nextPage <= 1 ? null : String(nextPage) });
  };

  const toggleExpanded = (proposalId: string) => {
    setExpanded((current) => {
      const next = new Set(current);
      if (next.has(proposalId)) next.delete(proposalId);
      else next.add(proposalId);
      return next;
    });
  };

  return (
    <div>
      <PageHeader
        eyebrow="Step 3"
        title="Correction proposals"
        description={`Evidence-backed suggestions for batch ${batchId}. Proposals are not approved corrections until an SME records an approval decision.`}
        actions={
          <>
            <Link to={`/batches/${batchId}`} className="btn">
              Back to batch
            </Link>
            <Link to={`/batches/${batchId}/review`} className="btn btn-primary">
              Open SME review
            </Link>
          </>
        }
      />

      <div className="mb-4">
        <Notice tone="info">
          Comparison statuses distinguish verified matches, formatting differences, proposed changes, unverifiable values, and identity mismatches. Only SME-approved proposals can be applied by export.
        </Notice>
      </div>

      <div className="card overflow-hidden">
        <div className="flex flex-wrap items-end gap-4 border-b border-slate-200 px-4 py-4">
          <div>
            <label htmlFor="review-status-filter" className="label">
              Review status
            </label>
            <select
              id="review-status-filter"
              className="input w-48"
              value={reviewStatus}
              onChange={(event) => updateParams({ review_status: event.target.value || null, page: null })}
            >
              <option value="">All review statuses</option>
              {REVIEW_OPTIONS.map((status) => (
                <option key={status} value={status}>
                  {humanizeStatus(status)}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="comparison-status-filter" className="label">
              Comparison status
            </label>
            <select
              id="comparison-status-filter"
              className="input w-56"
              value={comparisonStatus}
              onChange={(event) => updateParams({ comparison_status: event.target.value || null, page: null })}
            >
              <option value="">All comparison statuses</option>
              {COMPARISON_OPTIONS.map((status) => (
                <option key={status} value={status}>
                  {comparisonLabel(status)}
                </option>
              ))}
            </select>
          </div>
          {reviewStatus || comparisonStatus ? (
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => updateParams({ review_status: null, comparison_status: null, page: null })}
            >
              Clear filters
            </button>
          ) : null}
        </div>

        {loading ? (
          <LoadingSkeleton rows={5} label="Loading proposals" />
        ) : error ? (
          <div className="p-4">
            <ErrorAlert message={error} onRetry={load} />
          </div>
        ) : !data || data.proposals.length === 0 ? (
          <EmptyState
            title="No proposals found"
            description={
              reviewStatus || comparisonStatus
                ? 'No proposals match the selected filters.'
                : 'Run specification analysis after source fetching to create proposals for this batch.'
            }
            action={
              <Link to={`/batches/${batchId}/verify`} className="btn btn-primary">
                Go to verification
              </Link>
            }
          />
        ) : (
          <>
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Product identifier</th>
                    <th>Field</th>
                    <th>Original value</th>
                    <th>Proposed value</th>
                    <th>Comparison status</th>
                    <th>Review status</th>
                    <th>Evidence snippet</th>
                    <th>Source URL</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {data.proposals.map((proposal: Proposal) => {
                    const isExpanded = expanded.has(proposal.proposal_id);
                    const supportingText =
                      typeof proposal.evidence?.supporting_text === 'string'
                        ? proposal.evidence.supporting_text
                        : '';
                    const sourceUrl = safeExternalUrl(proposal.source_url);
                    return (
                      <ProposalRows
                        key={proposal.proposal_id}
                        proposal={proposal}
                        isExpanded={isExpanded}
                        supportingText={supportingText}
                        sourceUrl={sourceUrl}
                        onToggle={() => toggleExpanded(proposal.proposal_id)}
                        onHistory={() => setHistoryProposalId(proposal.proposal_id)}
                        batchId={batchId}
                      />
                    );
                  })}
                </tbody>
              </table>
            </div>
            <Pagination
              page={page}
              pageSize={PAGE_SIZE}
              total={data.total}
              onPageChange={changePage}
            />
          </>
        )}
      </div>

      <ProposalHistoryDialog
        proposalId={historyProposalId}
        onClose={() => setHistoryProposalId(null)}
      />
    </div>
  );
}

function ProposalRows({
  proposal,
  isExpanded,
  supportingText,
  sourceUrl,
  onToggle,
  onHistory,
  batchId,
}: {
  proposal: Proposal;
  isExpanded: boolean;
  supportingText: string;
  sourceUrl: string | null;
  onToggle: () => void;
  onHistory: () => void;
  batchId: string;
}) {
  return (
    <>
      <tr>
        <td>
          <p className="font-medium text-slate-900">{proposal.product_key || '—'}</p>
          <p className="text-xs text-slate-500">Row {proposal.row_number ?? '—'}</p>
        </td>
        <td>
          <p className="font-mono text-xs font-semibold text-slate-800">{proposal.field_path}</p>
          {proposal.source_field ? (
            <p className="mt-1 text-xs text-slate-500">{proposal.source_field}</p>
          ) : null}
        </td>
        <td className="max-w-[12rem] break-words">{formatValue(proposal.original_value)}</td>
        <td className="max-w-[12rem] break-words font-medium text-slate-900">
          {formatValue(proposal.proposed_value)}
        </td>
        <td>
          <StatusBadge tone={comparisonTone(proposal.comparison_status)}>
            {comparisonLabel(proposal.comparison_status)}
          </StatusBadge>
          <p className="mt-1 font-mono text-[10px] text-slate-500">{proposal.comparison_status}</p>
        </td>
        <td>
          <StatusBadge tone={statusTone(proposal.review_status)}>
            {humanizeStatus(proposal.review_status)}
          </StatusBadge>
          <p className="mt-1 text-xs text-slate-500">v{proposal.proposal_version}</p>
        </td>
        <td className="max-w-[14rem]">
          {supportingText ? (
            <p className="whitespace-pre-wrap break-words text-xs text-slate-600" title={supportingText}>
              {truncate(supportingText, 90)}
            </p>
          ) : (
            <span className="text-xs text-slate-400">No evidence text</span>
          )}
        </td>
        <td className="max-w-[12rem]">
          {sourceUrl ? (
            <a
              href={sourceUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="break-all text-xs font-medium text-blue-700 underline hover:text-blue-800"
            >
              Official source
            </a>
          ) : (
            <span className="text-xs text-slate-400">—</span>
          )}
          <p className="mt-1 break-all font-mono text-[10px] text-slate-500">
            {proposal.snapshot_id ? `Snapshot ${proposal.snapshot_id}` : 'No snapshot reference'}
          </p>
        </td>
        <td>
          <div className="flex flex-col gap-1">
            <button type="button" className="btn btn-sm" onClick={onToggle} aria-expanded={isExpanded}>
              {isExpanded ? 'Hide evidence' : 'View evidence'}
            </button>
            <button type="button" className="btn btn-sm" onClick={onHistory}>
              View review history
            </button>
            <Link
              to={`/batches/${batchId}/review?proposal_id=${encodeURIComponent(proposal.proposal_id)}`}
              className="btn btn-sm btn-primary"
            >
              Review
            </Link>
          </div>
        </td>
      </tr>
      {isExpanded ? (
        <tr>
          <td colSpan={9} className="bg-slate-50">
            <ProposalEvidenceDetails
              evidence={proposal.evidence}
              sourceUrl={proposal.source_url}
              snapshotId={proposal.snapshot_id}
              evidenceReference={proposal.evidence_reference}
              parserVersion={proposal.parser_version}
            />
          </td>
        </tr>
      ) : null}
    </>
  );
}
