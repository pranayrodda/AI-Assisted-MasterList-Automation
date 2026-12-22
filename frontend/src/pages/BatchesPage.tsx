import { useCallback, useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { EmptyState } from '../components/common/EmptyState';
import { ErrorAlert } from '../components/common/ErrorAlert';
import { LoadingSkeleton } from '../components/common/LoadingSkeleton';
import { PageHeader } from '../components/common/PageHeader';
import { Pagination } from '../components/common/Pagination';
import { StatusBadge, statusTone } from '../components/common/StatusBadge';
import { errorMessage } from '../services/api';
import { masterlistApi } from '../services/masterlistApi';
import type { BatchListResponse } from '../types/masterlist';
import { formatDateTime, humanizeStatus } from '../utils/format';

const PAGE_SIZE = 10;

export function BatchesPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const parsedPage = Number(searchParams.get('page') ?? '1');
  const page = Number.isInteger(parsedPage) && parsedPage > 0 ? parsedPage : 1;
  const [data, setData] = useState<BatchListResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setData(await masterlistApi.listBatches(PAGE_SIZE, (page - 1) * PAGE_SIZE));
    } catch (err) {
      setError(errorMessage(err));
      setData(null);
    } finally {
      setLoading(false);
    }
  }, [page]);

  useEffect(() => {
    void load();
  }, [load]);

  const changePage = (nextPage: number) => {
    const next = new URLSearchParams(searchParams);
    if (nextPage <= 1) next.delete('page');
    else next.set('page', String(nextPage));
    setSearchParams(next);
  };

  return (
    <div>
      <PageHeader
        eyebrow="MasterLists"
        title="Batch history"
        description="Every uploaded MasterList batch stored in the local POC database, newest first."
        actions={
          <Link to="/upload" className="btn btn-primary">
            Upload MasterList
          </Link>
        }
      />

      <div className="card overflow-hidden">
        {loading ? (
          <LoadingSkeleton rows={5} label="Loading batches" />
        ) : error ? (
          <div className="p-4">
            <ErrorAlert message={error} onRetry={load} />
          </div>
        ) : !data || data.batches.length === 0 ? (
          <EmptyState
            title="No upload batches"
            description="Upload an XLSX or JSON MasterList to create the first batch."
            action={
              <Link to="/upload" className="btn btn-primary">
                Upload MasterList
              </Link>
            }
          />
        ) : (
          <>
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Batch ID</th>
                    <th>Filename</th>
                    <th>List type</th>
                    <th>Records</th>
                    <th>Processing status</th>
                    <th>Upload timestamp</th>
                    <th>
                      <span className="sr-only">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {data.batches.map((batch) => (
                    <tr key={batch.batch_id}>
                      <td>
                        <span className="font-mono text-xs text-slate-600" title={batch.batch_id}>
                          {batch.batch_id.slice(0, 8)}…
                        </span>
                      </td>
                      <td className="max-w-xs">
                        <p className="truncate font-medium text-slate-900" title={batch.filename}>
                          {batch.filename}
                        </p>
                        {batch.failure_reason ? (
                          <p className="mt-1 text-xs text-red-600">{humanizeStatus(batch.failure_reason)}</p>
                        ) : null}
                      </td>
                      <td>{batch.list_type || 'Unknown'}</td>
                      <td>{batch.row_count}</td>
                      <td>
                        <StatusBadge tone={statusTone(batch.processing_status)}>
                          {humanizeStatus(batch.processing_status)}
                        </StatusBadge>
                      </td>
                      <td className="whitespace-nowrap">{formatDateTime(batch.upload_timestamp)}</td>
                      <td>
                        <Link
                          to={`/batches/${batch.batch_id}`}
                          className="btn btn-sm"
                          aria-label={`View details for batch ${batch.filename}`}
                        >
                          View details
                        </Link>
                      </td>
                    </tr>
                  ))}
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
    </div>
  );
}
