import type { CatalogRun } from './catalog';

export type UploadFormat = 'xlsx' | 'json';
export type ExportFormat = 'xlsx' | 'json';
export type ComparisonStatus =
  | 'VERIFIED'
  | 'FORMAT_DIFFERENCE'
  | 'PROPOSED_CHANGE'
  | 'CANNOT_VERIFY'
  | 'IDENTITY_MISMATCH'
  | string;
export type ReviewStatus =
  | 'pending'
  | 'approved'
  | 'rejected'
  | 'needs_changes'
  | 'mixed'
  | string;
export type ReviewAction = 'APPROVE' | 'REJECT' | 'REQUEST_CHANGES';

export interface BatchSummary {
  batch_id: string;
  filename: string;
  list_type: string | null;
  row_count: number;
  processing_status: string;
  upload_timestamp: string;
  failure_reason?: string | null;
}

export interface BatchRecord extends BatchSummary {
  entry_count?: number;
  column_names?: string[];
  product_identifiers?: string[];
  source_urls?: string[];
  validation_errors?: string[];
  sheet_name?: string | null;
}

export type VerificationReasonKey =
  | 'no_source_url'
  | 'unsupported_list_type'
  | 'domain_not_allowlisted'
  | 'no_extractor_for_source';

export interface VerificationBreakdown {
  total_entries: number;
  verifiable_pending: number;
  verified_or_processed: number;
  not_verifiable: number;
  not_verifiable_reasons: Record<VerificationReasonKey, number>;
}

export interface DashboardMetrics extends VerificationBreakdown {
  /**
   * @deprecated Legacy raw verification_status == "pending" row count. Use
   * verifiable_pending for rows that can actually be verified.
   */
  pending_verification?: number;
  /** Latest persisted catalog discovery run, or null when none exists yet. */
  latest_run: CatalogRun | null;
}

export interface BatchDetail extends BatchRecord {
  total_entries: number;
  /**
   * Raw stored verification statuses retained for backward compatibility. Its
   * pending count is not a readiness metric; use verification_breakdown.
   */
  verification_status_summary: Record<string, number>;
  verification_breakdown: VerificationBreakdown;
}

export interface BatchListResponse {
  total: number;
  limit: number;
  offset: number;
  batches: BatchSummary[];
}

export interface UploadedEntry {
  batch_id: string;
  list_type: string;
  row_number: number;
  product_key: string | null;
  original_fields: Record<string, unknown>;
  source_url: string | null;
  verification_status: string;
  uploaded_at: string;
}

export interface EntryListResponse {
  batch_id: string;
  total: number;
  limit: number;
  offset: number;
  verification_status: string | null;
  entries: UploadedEntry[];
}

export interface StartFetchResponse {
  job_id: string;
  status: string;
  total_sources: number;
}

export interface FetchJob {
  job_id: string;
  batch_id: string;
  status: string;
  total_sources: number;
  completed: number;
  failed: number;
  cached: number;
  error_summary?: Record<string, number>;
  created_at?: string;
  started_at?: string;
  completed_at?: string;
  failure_reason?: string;
}

export interface AnalysisResponse {
  batch_id: string;
  status: string;
  entries_total: number;
  entries_analyzed: number;
  entries_skipped: number;
  skip_reasons: Record<string, number>;
  snapshots_used: number;
  extractions_created: number;
  extractions_reused: number;
  proposals_created: number;
  proposals_existing: number;
  proposal_status_summary: Record<string, number>;
  review_groups_total?: number;
  review_groups_created?: number;
  review_groups_updated?: number;
}

export interface Evidence {
  attribute?: string;
  verified?: boolean;
  value?: unknown;
  normalized_value?: unknown;
  display_value?: unknown;
  supporting_text?: string | null;
  extraction_method?: string;
  source_url?: string;
  snapshot_id?: string;
  parser_version?: string;
  extraction_timestamp?: string;
  reason?: string;
  verification_reason?: string;
  [key: string]: unknown;
}

export interface Decision {
  decision_id: string;
  proposal_id: string;
  proposal_version: number;
  batch_id: string;
  action: ReviewAction | string;
  reviewer_id: string;
  reason: string | null;
  decided_at: string;
  previous_status: string;
  new_status: string;
  evidence_reference: string | null;
  snapshot_id: string | null;
  request_id: string;
  decision_version: number;
  group_id?: string;
  group_decision_id?: string;
  scope?: string;
}

