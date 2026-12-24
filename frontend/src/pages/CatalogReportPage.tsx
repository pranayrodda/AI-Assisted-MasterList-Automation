import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { EmptyState } from '../components/common/EmptyState';
import { ErrorAlert } from '../components/common/ErrorAlert';
import { LoadingSkeleton } from '../components/common/LoadingSkeleton';
import { Notice, PageHeader, StatCard } from '../components/common/PageHeader';
import { StatusBadge, statusTone } from '../components/common/StatusBadge';
import { errorMessage } from '../services/api';
import { masterlistApi } from '../services/masterlistApi';
import type {
  CatalogFinding,
  CatalogFindingListResponse,
  CatalogRecallGapListResponse,
  CatalogRun,
} from '../types/catalog';
import {
  formatDateTime,
  safeExternalUrl,
  triggerBlobDownload,
  truncate,
} from '../utils/format';

export const CATALOG_RUN_CLI_COMMAND = 'python backend/run_catalog_report.py';

const CATEGORY_FILTERS: Array<{ value: string; label: string }> = [
  { value: '', label: 'All categories' },
  { value: 'existing_verified', label: 'Existing verified' },
  { value: 'existing_changed', label: 'Existing changed' },
  { value: 'new_product', label: 'New product' },
  { value: 'unverifiable', label: 'Unverifiable' },
];

const FINDINGS_PAGE_SIZE = 25;

function categoryLabel(category: string): string {
  return CATEGORY_FILTERS.find((filter) => filter.value === category)?.label ?? category;
}

function sourceCell(url: string) {
  const href = safeExternalUrl(url);
  if (!href) {
    return <span className="text-slate-400">—</span>;
  }
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      className="break-all text-xs text-blue-700 hover:text-blue-800"
    >
      {truncate(url, 60)}
    </a>
  );
}

function findingCell(value: string) {
  return value ? (
    <span className="whitespace-pre-wrap break-words">{truncate(value, 90)}</span>
  ) : (
    <span className="text-slate-400">—</span>
  );
}

