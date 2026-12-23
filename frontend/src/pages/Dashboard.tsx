import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { EmptyState } from '../components/common/EmptyState';
import { ErrorAlert } from '../components/common/ErrorAlert';
import { LoadingSkeleton } from '../components/common/LoadingSkeleton';
import { PageHeader, Notice, StatCard } from '../components/common/PageHeader';
import { StatusBadge, statusTone } from '../components/common/StatusBadge';
import { VerificationReasonList } from '../components/common/VerificationBreakdown';
import { errorMessage } from '../services/api';
import { getRecentDiscovery } from '../services/discoverySession';
import { masterlistApi } from '../services/masterlistApi';
import type { DiscoveryJob } from '../types/discovery';
import type { BatchSummary, DashboardMetrics } from '../types/masterlist';
import { formatDateTime, humanizeStatus } from '../utils/format';

interface DashboardData {
  total: number;
  batches: BatchSummary[];
  completeBreakdown: boolean;
  completed: number | null;
  failed: number | null;
  rejected: number | null;
  metrics: DashboardMetrics | null;
  pendingReviews: number | null;
  approvedCorrections: number | null;
  discovery: DiscoveryJob | null;
}

const BREAKDOWN_BATCH_LIMIT = 100;

async function loadDashboard(): Promise<DashboardData> {
  const [firstPage, metrics] = await Promise.all([
    masterlistApi.listBatches(500, 0),
    masterlistApi.getDashboardMetrics(),
  ]);
  const total = firstPage.total;
  const completeList = total <= 500 && firstPage.batches.length === total;

  // Discovery has no aggregate endpoint, so only the most recent run from this
  // session can supply real classification counts.
  const recent = getRecentDiscovery();
  let discovery: DiscoveryJob | null = null;
  if (recent) {
    try {
      discovery = await masterlistApi.getDiscovery(recent.discovery_id);
    } catch {
      discovery = null;
    }
  }

  if (!completeList) {
    return {
      total,
      batches: firstPage.batches.slice(0, 5),
      completeBreakdown: false,
      completed: null,
      failed: null,
      rejected: null,
      metrics,
      pendingReviews: null,
      approvedCorrections: null,
      discovery,
    };
  }

  const completed = firstPage.batches.filter((b) => b.processing_status === 'completed').length;
  const failed = firstPage.batches.filter((b) => b.processing_status === 'failed').length;
  const rejected = firstPage.batches.filter((b) => b.processing_status === 'rejected').length;

  if (total > BREAKDOWN_BATCH_LIMIT) {
    return {
      total,
      batches: firstPage.batches.slice(0, 5),
      completeBreakdown: false,
      completed,
      failed,
      rejected,
      metrics,
      pendingReviews: null,
      approvedCorrections: null,
      discovery,
    };
  }

  const proposalResults = await Promise.allSettled(
    firstPage.batches.map(async (batch) => {
      const [pending, approved] = await Promise.all([
        masterlistApi.listProposals(batch.batch_id, { review_status: 'pending', limit: 1, offset: 0 }),
        masterlistApi.listProposals(batch.batch_id, { review_status: 'approved', limit: 1, offset: 0 }),
      ]);
      return { pending: pending.total, approved: approved.total };
    }),
  );
  const proposalsComplete = proposalResults.every((r) => r.status === 'fulfilled');
  const pendingReviews = proposalsComplete
    ? proposalResults.reduce((sum, result) => (result.status === 'fulfilled' ? sum + result.value.pending : sum), 0)
    : null;
  const approvedCorrections = proposalsComplete
    ? proposalResults.reduce((sum, result) => (result.status === 'fulfilled' ? sum + result.value.approved : sum), 0)
    : null;

  return {
    total,
    batches: firstPage.batches.slice(0, 5),
    completeBreakdown: true,
    completed,
    failed,
    rejected,
    metrics,
    pendingReviews,
    approvedCorrections,
    discovery,
  };
}

function metricValue(value: number | null): string | number {
  return value === null ? 'Not available' : value;
}

