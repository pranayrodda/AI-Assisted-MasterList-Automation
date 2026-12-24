/** Read-only catalog discovery and source registry shapes (Task 9B).
 *  Every value shown in the UI comes from these backend responses. */

export type CatalogFindingCategory =
  | 'existing_verified'
  | 'existing_changed'
  | 'new_product'
  | 'unverifiable'
  | string;

export type CatalogRecallGapReason =
  | 'not_in_configured_catalogs'
  | 'possible_naming_mismatch'
  | 'catalog_fetch_failed'
  | string;

export interface CatalogRunMetrics {
  run_id: string;
  report_version?: string;
  products_discovered: number;
  matched_to_existing: number;
  existing_verified: number;
  existing_changed: number;
  new_product_proposals: number;
  unverifiable: number;
  unverifiable_products?: number;
  findings?: number;
  reference_entries_total?: number;
  reference_entries_matched?: number;
  recall: number | null;
  recall_display: string;
  recall_gaps: number;
  recall_gap_not_in_configured_catalogs: number;
  recall_gap_possible_naming_mismatch: number;
  recall_gap_catalog_fetch_failed: number;
  [key: string]: unknown;
}

export interface CatalogRecallGap {
  list_type: string;
  model: string;
  source_url: string;
  batch_id: string;
  row_number: number;
  reason: CatalogRecallGapReason;
  candidate_suggestion: string;
  run_id: string;
}

export interface CatalogRun {
  run_id: string;
  started_at: string;
  finished_at: string;
  metrics: CatalogRunMetrics;
  config: Record<string, unknown>;
  report_sha256: string;
  report_path: string;
  report_available: boolean;
  recall_gaps: CatalogRecallGap[];
  created_at?: string;
}

export interface CatalogRunListResponse {
  total: number;
  limit: number;
  offset: number;
  runs: CatalogRun[];
}

export interface CatalogFinding {
  category: CatalogFindingCategory;
  list_type: string;
  model: string;
  field: string;
  old_value: string;
  new_value: string;
  source_url: string;
  evidence_snippet: string;
  snapshot_hash: string;
  run_id: string;
  reason: string;
  candidate_suggestions: string[];
}

export interface CatalogFindingListResponse {
  run_id: string;
  category: string | null;
  page: number;
  page_size: number;
  total: number;
  findings: CatalogFinding[];
}

export interface CatalogRecallGapListResponse {
  run_id: string;
  total: number;
  recall_gaps: CatalogRecallGap[];
}

export interface SourceRegistryRow {
  url: string;
  domain: string;
  hostname: string;
  kind: string;
  list_type: string | null;
  allowlisted: boolean;
  extractor: string | null;
  added_from: string;
  status: string;
  block_reason: string | null;
}

export interface SourceRegistrySummary {
  total: number;
  allowlisted: number;
  blocked: number;
  by_kind: Record<string, number>;
  by_status: Record<string, number>;
  by_list_type: Record<string, number>;
  by_domain: Record<string, number>;
  by_extractor: Record<string, number>;
  by_block_reason: Record<string, number>;
  sources: SourceRegistryRow[];
  sources_limit: number;
  sources_offset: number;
}
