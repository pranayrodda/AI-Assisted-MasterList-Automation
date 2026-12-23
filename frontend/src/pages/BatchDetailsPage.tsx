import { useCallback, useEffect, useState } from 'react';
import { Link, useLocation, useParams, useSearchParams } from 'react-router-dom';
import { EmptyState } from '../components/common/EmptyState';
import { ErrorAlert } from '../components/common/ErrorAlert';
import { LoadingSkeleton } from '../components/common/LoadingSkeleton';
import { Notice, PageHeader } from '../components/common/PageHeader';
import { Pagination } from '../components/common/Pagination';
import { StatusBadge, statusTone } from '../components/common/StatusBadge';
import {
  VerificationBreakdownSummary,
  hasVerifiableRows,
  verificationUnavailableExplanation,
} from '../components/common/VerificationBreakdown';
import { errorMessage } from '../services/api';
import { masterlistApi } from '../services/masterlistApi';
import type { BatchDetail, EntryListResponse, UploadResponse, UploadedEntry } from '../types/masterlist';
import { formatDateTime, formatValue, humanizeStatus, safeExternalUrl } from '../utils/format';

const ENTRY_PAGE_SIZE = 20;

interface LocationState {
  uploadResult?: UploadResponse;
}

function EntryOriginalFields({ entry }: { entry: UploadedEntry }) {
  const entries = Object.entries(entry.original_fields ?? {});
  const preview = entries.slice(0, 4);
  return (
    <div className="min-w-[16rem] space-y-1 text-xs">
      {preview.map(([key, value]) => (
        <p key={key} className="break-words">
          <span className="font-semibold text-slate-600">{key}:</span>{' '}
          <span className="text-slate-700">{formatValue(value)}</span>
        </p>
      ))}
      {entries.length > preview.length ? (
        <details className="mt-1">
          <summary className="cursor-pointer text-blue-700">
            View all {entries.length} original fields
          </summary>
          <pre className="mt-2 max-h-64 max-w-md overflow-auto rounded bg-slate-50 p-2 text-[11px] text-slate-700">
            {JSON.stringify(entry.original_fields, null, 2)}
          </pre>
        </details>
      ) : null}
    </div>
  );
}