export function CatalogReportPage() {
  const [runs, setRuns] = useState<CatalogRun[]>([]);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [category, setCategory] = useState('');
  const [page, setPage] = useState(1);
  const [findings, setFindings] = useState<CatalogFindingListResponse | null>(null);
  const [gaps, setGaps] = useState<CatalogRecallGapListResponse | null>(null);
  const [loadingRuns, setLoadingRuns] = useState(true);
  const [loadingData, setLoadingData] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const [downloadSuccess, setDownloadSuccess] = useState<string | null>(null);

  const loadRuns = useCallback(async () => {
    setLoadingRuns(true);
    setError(null);
    try {
      const response = await masterlistApi.listCatalogRuns(50, 0);
      setRuns(response.runs);
      setSelectedRunId((current) => current ?? response.runs[0]?.run_id ?? null);
    } catch (err) {
      setError(errorMessage(err));
      setRuns([]);
      setSelectedRunId(null);
    } finally {
      setLoadingRuns(false);
    }
  }, []);

  useEffect(() => {
    void loadRuns();
  }, [loadRuns]);

  const loadRunData = useCallback(async (runId: string) => {
    setLoadingData(true);
    setError(null);
    try {
      const [findingsResponse, gapsResponse] = await Promise.all([
        masterlistApi.listCatalogFindings(runId, {
          category: category || undefined,
          page,
          page_size: FINDINGS_PAGE_SIZE,
        }),
        masterlistApi.listCatalogRecallGaps(runId),
      ]);
      setFindings(findingsResponse);
      setGaps(gapsResponse);
    } catch (err) {
      setError(errorMessage(err));
      setFindings(null);
      setGaps(null);
    } finally {
      setLoadingData(false);
    }
  }, [category, page]);

  useEffect(() => {
    if (!selectedRunId) return;
    void loadRunData(selectedRunId);
  }, [selectedRunId, loadRunData]);

  const selectedRun = runs.find((run) => run.run_id === selectedRunId) ?? null;
  const metrics = selectedRun?.metrics ?? null;

  const selectRun = (runId: string) => {
    setSelectedRunId(runId);
    setCategory('');
    setPage(1);
    setFindings(null);
    setGaps(null);
    setDownloadError(null);
    setDownloadSuccess(null);
  };

  const selectCategory = (value: string) => {
    setCategory(value);
    setPage(1);
  };

  const downloadReport = async () => {
    if (!selectedRunId) return;
    setDownloadError(null);
    setDownloadSuccess(null);
    try {
      const { blob, filename } = await masterlistApi.downloadCatalogReport(selectedRunId);
      triggerBlobDownload(blob, filename);
      setDownloadSuccess(`Download started: ${filename}`);
    } catch (err) {
      setDownloadError(errorMessage(err));
    }
  };

  const findingRows: CatalogFinding[] = findings?.findings ?? [];
  const gapRows = gaps?.recall_gaps ?? [];
  const totalPages = findings ? Math.max(1, Math.ceil(findings.total / findings.page_size)) : 1;

  return (
    <div>
      <PageHeader
        eyebrow="Catalog Discovery"
        title="Catalog report"
        description="Read-only monitoring of the latest catalog discovery run: official catalog pages are discovered and fetched with an honest tool identity, extracted values are compared with reference entries, and differences are recorded as proposals for SME review. This page never triggers fetches and never approves anything."
        actions={
          selectedRun ? (
            <>
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => void downloadReport()}
                disabled={!selectedRun.report_available}
              >
                Download XLSX report
              </button>
              <Link to="/source-registry" className="btn">
                Source registry
              </Link>
            </>
          ) : null
        }
      />

      {error ? <ErrorAlert message={error} onRetry={loadRuns} /> : null}
      {downloadError ? <ErrorAlert title="Download failed" message={downloadError} /> : null}
      {downloadSuccess ? (
        <p className="mt-3 text-sm font-medium text-emerald-700">{downloadSuccess}</p>
      ) : null}

      {loadingRuns ? (
        <LoadingSkeleton rows={3} label="Loading catalog runs" />
      ) : runs.length === 0 ? (
        error ? null : (
          <EmptyState
            title="No run yet"
            description={
              <>
                Run the catalog discovery CLI to populate this report:
                <code className="mt-2 block rounded bg-slate-100 px-3 py-1.5 text-xs text-slate-700">
                  {CATALOG_RUN_CLI_COMMAND}
                </code>
              </>
            }
          />
        )
      ) : (
        <>
          <section aria-labelledby="run-heading" className="card card-body">
            <div className="flex flex-wrap items-end justify-between gap-4">
              <div>
                <h2 id="run-heading" className="text-base font-semibold text-slate-900">
                  Run summary
                </h2>
                {selectedRun ? (
                  <p className="mt-1 text-xs text-slate-500">
                    Run <span className="font-mono">{selectedRun.run_id}</span> · started{' '}
                    {formatDateTime(selectedRun.started_at)} · finished{' '}
                    {formatDateTime(selectedRun.finished_at)}
                  </p>
                ) : null}
                {selectedRun ? (
                  <p className="mt-1 break-all font-mono text-[11px] text-slate-500">
                    Report SHA-256: {selectedRun.report_sha256}
                  </p>
                ) : null}
              </div>
              <label className="text-xs font-medium text-slate-600">
                Run
                <select
                  aria-label="Catalog run"
                  className="ml-2 rounded-lg border border-slate-300 px-3 py-2 text-sm"
                  value={selectedRunId ?? ''}
                  onChange={(event) => selectRun(event.target.value)}
                >
                  {runs.map((run) => (
                    <option key={run.run_id} value={run.run_id}>
                      {run.run_id} ({formatDateTime(run.started_at)})
                    </option>
                  ))}
                </select>
              </label>
            </div>

            {metrics ? (
              <div className="mt-4 grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
                <StatCard label="Products discovered" value={metrics.products_discovered} loading={loadingData} />
                <StatCard
                  label="Matched to existing"
                  value={metrics.matched_to_existing}
                  loading={loadingData}
                  tone="green"
                />
                <StatCard
                  label="New product proposals"
                  value={metrics.new_product_proposals}
                  loading={loadingData}
                  tone="amber"
                  hint="Proposal only, not verified by an SME"
                />
                <StatCard
                  label="Existing changed"
                  value={metrics.existing_changed}
                  loading={loadingData}
                  tone="amber"
                />
                <StatCard label="Unverifiable" value={metrics.unverifiable} loading={loadingData} tone="red" />
                <StatCard label="Recall" value={metrics.recall_display} loading={loadingData} tone="blue" />
              </div>
            ) : null}
          </section>

          <section className="mt-8" aria-labelledby="findings-heading">
            <div className="flex flex-wrap items-end justify-between gap-3">
              <div>
                <h2 id="findings-heading" className="text-lg font-semibold text-slate-900">
                  Findings
                </h2>
                <p className="mt-1 max-w-3xl text-sm text-slate-500">
                  Every row comes from the stored run. New product rows are proposals only and are not verified by an
                  SME.
                </p>
              </div>
              <div className="flex flex-wrap gap-2" role="group" aria-label="Findings category filter">
                {CATEGORY_FILTERS.map((filter) => (
                  <button
                    key={filter.value}
                    type="button"
                    aria-pressed={category === filter.value}
                    className={category === filter.value ? 'btn btn-sm btn-primary' : 'btn btn-sm'}
                    onClick={() => selectCategory(filter.value)}
                  >
                    {filter.label}
                  </button>
                ))}
              </div>
            </div>

            {loadingData ? (
              <div className="mt-4">
                <LoadingSkeleton rows={4} label="Loading findings" />
              </div>
            ) : findingRows.length === 0 ? (
              <div className="card mt-4">
                <EmptyState
                  title="No findings for this filter"
                  description="Pick another category or run to see stored findings."
                />
              </div>
            ) : (
              <>
                <div className="table-wrap mt-4">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Category</th>
                        <th>Model</th>
                        <th>Field</th>
                        <th>Old value</th>
                        <th>New value</th>
                        <th>Evidence snippet</th>
                        <th>Source</th>
                      </tr>
                    </thead>
                    <tbody>
                      {findingRows.map((row, index) => (
                        <tr key={`${row.run_id}-${row.category}-${row.model}-${row.field}-${index}`}>
                          <td className="whitespace-nowrap">
                            <StatusBadge tone={statusTone(row.category === 'new_product' ? 'pending' : 'verified')}>
                              {categoryLabel(row.category)}
                            </StatusBadge>
                            {row.category === 'new_product' ? (
                              <p className="mt-1 text-[11px] font-medium text-amber-700">
                                Proposal only, not verified by an SME
                              </p>
                            ) : null}
                          </td>
                          <td className="whitespace-nowrap">{row.model}</td>
                          <td className="whitespace-nowrap">{row.field}</td>
                          <td>{findingCell(row.old_value)}</td>
                          <td>{findingCell(row.new_value)}</td>
                          <td className="min-w-[14rem] max-w-md whitespace-pre-wrap break-words text-xs text-slate-600">
                            {findingCell(row.evidence_snippet)}
                          </td>
                          <td>{sourceCell(row.source_url)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <div className="mt-3 flex items-center justify-between gap-3">
                  <p className="text-xs text-slate-500">
                    {findings ? `${findings.total} findings` : ''} · page {findings?.page ?? 1} of {totalPages}
                  </p>
                  <div className="flex gap-2">
                    <button
                      type="button"
                      className="btn btn-sm"
                      disabled={(findings?.page ?? 1) <= 1}
                      onClick={() => setPage((current) => Math.max(1, current - 1))}
                    >
                      Previous
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm"
                      disabled={(findings?.page ?? 1) >= totalPages}
                      onClick={() => setPage((current) => current + 1)}
                    >
                      Next
                    </button>
                  </div>
                </div>
              </>
            )}
          </section>

          <section className="mt-8" aria-labelledby="recall-gaps-heading">
            <h2 id="recall-gaps-heading" className="text-lg font-semibold text-slate-900">
              Recall gaps
            </h2>
            <p className="mt-1 max-w-3xl text-sm text-slate-500">
              amd.com reference entries the discovered catalog did not match, each with a reason. Candidate suggestions
              are hints only and never decide identity.
            </p>
            {loadingData ? (
              <div className="mt-4">
                <LoadingSkeleton rows={2} label="Loading recall gaps" />
              </div>
            ) : gapRows.length === 0 ? (
              <div className="card mt-4">
                <EmptyState
                  title="No recall gaps"
                  description="Every amd.com reference entry was matched by this run."
                />
              </div>
            ) : (
              <div className="table-wrap mt-4">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Model</th>
                      <th>Reason</th>
                      <th>Candidate suggestion</th>
                      <th>Source</th>
                      <th>Batch</th>
                      <th>Row</th>
                    </tr>
                  </thead>
                  <tbody>
                    {gapRows.map((gap, index) => (
                      <tr key={`${gap.run_id}-${gap.model}-${index}`}>
                        <td className="whitespace-nowrap">{gap.model}</td>
                        <td className="whitespace-nowrap">{gap.reason}</td>
                        <td>{gap.candidate_suggestion || <span className="text-slate-400">—</span>}</td>
                        <td>{sourceCell(gap.source_url)}</td>
                        <td className="whitespace-nowrap">{gap.batch_id}</td>
                        <td>{gap.row_number}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <Notice tone="warning">
            <p>
              Monitoring only: this page never triggers fetches and never approves anything. Runs are written by the
              headless CLI (<span className="font-mono">{CATALOG_RUN_CLI_COMMAND}</span>) and are stored locally.
            </p>
          </Notice>
        </>
      )}
    </div>
  );
}
