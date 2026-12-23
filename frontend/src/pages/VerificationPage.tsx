import { useCallback, useEffect, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { ErrorAlert } from '../components/common/ErrorAlert';
import { Notice, PageHeader } from '../components/common/PageHeader';
import { StatusBadge, statusTone } from '../components/common/StatusBadge';
import {
  VerificationBreakdownSummary,
  hasVerifiableRows,
  verificationUnavailableExplanation,
} from '../components/common/VerificationBreakdown';
import { errorMessage } from '../services/api';
import { masterlistApi } from '../services/masterlistApi';
import type { AnalysisResponse, BatchDetail, FetchJob } from '../types/masterlist';
import { formatDateTime, humanizeStatus } from '../utils/format';

const POLL_INTERVAL_MS = 1500;
const ACTIVE_JOB_STATUSES = new Set(['queued', 'processing']);

export function VerificationPage() {
  const { batchId = '' } = useParams();
  const [searchParams, setSearchParams] = useSearchParams();
  const jobIdFromUrl = searchParams.get('job_id') ?? '';
  const [job, setJob] = useState<FetchJob | null>(null);
  const [refresh, setRefresh] = useState(false);
  const [starting, setStarting] = useState(false);
  const [loadingJob, setLoadingJob] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pollError, setPollError] = useState<string | null>(null);
  const [analyzing, setAnalyzing] = useState(false);
  const [analyzeError, setAnalyzeError] = useState<string | null>(null);
  const [analysis, setAnalysis] = useState<AnalysisResponse | null>(null);
  const [batch, setBatch] = useState<BatchDetail | null>(null);

  const setJobId = useCallback(
    (jobId: string) => {
      const next = new URLSearchParams(searchParams);
      if (jobId) next.set('job_id', jobId);
      else next.delete('job_id');
      setSearchParams(next, { replace: true });
    },
    [searchParams, setSearchParams],
  );

  useEffect(() => {
    if (!batchId) return;
    let cancelled = false;
    masterlistApi
      .getBatch(batchId)
      .then((result) => {
        if (!cancelled) setBatch(result);
      })
      .catch(() => {
        if (!cancelled) setBatch(null);
      });
    return () => {
      cancelled = true;
    };
  }, [batchId]);

  useEffect(() => {
    if (!jobIdFromUrl) {
      setJob(null);
      return;
    }
    let cancelled = false;
    setLoadingJob(true);
    setPollError(null);
    masterlistApi
      .getFetchJob(jobIdFromUrl)
      .then((result) => {
        if (!cancelled) setJob(result);
      })
      .catch((err) => {
        if (!cancelled) {
          setPollError(errorMessage(err));
          setJob(null);
        }
      })
      .finally(() => {
        if (!cancelled) setLoadingJob(false);
      });
    return () => {
      cancelled = true;
    };
  }, [jobIdFromUrl]);

  useEffect(() => {
    if (!jobIdFromUrl || !job || !ACTIVE_JOB_STATUSES.has(job.status)) return;
    let cancelled = false;
    let timer: number | undefined;
    const poll = async () => {
      try {
        const next = await masterlistApi.getFetchJob(jobIdFromUrl);
        if (cancelled) return;
        setJob(next);
        if (ACTIVE_JOB_STATUSES.has(next.status)) {
          timer = window.setTimeout(poll, POLL_INTERVAL_MS);
        }
      } catch (err) {
        if (!cancelled) setPollError(errorMessage(err));
      }
    };
    timer = window.setTimeout(poll, POLL_INTERVAL_MS);
    return () => {
      cancelled = true;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [jobIdFromUrl, job]);

  const startVerification = async () => {
    if (starting) return;
    setStarting(true);
    setError(null);
    setPollError(null);
    setAnalysis(null);
    setAnalyzeError(null);
    try {
      const started = await masterlistApi.startSourceFetch(batchId, refresh);
      const queuedJob: FetchJob = {
        job_id: started.job_id,
        batch_id: batchId,
        status: started.status,
        total_sources: started.total_sources,
        completed: 0,
        failed: 0,
        cached: 0,
        error_summary: {},
      };
      setJob(queuedJob);
      setJobId(started.job_id);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setStarting(false);
    }
  };

  const triggerAnalysis = async () => {
    if (analyzing) return;
    setAnalyzing(true);
    setAnalyzeError(null);
    setAnalysis(null);
    try {
      setAnalysis(await masterlistApi.analyzeBatch(batchId));
    } catch (err) {
      setAnalyzeError(errorMessage(err));
    } finally {
      setAnalyzing(false);
    }
  };

  const totalSources = job?.total_sources ?? 0;
  const progressed = (job?.completed ?? 0) + (job?.failed ?? 0) + (job?.cached ?? 0);
  const percent = totalSources > 0 ? Math.min(100, Math.round((progressed / totalSources) * 100)) : 0;
  const isActive = job ? ACTIVE_JOB_STATUSES.has(job.status) : false;
  const errorEntries = Object.entries(job?.error_summary ?? {});
  const breakdown = batch?.verification_breakdown;
  const canStartVerification = hasVerifiableRows(breakdown);
  const unavailableExplanation =
    breakdown && !canStartVerification
      ? verificationUnavailableExplanation(breakdown)
      : null;

  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader
        eyebrow="Step 2"
        title="Official source verification"
        description="Queue allowlisted official product-page fetches for this batch. Fetching runs as a backend background job and stores immutable evidence snapshots."
        actions={
          <Link to={`/batches/${batchId}`} className="btn">
            Back to batch
          </Link>
        }
      />

      <div className="space-y-6">
        <section className="card card-body">
          <h2 className="text-base font-semibold text-slate-900">Start verification</h2>
          <p className="mt-1 text-sm text-slate-500">
            Uses source URLs from uploaded entries. URLs outside the configured official-domain allowlist are rejected safely.
          </p>
          {unavailableExplanation ? (
            <div className="mt-4">
              <Notice tone="warning">{unavailableExplanation}</Notice>
            </div>
          ) : null}
          <div className="mt-4 flex flex-wrap items-center gap-4">
            <label className="inline-flex items-center gap-2 text-sm text-slate-700">
              <input
                type="checkbox"
                checked={refresh}
                onChange={(event) => setRefresh(event.target.checked)}
                className="h-4 w-4 rounded border-slate-300"
              />
              Bypass cached snapshots (refresh)
            </label>
            <button
              type="button"
              className="btn btn-primary"
              onClick={startVerification}
              disabled={starting || isActive || !canStartVerification}
            >
              {starting ? 'Queueing…' : isActive ? 'Verification in progress' : 'Start source verification'}
            </button>
          </div>
          {error ? <div className="mt-4"><ErrorAlert message={error} onRetry={startVerification} /></div> : null}
        </section>

        {breakdown ? (
          <section className="card card-body" aria-labelledby="verification-breakdown-heading">
            <h2 id="verification-breakdown-heading" className="text-base font-semibold text-slate-900">
              Verification breakdown
            </h2>
            <p className="mt-1 text-sm text-slate-500">
              Per-entry readiness for {batch?.filename ?? 'this batch'}.
            </p>
            <div className="mt-4">
              <VerificationBreakdownSummary breakdown={breakdown} />
            </div>
          </section>
        ) : null}

        {loadingJob && !job ? (
          <div className="card card-body text-sm text-slate-500">Loading fetch job…</div>
        ) : null}

        {pollError ? <ErrorAlert title="Fetch job could not be refreshed" message={pollError} /> : null}

        {job ? (
          <section className="card card-body" aria-labelledby="fetch-job-heading">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <h2 id="fetch-job-heading" className="text-base font-semibold text-slate-900">
                  Fetch job
                </h2>
                <p className="mt-1 break-all font-mono text-xs text-slate-500">Job ID: {job.job_id}</p>
              </div>
              <StatusBadge tone={statusTone(job.status)}>{humanizeStatus(job.status)}</StatusBadge>
            </div>

            <div className="mt-5 grid gap-4 sm:grid-cols-4">
              <div className="rounded-lg bg-slate-50 p-3">
                <p className="text-xs font-semibold uppercase text-slate-500">Total sources</p>
                <p className="mt-1 text-2xl font-bold text-slate-900">{job.total_sources}</p>
              </div>
              <div className="rounded-lg bg-emerald-50 p-3">
                <p className="text-xs font-semibold uppercase text-emerald-700">Completed</p>
                <p className="mt-1 text-2xl font-bold text-emerald-800">{job.completed}</p>
              </div>
              <div className="rounded-lg bg-red-50 p-3">
                <p className="text-xs font-semibold uppercase text-red-700">Failed</p>
                <p className="mt-1 text-2xl font-bold text-red-800">{job.failed}</p>
              </div>
              <div className="rounded-lg bg-blue-50 p-3">
                <p className="text-xs font-semibold uppercase text-blue-700">Cached</p>
                <p className="mt-1 text-2xl font-bold text-blue-800">{job.cached}</p>
              </div>
            </div>

            <div className="mt-5">
              <div className="mb-1 flex justify-between text-xs text-slate-500">
                <span>Progress</span>
                <span>{percent}%</span>
              </div>
              <div className="h-2 overflow-hidden rounded-full bg-slate-200" role="progressbar" aria-valuenow={percent} aria-valuemin={0} aria-valuemax={100}>
                <div className="h-full rounded-full bg-blue-600 transition-all" style={{ width: `${percent}%` }} />
              </div>
              <p className="mt-2 text-xs text-slate-500">
                Status is polled every {POLL_INTERVAL_MS / 1000} seconds while active and stops when the job completes or fails.
                {job.completed_at ? ` Completed at ${formatDateTime(job.completed_at)}.` : ''}
              </p>
            </div>

            {job.failure_reason ? (
              <div className="mt-4">
                <Notice tone="danger">Job failure reason: {humanizeStatus(job.failure_reason)}</Notice>
              </div>
            ) : null}

            {errorEntries.length > 0 ? (
              <div className="mt-4">
                <Notice tone="warning">
                  <p className="font-semibold">Safe error summary</p>
                  <ul className="mt-1 list-inside list-disc space-y-1 text-xs">
                    {errorEntries.map(([category, count]) => (
                      <li key={category}>
                        {humanizeStatus(category)}: {count}
                      </li>
                    ))}
                  </ul>
                </Notice>
              </div>
            ) : null}
          </section>
        ) : null}

        {job?.status === 'completed' ? (
          <section className="card card-body" aria-labelledby="analysis-heading">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <h2 id="analysis-heading" className="text-base font-semibold text-slate-900">
                  Specification analysis
                </h2>
                <p className="mt-1 text-sm text-slate-500">
                  Extract supported AMD CPU attributes from stored snapshots and create evidence-backed proposals. Analysis does not fetch the network.
                </p>
              </div>
              <button
                type="button"
                className="btn btn-primary"
                onClick={triggerAnalysis}
                disabled={analyzing}
              >
                {analyzing ? 'Analyzing…' : 'Trigger analysis'}
              </button>
            </div>
            {analyzeError ? <div className="mt-4"><ErrorAlert message={analyzeError} onRetry={triggerAnalysis} /></div> : null}
            {analysis ? (
              <div className="mt-4 rounded-lg border border-emerald-200 bg-emerald-50 p-4 text-sm text-emerald-900">
                <p className="font-semibold">Analysis status: {humanizeStatus(analysis.status)}</p>
                <dl className="mt-3 grid gap-2 sm:grid-cols-3">
                  <div><dt className="text-xs uppercase">Entries total</dt><dd className="font-semibold">{analysis.entries_total}</dd></div>
                  <div><dt className="text-xs uppercase">Entries analyzed</dt><dd className="font-semibold">{analysis.entries_analyzed}</dd></div>
                  <div><dt className="text-xs uppercase">Entries skipped</dt><dd className="font-semibold">{analysis.entries_skipped}</dd></div>
                  <div><dt className="text-xs uppercase">Snapshots used</dt><dd className="font-semibold">{analysis.snapshots_used}</dd></div>
                  <div><dt className="text-xs uppercase">Proposals created</dt><dd className="font-semibold">{analysis.proposals_created}</dd></div>
                  <div><dt className="text-xs uppercase">Proposals existing</dt><dd className="font-semibold">{analysis.proposals_existing}</dd></div>
                </dl>
                {Object.keys(analysis.skip_reasons ?? {}).length > 0 ? (
                  <p className="mt-3 text-xs">
                    Skip reasons:{' '}
                    {Object.entries(analysis.skip_reasons)
                      .map(([reason, count]) => `${humanizeStatus(reason)} (${count})`)
                      .join(', ')}
                  </p>
                ) : null}
                <div className="mt-4 flex flex-wrap gap-2">
                  <Link to={`/batches/${batchId}/proposals`} className="btn btn-sm btn-primary">
                    View correction proposals
                  </Link>
                  <Link to={`/batches/${batchId}/review`} className="btn btn-sm">
                    Open SME review
                  </Link>
                </div>
              </div>
            ) : null}
          </section>
        ) : null}

        {job?.status === 'failed' ? (
          <Notice tone="danger">
            Source fetching failed. You can retry verification; analysis is enabled after a completed fetch job.
          </Notice>
        ) : null}
      </div>
    </div>
  );
}
