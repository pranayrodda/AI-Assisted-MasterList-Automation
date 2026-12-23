import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { EmptyState } from '../components/common/EmptyState';
import { ErrorAlert } from '../components/common/ErrorAlert';
import { LoadingSkeleton } from '../components/common/LoadingSkeleton';
import { PageHeader } from '../components/common/PageHeader';
import { StatusBadge, statusTone } from '../components/common/StatusBadge';
import { errorMessage } from '../services/api';
import { masterlistApi } from '../services/masterlistApi';
import type { BatchSummary } from '../types/masterlist';
import { formatDateTime, humanizeStatus } from '../utils/format';

export type WorkspaceSection = 'proposals' | 'review' | 'audit' | 'export';

const SECTIONS: Record<
  WorkspaceSection,
  { title: string; description: string; action: string }
> = {
  proposals: {
    title: 'Correction Proposals',
    description:
      'Verification proposals are batch-scoped. Select a batch to inspect its proposals and source evidence.',
    action: 'View proposals',
  },
  review: {
    title: 'SME Review',
    description:
      'SME approval is batch-scoped. Select a batch to review and decide on its correction proposals.',
    action: 'Open SME review',
  },
  audit: {
    title: 'Audit History',
    description:
      'Review decisions are append-only and batch-scoped. Select a batch to view its audit history.',
    action: 'View audit history',
  },
  export: {
    title: 'MasterList Export',
    description:
      'Exports contain only SME-approved corrections and are batch-scoped. Select a batch to create an export.',
    action: 'Open export',
  },
};

export function WorkspacePickerPage({ section }: { section: WorkspaceSection }) {
  const config = SECTIONS[section];
  const [batches, setBatches] = useState<BatchSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await masterlistApi.listBatches(50, 0);
      setBatches(response.batches);
    } catch (err) {
      setBatches([]);
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <div className="mx-auto max-w-5xl">
      <PageHeader
        eyebrow="Reference verification"
        title={config.title}
        description={config.description}
        actions={
          <Link to="/discover" className="btn">
            Discover entries
          </Link>
        }
      />

      <div className="card">
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4">
          <div>
            <h2 className="text-base font-semibold text-slate-900">Select a batch</h2>
            <p className="text-xs text-slate-500">Only batches uploaded for reference verification are listed.</p>
          </div>
          <Link to="/batches" className="text-sm font-medium text-blue-700 hover:text-blue-800">
            Batch history
          </Link>
        </div>

        {error ? (
          <div className="p-4">
            <ErrorAlert message={error} onRetry={load} />
          </div>
        ) : loading ? (
          <LoadingSkeleton rows={3} label="Loading batches" />
        ) : batches.length === 0 ? (
          <EmptyState
            title="No batches yet"
            description="Upload a reference list first, then return to this screen."
            action={
              <Link to="/upload" className="btn btn-primary">
                Upload Reference List
              </Link>
            }
          />
        ) : (
          <ul className="divide-y divide-slate-100">
            {batches.map((batch) => (
              <li key={batch.batch_id} className="flex flex-wrap items-center justify-between gap-3 px-5 py-3">
                <div className="min-w-0">
                  <p className="truncate text-sm font-medium text-slate-900">{batch.filename}</p>
                  <p className="text-xs text-slate-500">
                    {batch.list_type || 'Unknown type'} • {batch.row_count} rows • {formatDateTime(batch.upload_timestamp)}
                  </p>
                </div>
                <div className="flex items-center gap-3">
                  <StatusBadge tone={statusTone(batch.processing_status)}>
                    {humanizeStatus(batch.processing_status)}
                  </StatusBadge>
                  <Link to={`/batches/${batch.batch_id}/${section}`} className="btn btn-sm btn-primary">
                    {config.action}
                  </Link>
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