export function Dashboard() {
  const [data, setData] = useState<DashboardData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setData(await loadDashboard());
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

  const discovery = data?.discovery ?? null;
  const classCount = (name: string): number | null => {
    if (!discovery) return null;
    return discovery.classification_counts?.[name] ?? 0;
  };
  const existingMatches =
    discovery === null
      ? null
      : (classCount('EXACT_MATCH') ?? 0) + (classCount('NORMALIZED_MATCH') ?? 0);
  const discoveryHint = discovery
    ? `From session discovery ${discovery.discovery_id.slice(0, 8)}…`
    : 'Not available until a discovery runs in this session';

  return (
    <div>
      <PageHeader
        eyebrow="Overview"
        title="MasterList maintenance dashboard"
        description="Discover MasterList entries from analyst exports first, then track official-source verification, SME review, and approved-only exports. Every number comes from a real backend response; nothing is fabricated."
        actions={
          <>
            <Link to="/discover" className="btn btn-primary">
              Discover entries
            </Link>
            <Link to="/upload" className="btn">
              Upload reference list
            </Link>
            <Link to="/batches" className="btn">
              View batches
            </Link>
          </>
        }
      />

      {error ? <ErrorAlert message={error} onRetry={load} /> : null}

      <section aria-labelledby="discovery-heading">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h2 id="discovery-heading" className="text-lg font-semibold text-slate-900">
              MasterList discovery
            </h2>
            <p className="mt-1 max-w-3xl text-sm text-slate-500">
              The primary workflow. These cards reflect the most recent discovery run in this session; there is no
              aggregate discovery API yet, so unavailable totals are shown as not available instead of being invented.
            </p>
          </div>
          {discovery ? (
            <Link to={`/discover/${discovery.discovery_id}`} className="btn">
              View latest discovery result
            </Link>
          ) : null}
        </div>

        <div className="mt-4 grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          <StatCard
            label="Discovery Jobs"
            value="Not available"
            loading={loading}
            hint="No discovery listing or aggregate API yet"
          />
          <StatCard
            label="Existing Matches"
            value={metricValue(existingMatches)}
            loading={loading}
            tone="green"
            hint={discovery ? 'Exact and normalized reference matches' : discoveryHint}
          />
          <StatCard
            label="Possible Aliases"
            value={metricValue(classCount('POSSIBLE_ALIAS'))}
            loading={loading}
            tone="amber"
            hint={discovery ? 'Suggestions only; SME review required' : discoveryHint}
          />
          <StatCard
            label="Possible New Entries"
            value={metricValue(classCount('POSSIBLE_NEW_ENTRY'))}
            loading={loading}
            tone="amber"
            hint={discovery ? 'Provisional; requires official research' : discoveryHint}
          />
          <StatCard
            label="Unresolved Values"
            value={metricValue(classCount('UNRESOLVED'))}
            loading={loading}
            tone="red"
            hint={discovery ? 'Identity conflicts or insufficient context' : discoveryHint}
          />
          <StatCard
            label="Missing Reference Data"
            value={metricValue(classCount('NO_REFERENCE_DATA'))}
            loading={loading}
            tone="red"
            hint={discovery ? 'Missing dependency, not evidence of a new product' : discoveryHint}
          />
        </div>
      </section>

      <section className="mt-8" aria-labelledby="verification-heading">
        <div>
          <h2 id="verification-heading" className="text-lg font-semibold text-slate-900">
            Reference verification
          </h2>
          <p className="mt-1 max-w-3xl text-sm text-slate-500">
            The existing MasterList workflow: upload a reference list, fetch official sources, generate correction
            proposals, record SME decisions, and export approved-only changes.
          </p>
        </div>

        <div className="mt-4 grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          <StatCard label="Total upload batches" value={metricValue(data?.total ?? null)} loading={loading} />
          <StatCard
            label="Completed uploads"
            value={metricValue(data?.completed ?? null)}
            loading={loading}
            tone="green"
            hint={data?.completeBreakdown === false && data.completed === null ? 'Batch list exceeded the page limit' : undefined}
          />
          <StatCard
            label="Failed uploads"
            value={metricValue(data?.failed !== null && data?.failed !== undefined ? (data.failed ?? 0) + (data.rejected ?? 0) : null)}
            loading={loading}
            tone="red"
            hint={
              data?.rejected
                ? `Includes ${data.rejected} validation-rejected upload${data.rejected === 1 ? '' : 's'}`
                : undefined
            }
          />
          <StatCard
            label="Rows uploaded"
            value={metricValue(data?.metrics?.total_entries ?? null)}
            loading={loading}
            hint="Entries across completed batches"
          />
          <StatCard
            label="Ready to verify"
            value={metricValue(data?.metrics?.verifiable_pending ?? null)}
            loading={loading}
            tone="blue"
            hint={
              data?.metrics
                ? `${data.metrics.verified_or_processed} already verified or processed`
                : undefined
            }
          />
          <StatCard
            label="Cannot be verified yet"
            value={metricValue(data?.metrics?.not_verifiable ?? null)}
            loading={loading}
            tone="amber"
            hint={
              data?.metrics ? (
                <VerificationReasonList reasons={data.metrics.not_verifiable_reasons} />
              ) : undefined
            }
          />
          <StatCard
            label="Pending SME reviews"
            value={metricValue(data?.pendingReviews ?? null)}
            loading={loading}
            tone="amber"
          />
          <StatCard
            label="Approved corrections"
            value={metricValue(data?.approvedCorrections ?? null)}
            loading={loading}
            tone="green"
            hint="Only approved corrections can be exported"
          />
        </div>
      </section>

      <div className="mt-6 grid gap-6 lg:grid-cols-3">
        <section className="card lg:col-span-2" aria-labelledby="recent-activity-heading">
          <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4">
            <div>
              <h2 id="recent-activity-heading" className="text-base font-semibold text-slate-900">
                Recent verification uploads
              </h2>
              <p className="text-xs text-slate-500">Latest batches uploaded for reference verification</p>
            </div>
            <Link to="/batches" className="text-sm font-medium text-blue-700 hover:text-blue-800">
              View all
            </Link>
          </div>
          {loading ? (
            <LoadingSkeleton rows={3} label="Loading recent activity" />
          ) : data && data.batches.length > 0 ? (
            <ul className="divide-y divide-slate-100">
              {data.batches.map((batch) => (
                <li key={batch.batch_id} className="flex flex-wrap items-center justify-between gap-3 px-5 py-3">
                  <div className="min-w-0">
                    <Link
                      to={`/batches/${batch.batch_id}`}
                      className="truncate text-sm font-medium text-blue-700 hover:text-blue-800"
                    >
                      {batch.filename}
                    </Link>
                    <p className="text-xs text-slate-500">
                      {batch.list_type || 'Unknown type'} • {batch.row_count} rows • {formatDateTime(batch.upload_timestamp)}
                    </p>
                  </div>
                  <StatusBadge tone={statusTone(batch.processing_status)}>
                    {humanizeStatus(batch.processing_status)}
                  </StatusBadge>
                </li>
              ))}
            </ul>
          ) : (
            <EmptyState
              title="No upload batches yet"
              description="Upload a reference list to begin the verification workflow."
              action={
                <Link to="/upload" className="btn btn-primary">
                  Upload Reference List
                </Link>
              }
            />
          )}
        </section>

        <section className="space-y-4" aria-labelledby="workflow-heading">
          <div className="card card-body">
            <h2 id="workflow-heading" className="text-base font-semibold text-slate-900">
              Discovery workflow
            </h2>
            <ol className="mt-3 space-y-2 text-sm text-slate-600">
              <li>1. Export distinct values from RStudio.</li>
              <li>2. Upload the export on Discover Entries and pick a category.</li>
              <li>3. Review classifications and download the XLSX discovery report.</li>
              <li>4. Resolve missing reference data before treating values as new.</li>
            </ol>
            <p className="mt-3 text-xs text-slate-500">
              Verification continues under Reference Verification: source fetch, proposals, SME review, and export.
            </p>
          </div>
          <Notice tone="warning">
            This is a local POC. Reviewer IDs are request-supplied and unauthenticated, and exports never modify production MongoDB data.
          </Notice>
        </section>
      </div>
    </div>
  );
}
