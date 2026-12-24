import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { EmptyState } from '../components/common/EmptyState';
import { ErrorAlert } from '../components/common/ErrorAlert';
import { LoadingSkeleton } from '../components/common/LoadingSkeleton';
import { PageHeader, StatCard } from '../components/common/PageHeader';
import { StatusBadge, statusTone } from '../components/common/StatusBadge';
import { errorMessage } from '../services/api';
import { masterlistApi } from '../services/masterlistApi';
import type { SourceRegistryRow, SourceRegistrySummary } from '../types/catalog';
import { safeExternalUrl, truncate } from '../utils/format';

const CLI_COMMAND = 'python backend/run_catalog_report.py';

function BreakdownCard({ title, counts }: { title: string; counts: Record<string, number> }) {
  const entries = Object.entries(counts);
  return (
    <div className="card card-body">
      <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">{title}</h3>
      {entries.length === 0 ? (
        <p className="mt-2 text-sm text-slate-400">—</p>
      ) : (
        <ul className="mt-2 space-y-1 text-sm text-slate-700">
          {entries.map(([key, count]) => (
            <li key={key} className="flex items-center justify-between gap-3">
              <span className="break-all">{key}</span>
              <span className="font-semibold tabular-nums">{count}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function sourceUrlCell(url: string) {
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

function sourceRowValue(value: string | null) {
  return value ? <span className="break-all">{value}</span> : <span className="text-slate-400">—</span>;
}

export function SourceRegistryPage() {
  const [summary, setSummary] = useState<SourceRegistrySummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setSummary(await masterlistApi.getRegistrySummary({ limit: 500, offset: 0 }));
    } catch (err) {
      setError(errorMessage(err));
      setSummary(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const rows: SourceRegistryRow[] = summary?.sources ?? [];

  return (
    <div>
      <PageHeader
        eyebrow="Catalog Discovery"
        title="Source registry"
        description="Read-only inventory of every official source referenced by uploaded reference lists and configured catalogs. Non-allowlisted sources are recorded as blocked and are never fetched."
        actions={
          <Link to="/catalog-report" className="btn">
            Catalog report
          </Link>
        }
      />

      {error ? <ErrorAlert message={error} onRetry={load} /> : null}

      {loading ? (
        <LoadingSkeleton rows={4} label="Loading source registry" />
      ) : error ? null : !summary || summary.total === 0 ? (
        <EmptyState
          title="No run yet"
          description={
            <>
              Run the catalog discovery CLI to seed the source registry:
              <code className="mt-2 block rounded bg-slate-100 px-3 py-1.5 text-xs text-slate-700">
                {CLI_COMMAND}
              </code>
            </>
          }
        />
      ) : (
        <>
          <section aria-labelledby="totals-heading">
            <h2 id="totals-heading" className="sr-only">
              Registry totals
            </h2>
            <div className="grid gap-4 sm:grid-cols-3">
              <StatCard label="Total sources" value={summary.total} />
              <StatCard label="Allowlisted" value={summary.allowlisted} tone="green" />
              <StatCard
                label="Blocked"
                value={summary.blocked}
                tone="red"
                hint="Recorded and never fetched"
              />
            </div>
          </section>

          <section className="mt-8" aria-labelledby="breakdowns-heading">
            <h2 id="breakdowns-heading" className="text-lg font-semibold text-slate-900">
              Breakdowns
            </h2>
            <div className="mt-4 grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
              <BreakdownCard title="By domain" counts={summary.by_domain} />
              <BreakdownCard title="By kind" counts={summary.by_kind} />
              <BreakdownCard title="By status" counts={summary.by_status} />
              <BreakdownCard title="By list type" counts={summary.by_list_type} />
              <BreakdownCard title="By extractor" counts={summary.by_extractor} />
              <BreakdownCard title="By blocked reason" counts={summary.by_block_reason} />
            </div>
          </section>

          <section className="mt-8" aria-labelledby="sources-heading">
            <h2 id="sources-heading" className="text-lg font-semibold text-slate-900">
              Sources
            </h2>
            <p className="mt-1 max-w-3xl text-sm text-slate-500">
              Showing {rows.length} of {summary.total} registered sources.
            </p>
            <div className="table-wrap mt-4">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>URL</th>
                    <th>Domain</th>
                    <th>Kind</th>
                    <th>List type</th>
                    <th>Status</th>
                    <th>Extractor</th>
                    <th>Blocked reason</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => (
                    <tr key={`${row.url}-${row.list_type ?? ''}`}>
                      <td>{sourceUrlCell(row.url)}</td>
                      <td className="whitespace-nowrap">{row.domain}</td>
                      <td className="whitespace-nowrap">{row.kind}</td>
                      <td className="whitespace-nowrap">{sourceRowValue(row.list_type)}</td>
                      <td className="whitespace-nowrap">
                        <StatusBadge tone={statusTone(row.status)}>{row.status}</StatusBadge>
                      </td>
                      <td className="whitespace-nowrap">{sourceRowValue(row.extractor)}</td>
                      <td className="whitespace-nowrap">{sourceRowValue(row.block_reason)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}
    </div>
  );
}
