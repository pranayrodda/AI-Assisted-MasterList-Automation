import { Link } from 'react-router-dom';
import { EmptyState } from '../components/common/EmptyState';
import { Notice, PageHeader } from '../components/common/PageHeader';
import { getRecentDiscovery } from '../services/discoverySession';
import { formatDateTime } from '../utils/format';

export function DiscoveryHistoryPage() {
  const recent = getRecentDiscovery();

  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader
        eyebrow="Primary workflow"
        title="Discovery History"
        description="Review previous analyst-export discovery runs."
        actions={
          <Link to="/discover" className="btn btn-primary">
            Discover entries
          </Link>
        }
      />

      <div className="space-y-6">
        <section className="card card-body" aria-labelledby="history-api-heading">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h2 id="history-api-heading" className="text-base font-semibold text-slate-900">
                History API not available yet
              </h2>
              <p className="mt-1 max-w-2xl text-sm text-slate-600">
                The backend currently exposes only the discovery upload, single-result, and report download
                endpoints. There is no discovery listing endpoint, so this page does not invent or display
                historical jobs. Persisted discovery history arrives with a later backend task.
              </p>
            </div>
            <span className="rounded-full bg-slate-100 px-3 py-1 text-xs font-semibold text-slate-600 ring-1 ring-inset ring-slate-200">
              Not available
            </span>
          </div>
          <div className="mt-4 rounded-lg border border-slate-200 bg-slate-50 p-4 text-sm text-slate-600">
            <p className="font-semibold text-slate-800">Discovery endpoints available today</p>
            <ul className="mt-2 space-y-1 font-mono text-xs text-slate-600">
              <li>POST /masterlist/discovery/upload</li>
              <li>GET&nbsp; /masterlist/discovery/{'{discovery_id}'}</li>
              <li>GET&nbsp; /masterlist/discovery/{'{discovery_id}'}/download</li>
            </ul>
          </div>
        </section>

        <section className="card" aria-labelledby="recent-discovery-heading">
          <div className="border-b border-slate-200 px-5 py-4">
            <h2 id="recent-discovery-heading" className="text-base font-semibold text-slate-900">
              Most recent discovery in this session
            </h2>
            <p className="text-xs text-slate-500">
              Kept in browser memory only for the current session; it is not saved to local or session storage.
            </p>
          </div>
          {recent ? (
            <div className="flex flex-wrap items-center justify-between gap-3 px-5 py-4">
              <div className="min-w-0">
                <p className="break-all font-mono text-xs text-slate-600">{recent.discovery_id}</p>
                <p className="mt-1 text-sm text-slate-600">
                  {recent.category ?? 'Unknown category'}
                  {recent.filename ? ` • ${recent.filename}` : ''}
                  {recent.created_at ? ` • ${formatDateTime(recent.created_at)}` : ''}
                </p>
              </div>
              <Link to={`/discover/${recent.discovery_id}`} className="btn btn-primary">
                Open latest result
              </Link>
            </div>
          ) : (
            <EmptyState
              title="No discovery run in this session"
              description="Run a discovery, then open its results from here. Reloading the page clears this shortcut."
              action={
                <Link to="/discover" className="btn btn-primary">
                  Discover entries
                </Link>
              }
            />
          )}
        </section>

        <Notice tone="info">
          Discovery history is separate from reference verification. Existing batch uploads and their audit history
          remain under <Link to="/batches" className="font-medium underline">Batch History</Link>.
        </Notice>
      </div>
    </div>
  );
}
