import { useCallback, useState, type FormEvent } from 'react';
import { Link, useParams } from 'react-router-dom';
import { EmptyState } from '../components/common/EmptyState';
import { ErrorAlert } from '../components/common/ErrorAlert';
import { LoadingSkeleton } from '../components/common/LoadingSkeleton';
import { Notice, PageHeader } from '../components/common/PageHeader';
import { StatusBadge, statusTone } from '../components/common/StatusBadge';
import { ApiError, errorMessage, getErrorStatus } from '../services/api';
import { masterlistApi } from '../services/masterlistApi';
import type {
  ExportConflictDetail,
  ExportFormat,
  ExportResult,
  Proposal,
} from '../types/masterlist';
import {
  formatDateTime,
  formatValue,
  generateRequestId,
  humanizeStatus,
  triggerBlobDownload,
} from '../utils/format';

function isExportConflictDetail(value: unknown): value is ExportConflictDetail {
  if (!value || typeof value !== 'object') return false;
  const record = value as Record<string, unknown>;
  return Array.isArray(record.conflicts);
}

const CORRECTIONS_PAGE_SIZE = 100;
const CORRECTIONS_MAX_PAGES = 10;

export function ExportPage() {
  const { batchId = '' } = useParams();
  const [format, setFormat] = useState<ExportFormat>('xlsx');
  const [includeAudit, setIncludeAudit] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [result, setResult] = useState<ExportResult | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);
  const [conflictDetail, setConflictDetail] = useState<ExportConflictDetail | null>(null);

  const [corrections, setCorrections] = useState<Proposal[]>([]);
  const [correctionsLoading, setCorrectionsLoading] = useState(false);
  const [correctionsError, setCorrectionsError] = useState<string | null>(null);

  const [downloading, setDownloading] = useState(false);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const [downloadSuccess, setDownloadSuccess] = useState<string | null>(null);

  const loadCorrections = useCallback(
    async (expectedCount: number) => {
      if (expectedCount <= 0) {
        setCorrections([]);
        setCorrectionsError(null);
        return;
      }
      setCorrectionsLoading(true);
      setCorrectionsError(null);
      try {
        const collected: Proposal[] = [];
        let offset = 0;
        let total = expectedCount;
        for (let page = 0; page < CORRECTIONS_MAX_PAGES; page += 1) {
          const response = await masterlistApi.listProposals(batchId, {
            review_status: 'approved',
            limit: CORRECTIONS_PAGE_SIZE,
            offset,
          });
          total = response.total;
          collected.push(...response.proposals);
          offset += response.proposals.length;
          if (response.proposals.length === 0 || collected.length >= total) break;
        }
        setCorrections(collected);
      } catch (err) {
        setCorrections([]);
        setCorrectionsError(errorMessage(err));
      } finally {
        setCorrectionsLoading(false);
      }
    },
    [batchId],
  );

  const submitExport = async (event: FormEvent) => {
    event.preventDefault();
    if (submitting) return;
    setSubmitting(true);
    setExportError(null);
    setConflictDetail(null);
    setDownloadError(null);
    setDownloadSuccess(null);
    setCorrections([]);
    setCorrectionsError(null);
    try {
      const created = await masterlistApi.createExport(batchId, {
        format,
        include_audit: includeAudit,
        request_id: generateRequestId(),
      });
      setResult(created);
      void loadCorrections(created.correction_count ?? 0);
    } catch (err) {
      setResult(null);
      const status = getErrorStatus(err);
      if (status === 409 && err instanceof ApiError && isExportConflictDetail(err.detail)) {
        setConflictDetail(err.detail);
      } else {
        setConflictDetail(null);
        setExportError(errorMessage(err));
      }
    } finally {
      setSubmitting(false);
    }
  };

  const downloadExport = async () => {
    if (!result || downloading) return;
    setDownloading(true);
    setDownloadError(null);
    setDownloadSuccess(null);
    try {
      const { blob, filename } = await masterlistApi.downloadExport(result.export_id);
      triggerBlobDownload(blob, filename);
      setDownloadSuccess(`Download started: ${filename}`);
    } catch (err) {
      setDownloadError(errorMessage(err));
    } finally {
      setDownloading(false);
    }
  };

  return (
    <div className="mx-auto max-w-5xl">
      <PageHeader
        eyebrow="Step 5"
        title="MasterList export"
        description={`Create an export of batch ${batchId} containing only SME-approved corrections, then download the generated XLSX or JSON copy.`}
        actions={
          <>
            <Link to={`/batches/${batchId}`} className="btn">
              Back to batch
            </Link>
            <Link to={`/batches/${batchId}/review`} className="btn">
              Open SME review
            </Link>
            <Link to={`/batches/${batchId}/audit`} className="btn">
              Audit history
            </Link>
          </>
        }
      />

      <div className="space-y-6">
        <Notice tone="warning">
          Export creates a generated copy only. It does not modify uploaded entries, verification snapshots, review decisions, or any production MongoDB dataset.
          Pending, rejected, and needs-changes proposals are never applied.
        </Notice>

        <form onSubmit={submitExport} className="card card-body space-y-5">
          <div>
            <h2 className="text-base font-semibold text-slate-900">Export options</h2>
            <p className="mt-1 text-sm text-slate-500">
              Choose a file format and whether the generated export includes the review audit report.
            </p>
          </div>

          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <label htmlFor="export-format" className="label">
                Export format
              </label>
              <select
                id="export-format"
                className="input"
                value={format}
                onChange={(event) => {
                  setFormat(event.target.value as ExportFormat);
                  setExportError(null);
                  setConflictDetail(null);
                  setDownloadError(null);
                  setDownloadSuccess(null);
                }}
              >
                <option value="xlsx">Excel workbook (.xlsx)</option>
                <option value="json">JSON (.json)</option>
              </select>
            </div>
            <div className="flex items-end">
              <label htmlFor="include-audit" className="inline-flex items-center gap-2 text-sm text-slate-700">
                <input
                  id="include-audit"
                  type="checkbox"
                  checked={includeAudit}
                  onChange={(event) => {
                    setIncludeAudit(event.target.checked);
                    setExportError(null);
                    setConflictDetail(null);
                    setDownloadError(null);
                    setDownloadSuccess(null);
                  }}
                  className="h-4 w-4 rounded border-slate-300"
                />
                Include audit report in export
              </label>
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 pt-4">
            <p className="max-w-xl text-xs text-slate-500">
              The export request uses a unique request ID for idempotency. Conflicts block the export instead of guessing or silently skipping corrections.
            </p>
            <button type="submit" className="btn btn-primary" disabled={submitting}>
              {submitting ? 'Creating export…' : 'Export approved MasterList'}
            </button>
          </div>
        </form>

        {exportError ? (
          <ErrorAlert title="Export could not be created" message={exportError} />
        ) : null}

        {conflictDetail ? (
          <section className="card overflow-hidden" aria-labelledby="export-conflicts-heading">
            <div className="border-b border-red-200 bg-red-50 px-4 py-4">
              <h2 id="export-conflicts-heading" className="text-base font-semibold text-red-900">
                Export blocked by conflicts
              </h2>
              <p className="mt-1 break-words text-sm text-red-800">
                {conflictDetail.message || 'Approved corrections could not be applied safely.'}
              </p>
              <p className="mt-1 text-xs font-semibold text-red-700">
                Conflicts: {conflictDetail.conflict_count ?? conflictDetail.conflicts.length}
                {conflictDetail.batch_id ? ` • Batch: ${conflictDetail.batch_id}` : ''}
              </p>
            </div>
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Code</th>
                    <th>Message</th>
                    <th>Proposal ID</th>
                    <th>Uploaded entry ID</th>
                    <th>Field path</th>
                  </tr>
                </thead>
                <tbody>
                  {conflictDetail.conflicts.map((conflict, index) => (
                    <tr key={`${conflict.code}-${conflict.proposal_id ?? index}`}>
                      <td className="font-mono text-xs">{conflict.code}</td>
                      <td className="max-w-md whitespace-pre-wrap break-words">{conflict.message}</td>
                      <td className="break-all font-mono text-xs">{conflict.proposal_id || '—'}</td>
                      <td className="break-all font-mono text-xs">{conflict.uploaded_entry_id || '—'}</td>
                      <td className="break-all font-mono text-xs">{conflict.field_path || '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="border-t border-slate-200 px-4 py-3 text-xs text-slate-500">
              Conflicts were not auto-resolved. Review the affected proposals before exporting again.
            </div>
          </section>
        ) : null}

        {result ? (
          <>
            <section className="card card-body" aria-labelledby="export-summary-heading">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <h2 id="export-summary-heading" className="text-base font-semibold text-slate-900">
                    Export summary
                  </h2>
                  <p className="mt-1 break-all font-mono text-xs text-slate-500">
                    Export ID: {result.export_id}
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <StatusBadge tone={statusTone(result.status)}>
                    {humanizeStatus(result.status)}
                  </StatusBadge>
                  <StatusBadge tone="blue">{result.format.toUpperCase()}</StatusBadge>
                  {result.idempotent ? <StatusBadge tone="neutral">Idempotent replay</StatusBadge> : null}
                </div>
              </div>

              <dl className="mt-5 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
                <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                  <dt className="text-xs font-semibold uppercase tracking-wide text-slate-500">Export ID</dt>
                  <dd className="mt-1 break-all font-mono text-xs text-slate-800">{result.export_id}</dd>
                </div>
                <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                  <dt className="text-xs font-semibold uppercase tracking-wide text-slate-500">Created timestamp</dt>
                  <dd className="mt-1 text-sm text-slate-800">{formatDateTime(result.created_at)}</dd>
                </div>
                <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                  <dt className="text-xs font-semibold uppercase tracking-wide text-slate-500">Batch ID</dt>
                  <dd className="mt-1 break-all font-mono text-xs text-slate-800">{result.batch_id}</dd>
                </div>
                <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                  <dt className="text-xs font-semibold uppercase tracking-wide text-slate-500">Include audit</dt>
                  <dd className="mt-1 text-sm text-slate-800">{result.include_audit ? 'Yes' : 'No'}</dd>
                </div>
                <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                  <dt className="text-xs font-semibold uppercase tracking-wide text-slate-500">Record count</dt>
                  <dd className="mt-1 text-sm font-semibold text-slate-800">{result.record_count}</dd>
                </div>
                <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                  <dt className="text-xs font-semibold uppercase tracking-wide text-slate-500">Corrections applied</dt>
                  <dd className="mt-1 text-sm font-semibold text-slate-800">{result.correction_count}</dd>
                </div>
              </dl>

              <dl className="mt-4 grid gap-4 text-sm sm:grid-cols-2">
                <div>
                  <dt className="text-xs font-semibold uppercase tracking-wide text-slate-500">Content hash</dt>
                  <dd className="mt-1 break-all font-mono text-xs text-slate-700">{result.content_hash || '—'}</dd>
                </div>
                <div>
                  <dt className="text-xs font-semibold uppercase tracking-wide text-slate-500">Decision set hash</dt>
                  <dd className="mt-1 break-all font-mono text-xs text-slate-700">{result.decision_set_hash || '—'}</dd>
                </div>
                <div>
                  <dt className="text-xs font-semibold uppercase tracking-wide text-slate-500">Audit reference</dt>
                  <dd className="mt-1 break-all font-mono text-xs text-slate-700">{result.audit_reference || '—'}</dd>
                </div>
                <div>
                  <dt className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                    Approved decision IDs ({(result.approved_decision_ids ?? []).length})
                  </dt>
                  <dd className="mt-1">
                    {result.approved_decision_ids?.length ? (
                      <ul className="max-h-28 space-y-1 overflow-auto rounded border border-slate-200 bg-slate-50 p-2 font-mono text-xs text-slate-700">
                        {result.approved_decision_ids.map((id) => (
                          <li key={id} className="break-all">
                            {id}
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <span className="text-xs text-slate-500">None</span>
                    )}
                  </dd>
                </div>
              </dl>

              <div className="mt-5 border-t border-slate-200 pt-4">
                <div className="flex flex-wrap items-center gap-3">
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={downloadExport}
                    disabled={downloading || result.status !== 'ready' || !result.download_url}
                  >
                    {downloading ? 'Downloading…' : `Download ${result.format.toUpperCase()}`}
                  </button>
                  <p className="text-xs text-slate-500">
                    Generated copy only — nothing is written back to the uploaded MasterList or production databases.
                  </p>
                </div>
                {downloadSuccess ? (
                  <div className="mt-3">
                    <Notice tone="success">{downloadSuccess}</Notice>
                  </div>
                ) : null}
                {downloadError ? (
                  <div className="mt-3">
                    <ErrorAlert title="Download failed" message={downloadError} />
                  </div>
                ) : null}
              </div>
            </section>

            <section className="card overflow-hidden" aria-labelledby="corrections-applied-heading">
              <div className="border-b border-slate-200 px-4 py-4">
                <h2 id="corrections-applied-heading" className="text-base font-semibold text-slate-900">
                  Corrections applied
                </h2>
                <p className="mt-1 text-sm text-slate-500">
                  Only SME-approved proposals are applied to the generated export copy. This table lists approved proposals for the batch; the export summary reports how many corrections were applied.
                </p>
              </div>

              {result.correction_count === 0 ? (
                <EmptyState
                  title="No approved corrections applied"
                  description="No proposals are approved for this batch yet, so the export contains the original records only."
                />
              ) : correctionsLoading ? (
                <LoadingSkeleton rows={3} label="Loading approved corrections" />
              ) : correctionsError ? (
                <div className="p-4">
                  <ErrorAlert
                    title="Approved corrections list unavailable"
                    message={`${correctionsError} The export summary still reports ${result.correction_count} applied correction${result.correction_count === 1 ? '' : 's'}.`}
                  />
                </div>
              ) : corrections.length === 0 ? (
                <EmptyState
                  title="Approved corrections could not be listed"
                  description={`The export summary reports ${result.correction_count} applied correction${result.correction_count === 1 ? '' : 's'}, but no approved proposals were returned by the proposals endpoint.`}
                />
              ) : (
                <div className="table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Product identifier</th>
                        <th>Field</th>
                        <th>Original value</th>
                        <th>Approved value</th>
                        <th>Proposal ID</th>
                      </tr>
                    </thead>
                    <tbody>
                      {corrections.map((proposal) => (
                        <tr key={proposal.proposal_id}>
                          <td>{proposal.product_key || '—'}</td>
                          <td className="font-mono text-xs">{proposal.field_path}</td>
                          <td className="max-w-xs break-words">{formatValue(proposal.original_value)}</td>
                          <td className="max-w-xs break-words font-medium text-slate-900">
                            {formatValue(proposal.proposed_value)}
                          </td>
                          <td className="break-all font-mono text-xs">{proposal.proposal_id}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          </>
        ) : null}
      </div>
    </div>
  );
}