export function BatchDetailsPage() {
  const { batchId = '' } = useParams();
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const uploadResult = (location.state as LocationState | null)?.uploadResult;

  const parsedPage = Number(searchParams.get('page') ?? '1');
  const page = Number.isInteger(parsedPage) && parsedPage > 0 ? parsedPage : 1;
  const [batch, setBatch] = useState<BatchDetail | null>(null);
  const [entries, setEntries] = useState<EntryListResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!batchId) return;
    setLoading(true);
    setError(null);
    try {
      const [batchResult, entriesResult] = await Promise.all([
        masterlistApi.getBatch(batchId),
        masterlistApi.listEntries(batchId, {
          limit: ENTRY_PAGE_SIZE,
          offset: (page - 1) * ENTRY_PAGE_SIZE,
        }),
      ]);
      setBatch(batchResult);
      setEntries(entriesResult);
    } catch (err) {
      setError(errorMessage(err));
      setBatch(null);
      setEntries(null);
    } finally {
      setLoading(false);
    }
  }, [batchId, page]);

  useEffect(() => {
    void load();
  }, [load]);

  const changePage = (nextPage: number) => {
    const next = new URLSearchParams(searchParams);
    if (nextPage <= 1) next.delete('page');
    else next.set('page', String(nextPage));
    setSearchParams(next);
  };

  const breakdown = batch?.verification_breakdown;
  const canStartVerification = hasVerifiableRows(breakdown);
  const unavailableExplanation =
    breakdown && !canStartVerification
      ? verificationUnavailableExplanation(breakdown)
      : null;

  return (
    <div>
      <PageHeader
        eyebrow="Batch details"
        title={batch?.filename ?? 'MasterList batch'}
        description={batch ? `Batch ID: ${batch.batch_id}` : `Batch ID: ${batchId}`}
        actions={
          <>
            <Link to="/batches" className="btn">
              Back to batches
            </Link>
            {canStartVerification ? (
              <Link to={`/batches/${batchId}/verify`} className="btn btn-primary">
                Start source verification
              </Link>
            ) : (
              <button
                type="button"
                className="btn btn-primary"
                disabled
                title={unavailableExplanation ?? undefined}
              >
                Start source verification
              </button>
            )}
          </>
        }
      />

      {unavailableExplanation ? (
        <div className="mb-4">
          <Notice tone="warning">{unavailableExplanation}</Notice>
        </div>
      ) : null}

      {uploadResult ? (
        <div className="mb-4">
          <Notice tone="success">
            <p className="font-semibold">Upload status: {humanizeStatus(uploadResult.processing_status)}</p>
            <p className="mt-1 break-all">
              Batch ID: <span className="font-mono">{uploadResult.batch_id}</span> • List type:{' '}
              {uploadResult.list_type || 'Unknown'} • Records: {uploadResult.row_count}
            </p>
            {uploadResult.validation_errors?.length ? (
              <p className="mt-1">Validation errors: {uploadResult.validation_errors.join(', ')}</p>
            ) : null}
          </Notice>
        </div>
      ) : null}

      {loading ? (
        <div className="card">
          <LoadingSkeleton rows={5} label="Loading batch details" />
        </div>
      ) : error ? (
        <ErrorAlert message={error} onRetry={load} />
      ) : batch ? (
        <div className="space-y-6">
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <div className="card card-body">
              <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">Processing status</p>
              <div className="mt-2">
                <StatusBadge tone={statusTone(batch.processing_status)}>
                  {humanizeStatus(batch.processing_status)}
                </StatusBadge>
              </div>
              {batch.failure_reason ? (
                <p className="mt-2 text-xs text-red-600">{humanizeStatus(batch.failure_reason)}</p>
              ) : null}
            </div>
            <div className="card card-body">
              <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">List type</p>
              <p className="mt-2 text-lg font-semibold text-slate-900">{batch.list_type || 'Unknown'}</p>
            </div>
            <div className="card card-body">
              <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">Total entries</p>
              <p className="mt-2 text-lg font-semibold text-slate-900">{batch.total_entries}</p>
            </div>
            <div className="card card-body">
              <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">Uploaded</p>
              <p className="mt-2 text-sm font-medium text-slate-900">{formatDateTime(batch.upload_timestamp)}</p>
            </div>
          </div>

          <section className="card card-body">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <h2 className="text-base font-semibold text-slate-900">Verification breakdown</h2>
                <p className="text-xs text-slate-500">
                  Per-entry readiness for this batch, with reasons rows cannot be verified yet.
                </p>
              </div>
              <div className="flex flex-wrap gap-2">
                <Link to={`/batches/${batchId}/proposals`} className="btn btn-sm">
                  View correction proposals
                </Link>
                <Link to={`/batches/${batchId}/review`} className="btn btn-sm">
                  SME review
                </Link>
                <Link to={`/batches/${batchId}/audit`} className="btn btn-sm">
                  View review history
                </Link>
                <Link to={`/batches/${batchId}/export`} className="btn btn-sm btn-primary">
                  Export approved MasterList
                </Link>
              </div>
            </div>
            {breakdown ? (
              <div className="mt-4">
                <VerificationBreakdownSummary breakdown={breakdown} />
              </div>
            ) : (
              <p className="mt-4 text-sm text-slate-500">No verification breakdown recorded.</p>
            )}
          </section>

          <section className="card overflow-hidden" aria-labelledby="entries-heading">
            <div className="border-b border-slate-200 px-5 py-4">
              <h2 id="entries-heading" className="text-base font-semibold text-slate-900">
                Uploaded entries
              </h2>
              <p className="text-xs text-slate-500">
                Original uploaded values. Export applies approved corrections only to generated copies.
              </p>
            </div>
            {!entries || entries.entries.length === 0 ? (
              <EmptyState
                title="No entries to display"
                description="This batch has no persisted entries, or they are unavailable while processing."
              />
            ) : (
              <>
                <div className="table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Row</th>
                        <th>Product</th>
                        <th>Verification</th>
                        <th>Original values</th>
                        <th>Source URL</th>
                      </tr>
                    </thead>
                    <tbody>
                      {entries.entries.map((entry) => {
                        const sourceUrl = safeExternalUrl(entry.source_url);
                        return (
                          <tr key={`${entry.batch_id}-${entry.row_number}`}>
                            <td className="whitespace-nowrap font-mono text-xs">{entry.row_number}</td>
                            <td>
                              <p className="font-medium text-slate-900">{entry.product_key || '—'}</p>
                              <p className="text-xs text-slate-500">{entry.list_type}</p>
                            </td>
                            <td>
                              <StatusBadge tone={statusTone(entry.verification_status)}>
                                {humanizeStatus(entry.verification_status)}
                              </StatusBadge>
                            </td>
                            <td>
                              <EntryOriginalFields entry={entry} />
                            </td>
                            <td className="max-w-xs">
                              {sourceUrl ? (
                                <a
                                  href={sourceUrl}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="break-all text-xs font-medium text-blue-700 underline hover:text-blue-800"
                                >
                                  {entry.source_url}
                                </a>
                              ) : (
                                <span className="text-xs text-slate-500">{entry.source_url || '—'}</span>
                              )}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
                <Pagination
                  page={page}
                  pageSize={ENTRY_PAGE_SIZE}
                  total={entries.total}
                  onPageChange={changePage}
                />
              </>
            )}
          </section>
        </div>
      ) : null}
    </div>
  );
}
