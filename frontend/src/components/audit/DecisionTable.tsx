import type { Decision } from '../../types/masterlist';
import { formatDateTime, humanizeStatus } from '../../utils/format';
import { StatusBadge, statusTone } from '../common/StatusBadge';

export function DecisionTable({ decisions }: { decisions: Decision[] }) {
  return (
    <div className="table-wrap">
      <table className="data-table">
        <thead>
          <tr>
            <th>Action</th>
            <th>Reviewer</th>
            <th>Reason</th>
            <th>Timestamp</th>
            <th>Previous status</th>
            <th>New status</th>
            <th>Proposal version</th>
            <th>Evidence reference</th>
          </tr>
        </thead>
        <tbody>
          {decisions.map((decision) => (
            <tr key={decision.decision_id}>
              <td>
                <StatusBadge tone={statusTone(decision.action)}>
                  {humanizeStatus(decision.action)}
                </StatusBadge>
                {decision.scope === 'group' ? (
                  <p className="mt-1 text-[11px] text-slate-500">Group decision</p>
                ) : null}
              </td>
              <td className="whitespace-nowrap">{decision.reviewer_id}</td>
              <td className="min-w-[12rem] max-w-sm whitespace-pre-wrap break-words">
                {decision.reason || <span className="text-slate-400">—</span>}
              </td>
              <td className="whitespace-nowrap">{formatDateTime(decision.decided_at)}</td>
              <td>{humanizeStatus(decision.previous_status)}</td>
              <td>{humanizeStatus(decision.new_status)}</td>
              <td>v{decision.proposal_version}</td>
              <td className="break-all font-mono text-xs">
                {decision.evidence_reference || '—'}
                {decision.snapshot_id ? (
                  <p className="mt-1 font-sans text-[11px] text-slate-500">Snapshot: {decision.snapshot_id}</p>
                ) : null}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
