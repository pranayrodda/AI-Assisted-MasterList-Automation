import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { ErrorAlert } from '../components/common/ErrorAlert';
import { Notice, PageHeader, StatCard } from '../components/common/PageHeader';
import { StatusBadge, statusTone } from '../components/common/StatusBadge';
import { errorMessage } from '../services/api';
import { masterlistApi } from '../services/masterlistApi';
import type {
  CurrentMasterListResponse,
  JobHistoryResponse,
  SourceRegistrySummary,
} from '../types/catalog';
import { formatDateTime, humanizeStatus } from '../utils/format';

interface OverviewData {
  masterlist: CurrentMasterListResponse;
  registry: SourceRegistrySummary;
  pendingCount: number;
  approvedCount: number;
  jobs: JobHistoryResponse;
}

export function Dashboard() {
  const [data, setData] = useState<OverviewData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [masterlist, registry, pending, approved, jobs] = await Promise.all([
        masterlistApi.getCurrentMasterList(1, 0),
        masterlistApi.getRegistrySummary({ limit: 1, offset: 0 }),
        masterlistApi.listCatalogProposals({ review_status: 'pending', limit: 1, offset: 0 }),
        masterlistApi.listCatalogProposals({ review_status: 'approved', limit: 1, offset: 0 }),
        masterlistApi.listJobs(5, 0),
      ]);
      setData({
        masterlist,
        registry,
        pendingCount: pending.total,
        approvedCount: approved.total,
        jobs,
      });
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

  const latestJob = data?.jobs.jobs[0] ?? null;

  return (
    <div>
      <PageHeader
        eyebrow="Source-Driven MasterList"
        title="Dashboard"
        description="Official vendor URLs are fetched on schedule, extracted deterministically, compared against the previous MasterList version, reviewed by an SME, and published as versioned XLSX artifacts."
        actions={
          <>
            <Link to="/pending-updates" className="btn btn-primary">
              Review pending updates
            </Link>
            <Link to="/masterlist" className="btn">
              Open MasterList
            </Link>
          </>
        }
      />

      {error ? <ErrorAlert message={error} onRetry={load} /> : null}

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard
          label="Published version"
          value={
            loading
              ? ''
              : data?.masterlist.published && data.masterlist.version !== null
                ? `v${data.masterlist.version}`
                : 'Not published'
          }
          loading={loading}
          tone={data?.masterlist.published ? 'green' : 'amber'}
          hint={data?.masterlist ? `${data.masterlist.total_rows} rows` : undefined}
        />
        <StatCard
          label="Pending SME updates"
          value={loading ? '' : (data?.pendingCount ?? 'Not available')}
          loading={loading}
          tone="amber"
          hint={data ? `${data.approvedCount} approved ready to publish` : undefined}
        />
        <StatCard
          label="Official sources"
          value={loading ? '' : (data?.registry.allowlisted ?? 'Not available')}
          loading={loading}
          tone="blue"
          hint={data ? `${data.registry.blocked} blocked • ${data.registry.total} total` : undefined}
        />
        <StatCard
          label="Daily schedule"
          value={loading ? '' : (data?.jobs.scheduler.schedule ?? 'Not available')}
          loading={loading}
          hint={
            data?.jobs.scheduler
              ? `${data.jobs.scheduler.enabled ? 'Enabled' : 'Disabled'} (${data.jobs.scheduler.timezone})`
              : undefined
          }
        />
      </div>

      <div className="mt-6 grid gap-6 lg:grid-cols-3">
        <section className="card lg:col-span-2" aria-labelledby="latest-job-heading">
          <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4">
            <div>
              <h2 id="latest-job-heading" className="text-base font-semibold text-slate-900">
                Latest discovery job
              </h2>
              <p className="text-xs text-slate-500">Scheduled &amp; manual execution summary</p>
            </div>
            <Link to="/job-history" className="text-sm font-medium text-blue-700 hover:text-blue-800">
              View history
            </Link>
          </div>
          {latestJob ? (
            <div className="space-y-3 p-5 text-sm">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-mono text-xs text-slate-700">{latestJob.job_id}</span>
                <StatusBadge tone={statusTone(latestJob.status)}>
                  {humanizeStatus(latestJob.status)}
                </StatusBadge>
              </div>
              <p className="text-xs text-slate-500">
                Trigger: {latestJob.trigger} • Started {formatDateTime(latestJob.started_at)}
              </p>
              <div className="grid gap-3 sm:grid-cols-3">
                <div className="rounded-lg bg-slate-50 p-3">
                  <p className="text-xs text-slate-500">Products discovered</p>
                  <p className="text-lg font-semibold text-slate-900">{latestJob.products_discovered}</p>
                </div>
                <div className="rounded-lg bg-slate-50 p-3">
                  <p className="text-xs text-slate-500">New / Changed</p>
                  <p className="text-lg font-semibold text-slate-900">
                    {latestJob.new_proposals} / {latestJob.changed_proposals}
                  </p>
                </div>
                <div className="rounded-lg bg-slate-50 p-3">
                  <p className="text-xs text-slate-500">Sources OK / Fail</p>
                  <p className="text-lg font-semibold text-slate-900">
                    {latestJob.sources_successful} / {latestJob.sources_failed}
                  </p>
                </div>
              </div>
            </div>
          ) : (
            <div className="p-5 text-sm text-slate-500">
              No discovery jobs have run yet. Open{' '}
              <Link to="/job-history" className="text-blue-700 hover:underline">
                Job History
              </Link>{' '}
              to run one manually.
            </div>
          )}
        </section>

        <section className="space-y-4">
          <div className="card card-body">
            <h2 className="text-base font-semibold text-slate-900">Workflow</h2>
            <ol className="mt-3 space-y-2 text-sm text-slate-600">
              <li>1. Fetch approved official vendor URLs on schedule.</li>
              <li>2. Extract specs deterministically and keep MasterList schema.</li>
              <li>3. Compare with previous published version; preserve missing values.</li>
              <li>4. Review new/changed proposals in Pending Updates.</li>
              <li>5. Explicitly confirm publishing a new XLSX version.</li>
            </ol>
          </div>
          <Notice tone="warning">
            Local POC only. No production writes, no auto-publication, no LLM-based factual decisions.
          </Notice>
        </section>
      </div>
    </div>
  );
}
