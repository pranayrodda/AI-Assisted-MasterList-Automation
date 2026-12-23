import type { ReactNode } from 'react';

type Tone = 'neutral' | 'blue' | 'green' | 'amber' | 'red' | 'purple';

const toneClasses: Record<Tone, string> = {
  neutral: 'bg-slate-100 text-slate-700 ring-slate-200',
  blue: 'bg-blue-50 text-blue-700 ring-blue-200',
  green: 'bg-emerald-50 text-emerald-700 ring-emerald-200',
  amber: 'bg-amber-50 text-amber-800 ring-amber-200',
  red: 'bg-red-50 text-red-700 ring-red-200',
  purple: 'bg-violet-50 text-violet-700 ring-violet-200',
};

export function StatusBadge({
  children,
  tone = 'neutral',
  title,
}: {
  children: ReactNode;
  tone?: Tone;
  title?: string;
}) {
  return (
    <span
      title={title}
      className={`inline-flex items-center whitespace-nowrap rounded-full px-2.5 py-0.5 text-xs font-semibold ring-1 ring-inset ${toneClasses[tone]}`}
    >
      {children}
    </span>
  );
}

export function statusTone(value?: string | null): Tone {
  const normalized = (value ?? '').toLowerCase();
  if (['completed', 'approved', 'verified', 'ready', 'success', 'passed'].includes(normalized)) {
    return 'green';
  }
  if (['pending', 'processing', 'queued', 'needs_changes', 'proposed_change', 'format_difference'].includes(normalized)) {
    return 'amber';
  }
  if (['failed', 'rejected', 'error', 'cannot_verify', 'identity_mismatch', 'conflict'].includes(normalized)) {
    return 'red';
  }
  if (['mixed'].includes(normalized)) return 'purple';
  return 'neutral';
}

export function comparisonTone(value?: string | null): Tone {
  const normalized = (value ?? '').toUpperCase();
  if (normalized === 'VERIFIED') return 'green';
  if (normalized === 'FORMAT_DIFFERENCE') return 'blue';
  if (normalized === 'PROPOSED_CHANGE') return 'amber';
  if (normalized === 'CANNOT_VERIFY') return 'red';
  if (normalized === 'IDENTITY_MISMATCH') return 'red';
  return 'neutral';
}

export function comparisonLabel(value?: string | null): string {
  const normalized = (value ?? '').toUpperCase();
  switch (normalized) {
    case 'VERIFIED':
      return 'Verified match';
    case 'FORMAT_DIFFERENCE':
      return 'Format difference';
    case 'PROPOSED_CHANGE':
      return 'Proposed change';
    case 'CANNOT_VERIFY':
      return 'Cannot verify';
    case 'IDENTITY_MISMATCH':
      return 'Identity mismatch';
    default:
      return value || 'Unknown';
  }
}

const discoveryTones: Record<string, Tone> = {
  EXACT_MATCH: 'green',
  NORMALIZED_MATCH: 'blue',
  POSSIBLE_ALIAS: 'amber',
  POSSIBLE_NEW_ENTRY: 'purple',
  JUNK_OR_PLACEHOLDER: 'neutral',
  UNRESOLVED: 'red',
  NO_REFERENCE_DATA: 'red',
};

const discoveryLabels: Record<string, string> = {
  EXACT_MATCH: 'Exact match',
  NORMALIZED_MATCH: 'Normalized match',
  POSSIBLE_ALIAS: 'Possible alias',
  POSSIBLE_NEW_ENTRY: 'Possible new entry',
  JUNK_OR_PLACEHOLDER: 'Junk / placeholder',
  UNRESOLVED: 'Unresolved',
  NO_REFERENCE_DATA: 'No reference data',
};

/**
 * Discovery classifications are never "verified" beyond an exact or
 * normalized reference match: aliases and new entries stay provisional.
 */
export function discoveryTone(value?: string | null): Tone {
  return discoveryTones[(value ?? '').toUpperCase()] ?? 'neutral';
}

export function discoveryLabel(value: string): string {
  return discoveryLabels[value.toUpperCase()] ?? value;
}
