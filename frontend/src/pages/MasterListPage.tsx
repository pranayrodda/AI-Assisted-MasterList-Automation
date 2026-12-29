import { useCallback, useEffect, useState } from 'react';
import { EmptyState } from '../components/common/EmptyState';
import { ErrorAlert } from '../components/common/ErrorAlert';
import { LoadingSkeleton } from '../components/common/LoadingSkeleton';
import { Notice, PageHeader, StatCard } from '../components/common/PageHeader';
import { StatusBadge } from '../components/common/StatusBadge';
import { useReviewer } from '../hooks/ReviewerContext';
import { errorMessage } from '../services/api';
import { masterlistApi } from '../services/masterlistApi';
import type { CurrentMasterListResponse } from '../types/catalog';
import { formatDateTime } from '../utils/format';

function triggerDownload(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

export function MasterListPage() {
  const { reviewerId, setReviewerId } = useReviewer();
  const [category, setCategory] = useState<'CPU' | 'instanceType'>('CPU');
  const [data, setData] = useState<CurrentMasterListResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionMessage, setActionMessage] = useState<string | null>(null);
  const [confirmPublish, setConfirmPublish] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [downloading, setDownloading] = useState<number | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setData(await masterlistApi.getCurrentMasterList(200, 0, category));
    } catch (err) {
      setError(errorMessage(err));
      setData(null);
    } finally {
      setLoading(false);
    }
  }, [category]);

  useEffect(() => {
    void load();
  }, [load]);

  const handleDownload = async (version: number) => {
    setDownloading(version);
    setError(null);
    try {
      const { blob, filename } = await masterlistApi.downloadPublishedVersion(version, category);
      triggerDownload(blob, filename);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setDownloading(null);
    }
  };

  const handlePublish = async () => {
    if (!confirmPublish || !reviewerId.trim()) return;
    setPublishing(true);
    setError(null);
    setActionMessage(null);
    try {
      const result = await masterlistApi.publishMasterList({
        reviewer_id: reviewerId.trim(),
        confirm: true,
        category,
      });
      setActionMessage(
        `Published ${category} MasterList v${result.version} (${result.applied_count} approved changes applied, ${result.conflict_count} conflicts blocked, ${result.pending_ignored} pending ignored).`,
      );
      setConfirmPublish(false);
      await load();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setPublishing(false);
    }
  };

  return (
    <div>
      <PageHeader
        eyebrow="Published Artifact"
        title="MasterList"
        description="Current published MasterList XLSX artifact and immutable version history. Publishing applies only SME-approved updates after explicit confirmation and never modifies original reference files."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label="MasterList category"
              value={category}
              onChange={(e) => setCategory(e.target.value as 'CPU' | 'instanceType')}
              className="input w-40"
            >
              <option value="CPU">CPU (AMD)</option>
              <option value="instanceType">instanceType (AWS)</option>
            </select>
            {data?.published && data.version !== null ? (
              <button
                type="button"
                className="btn btn-primary"
                disabled={downloading === data.version}
                onClick={() => void handleDownload(data.version!)}
              >
                {downloading === data.version ? 'Downloading…' : `Download v${data.version} XLSX`}
              </button>
            ) : null}
          </div>
        }
      />

      {error ? <ErrorAlert message={error} onRetry={load} /> : null}
      {actionMessage ? <Notice tone="success">{actionMessage}</Notice> : null}

      {loading ? (
        <LoadingSkeleton rows={4} label="Loading MasterList" />
      ) : data ? (
        <div className="space-y-6">
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <StatCard
              label="Current version"
              value={data.published && data.version !== null ? `v${data.version}` : 'Not published yet'}
              tone={data.published ? 'green' : 'amber'}
              hint={data.published ? data.filename || undefined : 'Showing uploaded baseline preview'}
            />
            <StatCard label="Product / Category" value={data.category} />
            <StatCard label="Total rows" value={data.total_rows} />
            <StatCard
              label="Last updated"
              value={data.last_updated ? formatDateTime(data.last_updated) : 'Baseline only'}
              hint={data.published_by ? `Published by ${data.published_by}` : undefined}
            />
          </div>

          <section className="card card-body space-y-3" aria-labelledby="publish-heading">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 id="publish-heading" className="text-base font-semibold text-slate-900">
                  Publish updated MasterList XLSX
                </h2>
                <p className="text-xs text-slate-500">
                  Applies only approved proposals from Pending Updates, re-validates evidence against stored snapshots,
                  and writes a new immutable XLSX version artifact.
                </p>
              </div>
              <StatusBadge tone="amber">Explicit confirmation required</StatusBadge>
            </div>
            <div className="flex flex-wrap items-end gap-3">
              <label className="text-xs font-medium text-slate-700">
                SME Reviewer ID (POC-only)
                <input
                  type="text"
                  value={reviewerId}
                  onChange={(e) => setReviewerId(e.target.value)}
                  placeholder="e.g. sme-jane"
                  className="input mt-1 block w-56"
                />
              </label>
              <label className="flex items-center gap-2 pb-2 text-xs text-slate-700">
                <input
                  type="checkbox"
                  checked={confirmPublish}
                  onChange={(e) => setConfirmPublish(e.target.checked)}
                />
                I confirm publishing a new XLSX version with approved changes only
              </label>
              <button
                type="button"
                className="btn btn-primary"
                disabled={publishing || !confirmPublish || !reviewerId.trim()}
                onClick={() => void handlePublish()}
              >
                {publishing ? 'Publishing…' : 'Publish new version'}
              </button>
            </div>
          </section>

          <section className="card overflow-hidden" aria-labelledby="rows-heading">
            <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4">
              <div>
                <h2 id="rows-heading" className="text-base font-semibold text-slate-900">
                  MasterList columns &amp; values
                </h2>
                <p className="text-xs text-slate-500">
                  Showing {data.rows.length} of {data.total_rows} rows •{' '}
                  {category === 'instanceType'
                    ? 'Exact 21-column MasterList_v3_instanceType schema'
                    : 'CPUModel = SKU, Model = full name'}
                </p>
              </div>
            </div>
            {data.rows.length === 0 ? (
              <EmptyState title="No MasterList rows available" description="Run a discovery job or load a reference baseline first." />
            ) : (
              <div className="overflow-x-auto">
                <table className="min-w-full divide-y divide-slate-200 text-xs">
                  <thead className="bg-slate-50">
                    <tr>
                      {data.columns.map((col) => (
                        <th key={col} className="whitespace-nowrap px-3 py-2 text-left font-semibold text-slate-600">
                          {col}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 bg-white">
                    {data.rows.map((row, idx) => (
                      <tr key={`${row.CPUModel || 'row'}-${idx}`}>
                        {data.columns.map((col) => {
                          const value = row[col] || '';
                          const isUrl = col.toLowerCase().includes('url') && /^https?:\/\//i.test(value);
                          return (
                            <td key={col} className="max-w-[16rem] truncate px-3 py-2 text-slate-700" title={value}>
                              {isUrl ? (
                                <a href={value} target="_blank" rel="noreferrer" className="text-blue-700 hover:underline">
                                  Source
                                </a>
                              ) : (
                                value || <span className="text-slate-300">—</span>
                              )}
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <section className="card overflow-hidden" aria-labelledby="versions-heading">
            <div className="border-b border-slate-200 px-5 py-4">
              <h2 id="versions-heading" className="text-base font-semibold text-slate-900">
                Previous versions
              </h2>
              <p className="text-xs text-slate-500">Immutable published XLSX artifacts stored outside Git</p>
            </div>
            {data.previous_versions.length === 0 ? (
              <EmptyState
                title="No previous versions"
                description="Once multiple versions are published, prior XLSX artifacts appear here for download."
              />
            ) : (
              <div className="overflow-x-auto">
                <table className="min-w-full divide-y divide-slate-200 text-sm">
                  <thead className="bg-slate-50 text-xs text-slate-600">
                    <tr>
                      <th className="px-4 py-2 text-left">Version</th>
                      <th className="px-4 py-2 text-left">Published</th>
                      <th className="px-4 py-2 text-left">By</th>
                      <th className="px-4 py-2 text-right">Rows</th>
                      <th className="px-4 py-2 text-right">Changes</th>
                      <th className="px-4 py-2 text-left">SHA-256</th>
                      <th className="px-4 py-2 text-right">Download</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 bg-white">
                    {data.previous_versions.map((ver) => (
                      <tr key={ver.version}>
                        <td className="px-4 py-2 font-medium text-slate-900">v{ver.version}</td>
                        <td className="px-4 py-2 text-slate-600">{formatDateTime(ver.published_at)}</td>
                        <td className="px-4 py-2 text-slate-600">{ver.published_by}</td>
                        <td className="px-4 py-2 text-right text-slate-700">{ver.record_count}</td>
                        <td className="px-4 py-2 text-right text-slate-700">{ver.applied_count}</td>
                        <td className="px-4 py-2 font-mono text-xs text-slate-500">{ver.sha256.slice(0, 12)}…</td>
                        <td className="px-4 py-2 text-right">
                          <button
                            type="button"
                            className="btn btn-sm"
                            disabled={downloading === ver.version}
                            onClick={() => void handleDownload(ver.version)}
                          >
                            {downloading === ver.version ? '…' : 'Download XLSX'}
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </div>
      ) : null}
    </div>
  );
}
