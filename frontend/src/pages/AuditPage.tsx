import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { DecisionTable } from '../components/audit/DecisionTable';
import { EmptyState } from '../components/common/EmptyState';
import { ErrorAlert } from '../components/common/ErrorAlert';
import { LoadingSkeleton } from '../components/common/LoadingSkeleton';
import { Notice, PageHeader } from '../components/common/PageHeader';
import { Pagination } from '../components/common/Pagination';
import { ProposalHistoryContent } from '../components/proposals/ProposalEvidenceDetails';
import { errorMessage } from '../services/api';
import { masterlistApi } from '../services/masterlistApi';
import type { BatchDecisionListResponse, ProposalHistoryResponse } from '../types/masterlist';

const PAGE_SIZE = 10;
const ACTIONS = ['APPROVE', 'REJECT', 'REQUEST_CHANGES'];

export function AuditPage() {
  const { batchId = '' } = useParams();
  const [searchParams, setSearchParams] = useSearchParams();
  const [tab, setTab] = useState<'batch' | 'proposal'>(
    searchParams.get('proposal_id') ? 'proposal' : 'batch',
  );

  const parsedPage = Number(searchParams.get('page') ?? '1');
  const page = Number.isInteger(parsedPage) && parsedPage > 0 ? parsedPage : 1;
  const actionFilter = searchParams.get('action') ?? '';

  const [decisionData, setDecisionData] = useState<BatchDecisionListResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [proposalIdInput, setProposalIdInput] = useState(searchParams.get('proposal_id') ?? '');
  const [history, setHistory] = useState<ProposalHistoryResponse | null>(null);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState<string | null>(null);

  const loadDecisions = useCallback(async () => {
    if (!batchId) return;
    setLoading(true);
    setError(null);
    try {
      setDecisionData(
        await masterlistApi.listBatchDecisions(batchId, {
          action: actionFilter || undefined,
          limit: PAGE_SIZE,
          offset: (page - 1) * PAGE_SIZE,
        }),
      );
    } catch (err) {
      setError(errorMessage(err));
      setDecisionData(null);
    } finally {
      setLoading(false);
    }
  }, [batchId, actionFilter, page]);

  useEffect(() => {
    void loadDecisions();
  }, [loadDecisions]);

  const loadHistory = useCallback(async (proposalId: string) => {
    const trimmed = proposalId.trim();
    if (!trimmed) {
      setHistoryError('Enter a proposal ID to view its decision history.');
      setHistory(null);
      return;
    }
    setHistoryLoading(true);
    setHistoryError(null);
    try {
      setHistory(await masterlistApi.getProposalHistory(trimmed));
    } catch (err) {
      setHistoryError(errorMessage(err));
      setHistory(null);
    } finally {
      setHistoryLoading(false);
    }
  }, []);

  useEffect(() => {
    const initial = searchParams.get('proposal_id');
    if (initial && tab === 'proposal') {
      void loadHistory(initial);
    }
    // Only run for the initial query value.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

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

  const submitHistory = (event: FormEvent) => {
    event.preventDefault();
    updateParams({ proposal_id: proposalIdInput.trim() || null });
    void loadHistory(proposalIdInput);
  };

  return (
    <div>
      <PageHeader
        eyebrow="Audit"
        title="Audit history"
        description={`Append-only review decisions for batch ${batchId}. Audit records are read-only in this UI and cannot be edited or deleted.`}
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
          Decision history is chronological and append-only. Reviewer IDs are request-supplied and unauthenticated in this POC.
        </Notice>
      </div>

      <div className="mb-4 flex gap-2 border-b border-slate-200" role="tablist" aria-label="Audit views">
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'batch'}
          className={`border-b-2 px-4 py-2 text-sm font-medium ${
            tab === 'batch'
              ? 'border-blue-600 text-blue-700'
              : 'border-transparent text-slate-500 hover:text-slate-700'
          }`}
          onClick={() => setTab('batch')}
        >
          Batch decisions
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'proposal'}
          className={`border-b-2 px-4 py-2 text-sm font-medium ${
            tab === 'proposal'
              ? 'border-blue-600 text-blue-700'
              : 'border-transparent text-slate-500 hover:text-slate-700'
          }`}
          onClick={() => setTab('proposal')}
        >
          Proposal history
        </button>
      </div>

      {tab === 'batch' ? (
        <div className="card overflow-hidden">
          <div className="flex flex-wrap items-end justify-between gap-4 border-b border-slate-200 px-4 py-4">
            <div>
              <label htmlFor="audit-action-filter" className="label">
                Action filter
              </label>
              <select
                id="audit-action-filter"
                className="input w-56"
                value={actionFilter}
                onChange={(event) =>
                  updateParams({ action: event.target.value || null, page: null })
                }
              >
                <option value="">All actions</option>
                {ACTIONS.map((action) => (
                  <option key={action} value={action}>
                    {action.replace('_', ' ')}
                  </option>
                ))}
              </select>
            </div>
            <p className="text-xs text-slate-500">Chronological order (oldest first), read-only</p>
          </div>

          {loading ? (
            <LoadingSkeleton rows={4} label="Loading audit history" />
          ) : error ? (
            <div className="p-4">
              <ErrorAlert message={error} onRetry={loadDecisions} />
            </div>
          ) : !decisionData || decisionData.decisions.length === 0 ? (
            <EmptyState
              title="No decisions recorded"
              description={
                actionFilter
                  ? 'No decisions match the selected action filter.'
                  : 'Review decisions for this batch will appear here.'
              }
            />
          ) : (
            <>
              <DecisionTable decisions={decisionData.decisions} />
              <Pagination
                page={page}
                pageSize={PAGE_SIZE}
                total={decisionData.total}
                onPageChange={changePage}
              />
            </>
          )}
        </div>
      ) : (
        <div className="space-y-4">
          <form onSubmit={submitHistory} className="card card-body flex flex-wrap items-end gap-3">
            <div className="min-w-[18rem] flex-1">
              <label htmlFor="audit-proposal-id" className="label">
                Proposal ID
              </label>
              <input
                id="audit-proposal-id"
                className="input font-mono text-xs"
                value={proposalIdInput}
                onChange={(event) => setProposalIdInput(event.target.value)}
                placeholder="Enter a proposal UUID"
              />
            </div>
            <button type="submit" className="btn btn-primary" disabled={historyLoading}>
              {historyLoading ? 'Loading…' : 'Load proposal history'}
            </button>
          </form>

          {historyError ? <ErrorAlert message={historyError} /> : null}

          {historyLoading ? (
            <div className="card">
              <LoadingSkeleton rows={3} label="Loading proposal history" />
            </div>
          ) : history ? (
            <div className="card card-body">
              <ProposalHistoryContent history={history} />
            </div>
          ) : (
            <div className="card">
              <EmptyState
                title="No proposal history loaded"
                description="Enter a proposal ID or open review history from the proposals page."
              />
            </div>
          )}
        </div>
      )}
    </div>
  );
}
