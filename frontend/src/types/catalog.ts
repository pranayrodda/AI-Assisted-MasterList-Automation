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

export interface CatalogProposal {
  proposal_id: string;
  proposal_key: string;
  run_id: string;
  proposal_type: 'update' | 'add' | string;
  proposal_label: string;
  requires_sme_approval: boolean;
  category: string;
  list_type: string;
  sku: string;
  model: string;
  field: string;
  reference_column: string;
  old_value: string;
  proposed_value: string;
  source_url: string;
  snapshot_hash: string;
  evidence_snippet: string;
  reason: string;
  review_status: 'pending' | 'approved' | 'rejected' | 'needs_changes' | string;
  proposal_version: number;
  reviewed_at: string | null;
  reviewed_by: string | null;
  latest_decision_id: string | null;
}

export interface CatalogProposalListResponse {
  total: number;
  limit: number;
  offset: number;
  proposals: CatalogProposal[];
}

export interface PublishedVersionSummary {
  version: number;
  status: string;
  category: string;
  filename: string;
  sha256: string;
  content_hash: string;
  previous_version: number | null;
  run_id: string;
  published_by: string;
  published_at: string;
  record_count: number;
  applied_count: number;
  conflict_count: number;
  pending_ignored: number;
  rejected_ignored: number;
  needs_changes_ignored: number;
  changelog_count: number;
}

export interface CurrentMasterListResponse {
  published: boolean;
  version: number | null;
  category: string;
  last_updated: string | null;
  published_by: string | null;
  sha256: string | null;
  content_hash: string | null;
  filename: string | null;
  download_url: string | null;
  columns: string[];
  total_rows: number;
  rows: Record<string, string>[];
  changelog: Record<string, string>[];
  previous_versions: PublishedVersionSummary[];
}

export interface SchedulerStatus {
  enabled: boolean;
  hour: number;
  minute: number;
  schedule: string;
  timezone: string;
  next_run_at: string;
  running: boolean;
}

export interface DiscoveryJobRun {
  job_id: string;
  target?: string;
  category?: string;
  trigger: string;
  status: string;
  started_at: string;
  finished_at: string | null;
  refresh: boolean;
  user_agent: string;
  urls_total: number;
  urls_deduplicated: number;
  urls_skipped_duplicate: number;
  sources_successful: number;
  sources_failed: number;
  sources_skipped: number;
  products_discovered: number;
  new_proposals: number;
  changed_proposals: number;
  unchanged_count: number;
  run_id: string | null;
  draft_filename: string | null;
  draft_sha256: string | null;
  errors: { url: string; error: string }[];
}

export interface JobHistoryResponse {
  scheduler: SchedulerStatus;
  total: number;
  limit: number;
  offset: number;
  jobs: DiscoveryJobRun[];
}
