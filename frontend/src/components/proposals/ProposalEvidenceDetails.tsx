import type { ProposalHistoryResponse } from '../../types/masterlist';
import { formatDateTime, humanizeStatus, safeExternalUrl } from '../../utils/format';
import { StatusBadge, statusTone } from '../common/StatusBadge';

export function ProposalEvidenceDetails({
  evidence,
  sourceUrl,
  snapshotId,
  evidenceReference,
  parserVersion,
}: {
  evidence?: Record<string, unknown> | null;
  sourceUrl?: string | null;
  snapshotId?: string | null;
  evidenceReference?: string | null;
  parserVersion?: string | null;
}) {
  const safeUrl = safeExternalUrl(sourceUrl ?? (typeof evidence?.source_url === 'string' ? evidence.source_url : null));
  const supportingText =
    typeof evidence?.supporting_text === 'string' && evidence.supporting_text.length > 0
      ? evidence.supporting_text
      : null;
  const extractionMethod = typeof evidence?.extraction_method === 'string' ? evidence.extraction_method : null;
  const snapshot = snapshotId ?? (typeof evidence?.snapshot_id === 'string' ? evidence.snapshot_id : null);
  const reference = evidenceReference ?? null;
  const parser = parserVersion ?? (typeof evidence?.parser_version === 'string' ? evidence.parser_version : null);
  const verified = evidence?.verified;

  return (
    <div className="space-y-3 rounded-lg border border-slate-200 bg-slate-50 p-4 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        {typeof verified === 'boolean' ? (
          <StatusBadge tone={verified ? 'green' : 'red'}>
            {verified ? 'Evidence verified' : 'Evidence not verified'}
          </StatusBadge>
        ) : (
          <StatusBadge tone="neutral">Evidence status not recorded</StatusBadge>
        )}
        {extractionMethod ? (
          <span className="text-xs text-slate-600">Method: {extractionMethod}</span>
        ) : null}
        {parser ? <span className="text-xs text-slate-600">Parser: {parser}</span> : null}
      </div>

      <div>
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">Exact supporting text</p>
        {supportingText ? (
          <pre className="mt-1 max-h-56 overflow-auto whitespace-pre-wrap rounded border border-slate-200 bg-white p-3 font-mono text-xs text-slate-800">
            {supportingText}
          </pre>
        ) : (
          <p className="mt-1 text-xs text-slate-500">No supporting text recorded for this proposal.</p>
        )}
      </div>

      <dl className="grid gap-2 text-xs sm:grid-cols-2">
        <div>
          <dt className="font-semibold text-slate-500">Snapshot reference</dt>
          <dd className="break-all font-mono text-slate-700">{snapshot || '—'}</dd>
        </div>
        <div>
          <dt className="font-semibold text-slate-500">Evidence reference</dt>
          <dd className="break-all font-mono text-slate-700">{reference || '—'}</dd>
        </div>
        {typeof evidence?.extraction_timestamp === 'string' ? (
          <div>
            <dt className="font-semibold text-slate-500">Extraction timestamp</dt>
            <dd className="text-slate-700">{formatDateTime(evidence.extraction_timestamp)}</dd>
          </div>
        ) : null}
        {typeof evidence?.verification_reason === 'string' ? (
          <div>
            <dt className="font-semibold text-slate-500">Verification reason</dt>
            <dd className="text-slate-700">{humanizeStatus(evidence.verification_reason)}</dd>
          </div>
        ) : null}
      </dl>

      <div>
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">Official source</p>
        {safeUrl ? (
          <a
            href={safeUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="mt-1 block break-all text-xs font-medium text-blue-700 underline hover:text-blue-800"
          >
            {safeUrl}
          </a>
        ) : (
          <p className="mt-1 break-all text-xs text-slate-500">{sourceUrl || 'No source URL recorded'}</p>
        )}
      </div>
    </div>
  );
}

export function ProposalHistoryContent({ history }: { history: ProposalHistoryResponse }) {
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span className="text-slate-600">Current review status:</span>
        <StatusBadge tone={statusTone(history.review_status)}>
          {humanizeStatus(history.review_status)}
        </StatusBadge>
        <span className="text-slate-500">Proposal version v{history.proposal_version}</span>
      </div>
      <p className="text-xs text-slate-500">Read-only chronological decision history. Audit records cannot be edited here.</p>
      <div className="table-wrap rounded-lg border border-slate-200">
        <table className="data-table">
          <thead>
            <tr>
              <th>Action</th>
              <th>Reviewer</th>
              <th>Reason</th>
              <th>Timestamp</th>
              <th>Previous → new</th>
              <th>Proposal version</th>
              <th>Evidence reference</th>
            </tr>
          </thead>
          <tbody>
            {history.decisions.map((decision) => (
              <tr key={decision.decision_id}>
                <td>
                  <StatusBadge tone={statusTone(decision.action)}>
                    {humanizeStatus(decision.action)}
                  </StatusBadge>
                </td>
                <td>{decision.reviewer_id}</td>
                <td className="max-w-xs whitespace-pre-wrap break-words">{decision.reason || '—'}</td>
                <td className="whitespace-nowrap">{formatDateTime(decision.decided_at)}</td>
                <td>
                  {humanizeStatus(decision.previous_status)} → {humanizeStatus(decision.new_status)}
                </td>
                <td>v{decision.proposal_version}</td>
                <td className="break-all font-mono text-xs">{decision.evidence_reference || '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