export interface Proposal {
  proposal_id: string;
  batch_id: string;
  uploaded_entry_id: string;
  row_number?: number;
  product_key: string | null;
  list_type?: string;
  field_path: string;
  source_field?: string | null;
  original_value: unknown;
  proposed_value: unknown;
  comparison_status: ComparisonStatus;
  verification_reason?: string | null;
  evidence_reference?: string | null;
  evidence?: Evidence | null;
  source_url?: string | null;
  snapshot_id?: string | null;
  parser_version?: string | null;
  extractor?: string | null;
  review_status: ReviewStatus;
  proposal_version: number;
  reviewed_at?: string | null;
  reviewed_by?: string | null;
  latest_decision_id?: string | null;
  created_at?: string;
  updated_at?: string;
  decision?: Decision;
}

export interface ProposalListResponse {
  batch_id: string;
  total: number;
  limit: number;
  offset: number;
  comparison_status: string | null;
  review_status: string | null;
  proposals: Proposal[];
}

export interface ProposalDecisionResponse extends Proposal {
  decision: Decision;
  idempotent: boolean;
}

export interface ProposalHistoryResponse {
  proposal_id: string;
  proposal_version: number;
  review_status: ReviewStatus;
  total: number;
  decisions: Decision[];
}

export interface BatchDecisionListResponse {
  batch_id: string;
  action: ReviewAction | null;
  total: number;
  limit: number;
  offset: number;
  decisions: Decision[];
}

export interface EvidenceSummary {
  attribute?: string;
  verified?: boolean;
  source_url?: string | null;
  snapshot_id?: string | null;
  parser_version?: string | null;
  evidence_reference?: string | null;
  verification_reason?: string | null;
  supporting_text?: string | null;
  extraction_method?: string | null;
  extraction_timestamp?: string | null;
  page_sku_tokens?: string[];
  entry_sku_tokens?: string[];
  sku_tokens?: string[];
}

export interface ReviewGroup {
  group_id: string;
  batch_id: string;
  list_type?: string | null;
  field_path: string;
  original_value: unknown;
  proposed_value: unknown;
  comparison_status: ComparisonStatus;
  product_key: string | null;
  sku_tokens?: string[];
  evidence_summary?: EvidenceSummary | null;
  proposal_ids: string[];
  proposal_versions?: Record<string, number>;
  affected_record_count: number;
  affected_proposal_count: number;
  group_status: ReviewStatus;
  review_status: ReviewStatus;
  latest_group_decision_id?: string | null;
  reviewed_at?: string | null;
  reviewed_by?: string | null;
  created_at?: string;
  updated_at?: string;
}

export interface ReviewGroupListResponse {
  batch_id: string | null;
  status: string | null;
  total: number;
  limit: number;
  offset: number;
  groups: ReviewGroup[];
}

export interface ReviewGroupDecisionResponse extends ReviewGroup {
  decisions: Decision[];
  idempotent: boolean;
}

export interface ExportResult {
  export_id: string;
  batch_id: string;
  format: ExportFormat;
  include_audit: boolean;
  status: string;
  record_count: number;
  correction_count: number;
  content_hash: string;
  decision_set_hash: string;
  approved_decision_ids: string[];
  audit_reference: string | null;
  download_url: string | null;
  created_at: string;
  idempotent: boolean;
}

export interface ExportConflict {
  code: string;
  message: string;
  proposal_id?: string | null;
  uploaded_entry_id?: string | null;
  field_path?: string | null;
}

export interface ExportConflictDetail {
  message: string;
  batch_id?: string;
  conflict_count: number;
  conflicts: ExportConflict[];
}

export interface DecisionRequestBody {
  action: ReviewAction;
  reviewer_id: string;
  reason?: string | null;
  expected_proposal_version: number;
  request_id: string;
}

export interface GroupDecisionRequestBody {
  action: ReviewAction;
  reviewer_id: string;
  reason?: string | null;
  expected_proposal_version?: number;
  request_id: string;
}

export interface ExportRequestBody {
  format: ExportFormat;
  include_audit: boolean;
  request_id?: string;
}

export interface UploadResponse extends BatchRecord {
  validation_errors: string[];
}
