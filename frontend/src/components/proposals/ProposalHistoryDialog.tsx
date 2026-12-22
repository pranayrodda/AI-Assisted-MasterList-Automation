import { useEffect, useState } from 'react';
import { errorMessage } from '../../services/api';
import { masterlistApi } from '../../services/masterlistApi';
import type { ProposalHistoryResponse } from '../../types/masterlist';
import { LoadingSkeleton } from '../common/LoadingSkeleton';
import { ErrorAlert } from '../common/ErrorAlert';
import { EmptyState } from '../common/EmptyState';
import { ProposalHistoryContent } from './ProposalEvidenceDetails';

export function ProposalHistoryDialog({
  proposalId,
  onClose,
}: {
  proposalId: string | null;
  onClose: () => void;
}) {
  const [history, setHistory] = useState<ProposalHistoryResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!proposalId) {
      setHistory(null);
      setError(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    setHistory(null);
    masterlistApi
      .getProposalHistory(proposalId)
      .then((result) => {
        if (!cancelled) setHistory(result);
      })
      .catch((err) => {
        if (!cancelled) setError(errorMessage(err));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [proposalId]);

  useEffect(() => {
    if (!proposalId) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [proposalId, onClose]);

  if (!proposalId) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Proposal review history"
        className="max-h-[90vh] w-full max-w-5xl overflow-auto rounded-xl bg-white p-5 shadow-xl"
      >
        <div className="mb-4 flex items-start justify-between gap-3">
          <div>
            <h2 className="text-lg font-semibold text-slate-900">Proposal review history</h2>
            <p className="break-all font-mono text-xs text-slate-500">{proposalId}</p>
          </div>
          <button type="button" className="btn btn-sm" onClick={onClose}>
            Close
          </button>
        </div>
        {loading ? (
          <LoadingSkeleton rows={3} label="Loading proposal history" />
        ) : error ? (
          <ErrorAlert message={error} />
        ) : history && history.decisions.length > 0 ? (
          <ProposalHistoryContent history={history} />
        ) : (
          <EmptyState
            title="No decisions recorded"
            description="This proposal has not been reviewed yet."
          />
        )}
      </div>
    </div>
  );
}
