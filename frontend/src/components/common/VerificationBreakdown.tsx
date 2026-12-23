import type {
  VerificationBreakdown,
  VerificationReasonKey,
} from '../../types/masterlist';

export const VERIFICATION_REASON_ORDER: VerificationReasonKey[] = [
  'no_source_url',
  'unsupported_list_type',
  'domain_not_allowlisted',
  'no_extractor_for_source',
];

export const VERIFICATION_REASON_LABELS: Record<VerificationReasonKey, string> = {
  no_source_url: 'No source URL',
  unsupported_list_type: 'Unsupported list type',
  domain_not_allowlisted: 'Domain not allowlisted',
  no_extractor_for_source: 'No extractor for source',
};

export function VerificationReasonList({
  reasons,
}: {
  reasons?: Partial<Record<VerificationReasonKey, number>> | null;
}) {
  return (
    <ul
      aria-label="Cannot be verified yet reasons"
      className="space-y-0.5 text-xs text-slate-500"
    >
      {VERIFICATION_REASON_ORDER.map((reason) => (
        <li key={reason} className="flex items-baseline justify-between gap-3">
          <span>{VERIFICATION_REASON_LABELS[reason]}</span>
          <span className="font-semibold tabular-nums text-slate-700">
            {reasons?.[reason] ?? 0}
          </span>
        </li>
      ))}
    </ul>
  );
}

export function hasVerifiableRows(breakdown?: VerificationBreakdown | null): boolean {
  if (!breakdown) return true;
  return (
    (breakdown.verifiable_pending ?? 0) + (breakdown.verified_or_processed ?? 0) > 0
  );
}

export function verificationUnavailableExplanation(
  breakdown?: VerificationBreakdown | null,
): string {
  if (!breakdown) return 'No verifiable rows are available for this batch.';
  const reasons = breakdown.not_verifiable_reasons;
  const notes: string[] = [];
  if ((reasons?.unsupported_list_type ?? 0) > 0) {
    notes.push('this list type is stored only');
  }
  if ((reasons?.no_source_url ?? 0) > 0) {
    notes.push('no source URLs are present');
  }
  if ((reasons?.domain_not_allowlisted ?? 0) > 0) {
    notes.push('source URLs are not from an allowlisted official domain');
  }
  if ((reasons?.no_extractor_for_source ?? 0) > 0) {
    notes.push('no extractor is registered for these sources');
  }
  if (notes.length === 0) {
    return 'No verifiable rows are available for this batch.';
  }
  return `No verifiable rows: ${notes.join('; ')}.`;
}

export function VerificationBreakdownSummary({
  breakdown,
}: {
  breakdown: VerificationBreakdown;
}) {
  const cells = [
    {
      label: 'Rows uploaded',
      value: breakdown.total_entries,
      className: 'text-slate-900',
    },
    {
      label: 'Ready to verify',
      value: breakdown.verifiable_pending,
      className: 'text-blue-700',
    },
    {
      label: 'Verified or processed',
      value: breakdown.verified_or_processed,
      className: 'text-emerald-700',
    },
    {
      label: 'Cannot be verified yet',
      value: breakdown.not_verifiable,
      className: 'text-amber-700',
    },
  ];
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {cells.map((cell) => (
          <div key={cell.label} className="rounded-lg border border-slate-200 bg-slate-50 p-3">
            <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
              {cell.label}
            </p>
            <p className={`mt-1 text-2xl font-bold tabular-nums ${cell.className}`}>
              {cell.value}
            </p>
          </div>
        ))}
      </div>
      <div className="max-w-sm rounded-lg border border-slate-200 p-3">
        <p className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">
          Cannot be verified yet — reasons
        </p>
        <VerificationReasonList reasons={breakdown.not_verifiable_reasons} />
      </div>
    </div>
  );
}
