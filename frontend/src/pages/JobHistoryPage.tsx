import { useCallback, useEffect, useState } from 'react';
import { EmptyState } from '../components/common/EmptyState';
import { ErrorAlert } from '../components/common/ErrorAlert';
import { LoadingSkeleton } from '../components/common/LoadingSkeleton';
import { Notice, PageHeader, StatCard } from '../components/common/PageHeader';
import { StatusBadge, statusTone } from '../components/common/StatusBadge';
import { errorMessage } from '../services/api';
import { masterlistApi } from '../services/masterlistApi';
import type { JobHistoryResponse } from '../types/catalog';
import { formatDateTime, humanizeStatus } from '../utils/format';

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

export function JobHistoryPage() {
  const [data, setData] = useState<JobHistoryResponse | null>(null);
  const [target, setTarget] = useState<'amd_cpu' | 'aws_instancetype'>('amd_cpu');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [running, setRunning] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setData(await masterlistApi.listJobs(50, 0));
    } catch (err) {
      setError(errorMessage(err));
      setData(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const handleRunNow = async () => {
    setRunning(true);
    setError(null);
    setMessage(null);
    try {
      const result = await masterlistApi.runJobNow(false, target);
      setMessage(
        `Job ${result.job_id} (${target}) finished with status "${result.status}" (${result.products_discovered} products discovered, ${result.new_proposals} new + ${result.changed_proposals} changed proposals).`,
      );
      await load();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setRunning(false);
    }
  };

  const handleDownloadDraft = async (jobId: string) => {
    setError(null);
    try {
      const { blob, filename } = await masterlistApi.downloadDraftMasterList(jobId);
      triggerDownload(blob, filename);
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  return (
    <div>
      <PageHeader
        eyebrow="Automation"
        title="Job History"
        description="Daily scheduled discovery job status, manual trigger, source fetch outcomes, and draft MasterList XLSX downloads. Overlapping runs are prevented and nothing is auto-published."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label="Discovery target"
              value={target}
              onChange={(e) => setTarget(e.target.value as 'amd_cpu' | 'aws_instancetype')}
              className="input w-48"
            >
              <option value="amd_cpu">AMD CPU</option>
              <option value="aws_instancetype">AWS instanceType</option>
            </select>
            <button
              type="button"
              className="btn btn-primary"
              disabled={running || Boolean(data?.scheduler.running)}
              onClick={() => void handleRunNow()}
            >
              {running || data?.scheduler.running ? 'Running…' : 'Run discovery job now'}
            </button>
          </div>
        }
      />

      {error ? <ErrorAlert message={error} onRetry={load} /> : null}
      {message ? <Notice tone="success">{message}</Notice> : null}

      {loading ? (
        <LoadingSkeleton rows={4} label="Loading job history" />
      ) : data ? (
        <div className="space-y-6">
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <StatCard
              label="Scheduler"
              value={data.scheduler.enabled ? 'Enabled' : 'Disabled'}
              tone={data.scheduler.enabled ? 'green' : 'amber'}
              hint={data.scheduler.running ? 'Run currently in progress' : 'Non-overlapping lock idle'}
            />
            <StatCard
              label="Daily schedule"
              value={data.scheduler.schedule}
              hint={data.scheduler.timezone}
            />
            <StatCard
              label="Next scheduled run"
              value={formatDateTime(data.scheduler.next_run_at)}
            />
            <StatCard label="Total runs recorded" value={data.total} />
          </div>

          <section className="card overflow-hidden" aria-labelledby="jobs-table-heading">
            <div className="border-b border-slate-200 px-5 py-4">
              <h2 id="jobs-table-heading" className="text-base font-semibold text-slate-900">
                Execution history
              </h2>
            </div>
            {data.jobs.length === 0 ? (
              <EmptyState
                title="No discovery jobs run yet"
                description="Trigger a manual run above or enable the daily 02:00 AM scheduler via MASTERLIST_SCHEDULER_ENABLED=true."
              />
            ) : (
              <div className="overflow-x-auto">
                <table className="min-w-full divide-y divide-slate-200 text-xs">
                  <thead className="bg-slate-50 text-slate-600">
                    <tr>
                      <th className="px-3 py-2 text-left">Job ID</th>
                      <th className="px-3 py-2 text-left">Target</th>
                      <th className="px-3 py-2 text-left">Trigger</th>
                      <th className="px-3 py-2 text-left">Status</th>
                      <th className="px-3 py-2 text-left">Started</th>
                      <th className="px-3 py-2 text-right">URLs (dedup)</th>
                      <th className="px-3 py-2 text-right">OK / Fail / Skip</th>
                      <th className="px-3 py-2 text-right">New / Chg</th>
                      <th className="px-3 py-2 text-right">Draft XLSX</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 bg-white">
                    {data.jobs.map((job) => (
                      <tr key={job.job_id}>
                        <td className="px-3 py-2 font-mono text-slate-800">{job.job_id}</td>
                        <td className="px-3 py-2 text-slate-600">{job.target || 'amd_cpu'}</td>
                        <td className="px-3 py-2 text-slate-600">{job.trigger}</td>
                        <td className="px-3 py-2">
                          <StatusBadge tone={statusTone(job.status)}>
                            {humanizeStatus(job.status)}
                          </StatusBadge>
                        </td>
                        <td className="px-3 py-2 text-slate-600">{formatDateTime(job.started_at)}</td>
                        <td className="px-3 py-2 text-right text-slate-700">
                          {job.urls_deduplicated}/{job.urls_total}
                        </td>
                        <td className="px-3 py-2 text-right text-slate-700">
                          {job.sources_successful} / {job.sources_failed} / {job.sources_skipped}
                        </td>
                        <td className="px-3 py-2 text-right text-slate-700">
                          {job.new_proposals} / {job.changed_proposals}
                        </td>
                        <td className="px-3 py-2 text-right">
                          {job.draft_filename ? (
                            <button
                              type="button"
                              className="btn btn-sm"
                              onClick={() => void handleDownloadDraft(job.job_id)}
                            >
                              Download
                            </button>
                          ) : (
                            <span className="text-slate-400">—</span>
                          )}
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
