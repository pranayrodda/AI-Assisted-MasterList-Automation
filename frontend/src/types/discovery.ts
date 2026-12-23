/**
 * Types for the analyst-export discovery endpoints:
 * POST /masterlist/discovery/upload
 * GET  /masterlist/discovery/{discovery_id}
 * GET  /masterlist/discovery/{discovery_id}/download
 *
 * The shapes mirror `public_discovery` in backend/app/masterlist_discovery.py.
 */

export type DiscoveryCategory = 'CPUModel' | 'instanceType' | 'ServerOEM' | 'OS';

export type DiscoveryClassification =
  | 'EXACT_MATCH'
  | 'NORMALIZED_MATCH'
  | 'POSSIBLE_ALIAS'
  | 'POSSIBLE_NEW_ENTRY'
  | 'JUNK_OR_PLACEHOLDER'
  | 'UNRESOLVED'
  | 'NO_REFERENCE_DATA';

export const DISCOVERY_CLASSIFICATIONS: DiscoveryClassification[] = [
  'EXACT_MATCH',
  'NORMALIZED_MATCH',
  'POSSIBLE_ALIAS',
  'POSSIBLE_NEW_ENTRY',
  'JUNK_OR_PLACEHOLDER',
  'UNRESOLVED',
  'NO_REFERENCE_DATA',
];

export interface DiscoveryReferenceIssue {
  code: string;
  detail: string;
}

export interface DiscoveryCategoryReference {
  status: string | null;
  approval_status: string | null;
  source_files: string[];
  source_sheets: string[];
  candidate_count: number;
  alias_count: number;
  issues: DiscoveryReferenceIssue[];
}

export interface DiscoveryReference {
  source: string | null;
  workbook: string | null;
  source_files: string[];
  status: string | null;
  approval_status: string | null;
  candidate_count: number;
  alias_count: number;
  issues: DiscoveryReferenceIssue[];
  categories: Record<string, DiscoveryCategoryReference> | null;
  registry_version: string | null;
}

export interface DiscoveryInputSummary {
  total_input_rows: number;
  distinct_value_count: number;
  duplicate_input_row_count: number;
  assumed_frequency_row_count: number;
}

export interface DiscoveryJob {
  discovery_id: string;
  status: string;
  input_type: string | null;
  input_format: string | null;
  category: string | null;
  field_name: string | null;
  filename: string | null;
  created_at: string | null;
  completed_at: string | null;
  junk_rules_version: string | null;
  category_registry_version: string | null;
  reference: DiscoveryReference | null;
  reference_status: string | null;
  input_summary: DiscoveryInputSummary | null;
  classification_counts: Record<string, number> | null;
  category_summary: Record<string, Record<string, number>> | null;
  total_affected_frequency: number | null;
  report_reference: string | null;
  report_download_url: string | null;
}

export interface DiscoveryUploadOptions {
  category?: DiscoveryCategory | '';
  fieldName?: string;
}
