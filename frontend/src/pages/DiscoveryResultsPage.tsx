import { useCallback, useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { EmptyState } from '../components/common/EmptyState';
import { ErrorAlert } from '../components/common/ErrorAlert';
import { LoadingSkeleton } from '../components/common/LoadingSkeleton';
import { Notice, PageHeader, StatCard } from '../components/common/PageHeader';
import {
  StatusBadge,
  discoveryLabel,
  discoveryTone,
  statusTone,
} from '../components/common/StatusBadge';
import { errorMessage, getErrorStatus } from '../services/api';
import { rememberDiscovery } from '../services/discoverySession';
import { masterlistApi } from '../services/masterlistApi';
import { DISCOVERY_CLASSIFICATIONS, type DiscoveryJob } from '../types/discovery';
import {
  formatDateTime,
  humanizeStatus,
  triggerBlobDownload,
} from '../utils/format';

function referenceTone(status?: string | null) {
  if (status === 'available') return 'green' as const;
  if (status === 'partial') return 'amber' as const;
  if (status === 'missing') return 'red' as const;
  return 'neutral' as const;
}

function countFor(job: DiscoveryJob, classification: string): number {
  return job.classification_counts?.[classification] ?? 0;
}

export function DiscoveryResultsPage() {
  const { discoveryId = '' } = useParams();
  const [job, setJob] = useState<DiscoveryJob | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notFound, setNotFound] = useState(false);

  const [downloading, setDownloading] = useState(false);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const [downloadSuccess, setDownloadSuccess] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    setNotFound(false);
    try {
      const result = await masterlistApi.getDiscovery(discoveryId);
      setJob(result);
      rememberDiscovery(result);
    } catch (err) {
      setJob(null);
      if (getErrorStatus(err) === 404) {
        setNotFound(true);
      } else {
        setError(errorMessage(err));
      }
    } finally {
      setLoading(false);
    }
  }, [discoveryId]);

  useEffect(() => {
    void load();
  }, [load]);

  const downloadReport = async () => {
    if (downloading) return;
    setDownloading(true);
    setDownloadError(null);
    setDownloadSuccess(null);
    try {
      const { blob, filename } = await masterlistApi.downloadDiscoveryReport(discoveryId);
      triggerBlobDownload(blob, filename);
      setDownloadSuccess(`Download started: ${filename}`);
    } catch (err) {
      setDownloadError(errorMessage(err));
    } finally {
      setDownloading(false);
    }
  };

  const header = (
    <PageHeader
      eyebrow="Discovery results"
      title="Discovery results"
      description="Classifications compare the analyst export with the configured MasterList reference baseline. Results are triage suggestions, not verified MasterList changes."
      actions={
        <>
          <Link to="/discover" className="btn btn-primary">
            New discovery
          </Link>
          <Link to="/discover/history" className="btn">
            Discovery History
          </Link>
        </>
      }
    />
  );

  if (loading) {
    return (
      <div className="mx-auto max-w-5xl">
        {header}
        <LoadingSkeleton rows={4} label="Loading discovery result" />
      </div>
    );
  }

  if (notFound) {
    return (
      <div className="mx-auto max-w-5xl">
        {header}
        <div className="card">
          <EmptyState
            title="Discovery result not found"
            description={`No discovery job exists for ${discoveryId}. Discovery history is not stored in the browser; run a new discovery to start again.`}
            action={
              <Link to="/discover" className="btn btn-primary">
                Discover entries
              </Link>
            }
          />
        </div>
      </div>
    );
  }

  if (error || !job) {
    return (
      <div className="mx-auto max-w-5xl">
        {header}
        <ErrorAlert message={error ?? 'The discovery result could not be loaded.'} onRetry={load} />
      </div>
    );
  }

  const completed = job.status === 'completed';
  const reference = job.reference;
  const referenceStatus = reference?.status ?? job.reference_status;
  const approvalStatus = reference?.approval_status ?? 'approval_not_verified';
  const missingReferenceData =
    countFor(job, 'NO_REFERENCE_DATA') > 0 || referenceStatus === 'missing';
  const sourceFiles = reference?.source_files ?? [];

  return (
    <div className="mx-auto max-w-5xl">
      {header}

      <div className="space-y-6">
        <section className="card card-body" aria-labelledby="discovery-metadata-heading">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h2 id="discovery-metadata-heading" className="text-base font-semibold text-slate-900">
                Discovery job
              </h2>
              <p className="mt-1 break-all font-mono text-xs text-slate-500">{job.discovery_id}</p>
            </div>
            <StatusBadge tone={statusTone(job.status)}>
              {humanizeStatus(job.status)}
            </StatusBadge>
          </div>
          <dl className="mt-4 grid gap-3 text-sm sm:grid-cols-2 lg:grid-cols-3">
            <div>
              <dt className="text-xs uppercase tracking-wide text-slate-500">Category</dt>
              <dd className="mt-1 font-medium text-slate-900">{job.category ?? 'Not available'}</dd>
            </div>
            <div>
              <dt className="text-xs uppercase tracking-wide text-slate-500">Field name</dt>
              <dd className="mt-1 font-medium text-slate-900">{job.field_name ?? 'Not available'}</dd>
            </div>
            <div>
              <dt className="text-xs uppercase tracking-wide text-slate-500">Input file</dt>
              <dd className="mt-1 break-all font-medium text-slate-900">{job.filename ?? 'Not available'}</dd>
            </div>
            <div>
              <dt className="text-xs uppercase tracking-wide text-slate-500">Input format</dt>
              <dd className="mt-1 font-medium text-slate-900">{job.input_format ?? 'Not available'}</dd>
            </div>
            <div>
              <dt className="text-xs uppercase tracking-wide text-slate-500">Created</dt>
              <dd className="mt-1 font-medium text-slate-900">{formatDateTime(job.created_at)}</dd>
            </div>
            <div>
              <dt className="text-xs uppercase tracking-wide text-slate-500">Junk rules version</dt>
              <dd className="mt-1 font-medium text-slate-900">{job.junk_rules_version ?? 'Not available'}</dd>
            </div>
          </dl>
        </section>

        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <StatCard
            label="Total input rows"
            value={job.input_summary?.total_input_rows ?? 'Not available'}
          />
          <StatCard
            label="Distinct values"
            value={job.input_summary?.distinct_value_count ?? 'Not available'}
          />
          <StatCard
            label="Total affected frequency"
            value={job.total_affected_frequency ?? 'Not available'}
            hint="Records represented by the uploaded values"
          />
          <StatCard
            label="Registry version"
            value={job.category_registry_version ?? 'Not available'}
          />
        </div>

        <section className="card" aria-labelledby="classification-heading">
          <div className="border-b border-slate-200 px-5 py-4">
            <h2 id="classification-heading" className="text-base font-semibold text-slate-900">
              Classification summary
            </h2>
            <p className="text-xs text-slate-500">
              Counts are distinct values per classification, matching the generated discovery report.
            </p>
          </div>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Classification</th>
                  <th scope="col">Status</th>
                  <th scope="col" className="text-right">Values</th>
                </tr>
              </thead>
              <tbody>
                {DISCOVERY_CLASSIFICATIONS.map((classification) => (
                  <tr key={classification}>
                    <td className="font-mono text-xs text-slate-500">{classification}</td>
                    <td>
                      <StatusBadge tone={discoveryTone(classification)} title={classification}>
                        {discoveryLabel(classification)}
                      </StatusBadge>
                    </td>
                    <td className="text-right font-semibold text-slate-900">
                      {countFor(job, classification)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <section className="card card-body space-y-3" aria-labelledby="reference-heading">
          <div>
            <h2 id="reference-heading" className="text-base font-semibold text-slate-900">
              Reference availability
            </h2>
            <p className="text-xs text-slate-500">
              The existing MasterList workbooks are the reference baseline for this comparison.
            </p>
          </div>
          <dl className="grid gap-3 text-sm sm:grid-cols-2">
            <div>
              <dt className="text-xs uppercase tracking-wide text-slate-500">Reference source</dt>
              <dd className="mt-1 font-medium text-slate-900">{reference?.source ?? 'Not available'}</dd>
            </div>
            <div>
              <dt className="text-xs uppercase tracking-wide text-slate-500">Reference status</dt>
              <dd className="mt-1">
                <StatusBadge tone={referenceTone(referenceStatus)}>
                  {referenceStatus ? humanizeStatus(referenceStatus) : 'Not available'}
                </StatusBadge>
              </dd>
            </div>
            <div className="sm:col-span-2">
              <dt className="text-xs uppercase tracking-wide text-slate-500">Reference workbook / source files</dt>
              <dd className="mt-1">
                {sourceFiles.length > 0 ? (
                  <ul className="list-inside list-disc font-medium text-slate-900">
                    {sourceFiles.map((item) => (
                      <li key={item} className="break-all">{item}</li>
                    ))}
                  </ul>
                ) : (
                  <span className="font-medium text-slate-900">Not available</span>
                )}
              </dd>
            </div>
            <div>
              <dt className="text-xs uppercase tracking-wide text-slate-500">Reference approval status</dt>
              <dd className="mt-1">
                <StatusBadge tone="amber" title="Reference workbooks carry no approval metadata">
                  {humanizeStatus(approvalStatus)}
                </StatusBadge>
              </dd>
            </div>
            <div>
              <dt className="text-xs uppercase tracking-wide text-slate-500">Reference entries</dt>
              <dd className="mt-1 font-medium text-slate-900">
                {reference ? `${reference.candidate_count} candidate values, ${reference.alias_count} aliases` : 'Not available'}
              </dd>
            </div>
          </dl>

          <Notice tone="warning">
            <p className="font-semibold">Reference approval is not verified</p>
            <p className="mt-1">
              Configured workbooks carry no approval metadata, so every reference is reported as
              {' '}<code>approval_not_verified</code>. Do not treat these values as SME-approved; approval is a
              separate SME workflow.
            </p>
          </Notice>

          {missingReferenceData ? (
            <Notice tone="warning">
              <p className="font-semibold">Missing reference data</p>
              <p className="mt-1">
                <code>NO_REFERENCE_DATA</code> means no usable reference workbook was available for this category.
                The values were not compared, and this is not evidence that a product is new. Configure the reference
                baseline and run the discovery again before treating these values as candidates.
              </p>
            </Notice>
          ) : null}
        </section>

        <Notice tone="info">
          <p className="font-semibold">Provisional classifications</p>
          <p className="mt-1">
            Possible aliases are suggestions only. Possible new entries are provisional. A fuzzy candidate is never a
            verified match, and no discovery result updates the MasterList or creates a correction proposal.
          </p>
        </Notice>

        <section className="card card-body" aria-labelledby="report-heading">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 id="report-heading" className="text-base font-semibold text-slate-900">
                Discovery report
              </h2>
              <p className="mt-1 text-sm text-slate-500">
                The generated XLSX report contains the summary, discovery results, and unmatched priorities.
              </p>
              <p className="mt-1 text-xs text-slate-500">
                Report reference: <span className="break-all font-mono">{job.report_reference ?? 'Not available'}</span>
              </p>
            </div>
            <div className="flex items-center gap-3">
              <StatusBadge tone={completed ? 'green' : 'amber'}>
                {completed ? 'Report available' : 'Report not available'}
              </StatusBadge>
              <button
                type="button"
                className="btn btn-primary"
                onClick={downloadReport}
                disabled={!completed || downloading}
              >
                {downloading ? 'Downloading…' : 'Download XLSX report'}
              </button>
            </div>
          </div>
          {completed ? (
            <p className="mt-3 text-xs text-slate-500">
              The file is downloaded as generated; the browser does not modify the report.
            </p>
          ) : (
            <p className="mt-3 text-xs text-slate-500">
              The report becomes available only when processing status is completed.
            </p>
          )}
          {downloadError ? (
            <div className="mt-3">
              <ErrorAlert title="Download failed" message={downloadError} />
            </div>
          ) : null}
          {downloadSuccess ? (
            <p className="mt-3 text-sm font-medium text-emerald-700">{downloadSuccess}</p>
          ) : null}
        </section>
      </div>
    </div>
  );
}
