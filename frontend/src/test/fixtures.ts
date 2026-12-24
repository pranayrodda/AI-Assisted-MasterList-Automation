import type {
  BatchDecisionListResponse,
  BatchDetail,
  BatchListResponse,
  BatchSummary,
  DashboardMetrics,
  Decision,
  EntryListResponse,
  ExportResult,
  Proposal,
  ProposalHistoryResponse,
  ProposalListResponse,
  ReviewGroup,
  ReviewGroupListResponse,
  UploadedEntry,
  UploadResponse,
  VerificationBreakdown,
} from '../types/masterlist';
import type { DiscoveryJob } from '../types/discovery';
import type {
  CatalogFinding,
  CatalogRecallGap,
  CatalogRun,
  CatalogRunMetrics,
  SourceRegistryRow,
  SourceRegistrySummary,
} from '../types/catalog';

const TS = '2026-01-15T10:00:00.000Z';

export function makeVerificationBreakdown(
  overrides: Partial<VerificationBreakdown> = {},
): VerificationBreakdown {
  return {
    total_entries: 2,
    verifiable_pending: 1,
    verified_or_processed: 1,
    not_verifiable: 0,
    not_verifiable_reasons: {
      no_source_url: 0,
      unsupported_list_type: 0,
      domain_not_allowlisted: 0,
      no_extractor_for_source: 0,
    },
    ...overrides,
  };
}

export function makeDashboardMetrics(
  overrides: Partial<DashboardMetrics> = {},
): DashboardMetrics {
  return {
    ...makeVerificationBreakdown(),
    pending_verification: 1,
    latest_run: null,
    ...overrides,
  };
}

export function makeBatch(overrides: Partial<BatchDetail> = {}): BatchDetail {
  return {
    batch_id: 'batch-1',
    filename: 'masterlist.xlsx',
    list_type: 'CPU',
    row_count: 2,
    processing_status: 'completed',
    upload_timestamp: TS,
    failure_reason: null,
    total_entries: 2,
    verification_status_summary: { pending: 1, verified: 1 },
    verification_breakdown: makeVerificationBreakdown(),
    ...overrides,
  };
}

export function makeBatchSummary(overrides: Partial<BatchSummary> = {}): BatchSummary {
  return {
    batch_id: 'batch-1',
    filename: 'masterlist.xlsx',
    list_type: 'CPU',
    row_count: 2,
    processing_status: 'completed',
    upload_timestamp: TS,
    failure_reason: null,
    ...overrides,
  };
}

export function makeBatchList(overrides: Partial<BatchListResponse> = {}): BatchListResponse {
  return {
    total: 1,
    limit: 10,
    offset: 0,
    batches: [makeBatchSummary()],
    ...overrides,
  };
}

export function makeEntry(overrides: Partial<UploadedEntry> = {}): UploadedEntry {
  return {
    batch_id: 'batch-1',
    list_type: 'CPU',
    row_number: 1,
    product_key: 'AMD EPYC 9654',
    original_fields: {
      product: 'AMD EPYC 9654',
      tdp: '360W',
      cores: '96',
      socket: 'SP5',
      source_url: 'https://www.amd.com/en/products/cpu/amd-epyc-9654',
    },
    source_url: 'https://www.amd.com/en/products/cpu/amd-epyc-9654',
    verification_status: 'pending',
    uploaded_at: TS,
    ...overrides,
  };
}

export function makeEntryList(overrides: Partial<EntryListResponse> = {}): EntryListResponse {
  return {
    batch_id: 'batch-1',
    total: 1,
    limit: 20,
    offset: 0,
    verification_status: null,
    entries: [makeEntry()],
    ...overrides,
  };
}

export function makeProposal(overrides: Partial<Proposal> = {}): Proposal {
  return {
    proposal_id: 'proposal-1',
    batch_id: 'batch-1',
    uploaded_entry_id: 'entry-1',
    row_number: 1,
    product_key: 'AMD EPYC 9654',
    list_type: 'CPU',
    field_path: 'tdp',
    source_field: 'Default TDP',
    original_value: '360W',
    proposed_value: '360 W',
    comparison_status: 'PROPOSED_CHANGE',
    verification_reason: 'value_mismatch',
    evidence_reference: 'evidence-ref-1',
    evidence: {
      attribute: 'tdp',
      verified: true,
      value: '360 W',
      supporting_text: 'Default TDP: 360W',
      extraction_method: 'regex_table',
      source_url: 'https://www.amd.com/en/products/cpu/amd-epyc-9654',
      snapshot_id: 'snapshot-1',
      parser_version: 'parser-1.0',
      extraction_timestamp: TS,
      verification_reason: 'value_mismatch',
    },
    source_url: 'https://www.amd.com/en/products/cpu/amd-epyc-9654',
    snapshot_id: 'snapshot-1',
    parser_version: 'parser-1.0',
    extractor: 'table_extractor',
    review_status: 'pending',
    proposal_version: 2,
    reviewed_at: null,
    reviewed_by: null,
    latest_decision_id: null,
    created_at: TS,
    updated_at: TS,
    ...overrides,
  };
}

export function makeProposalList(
  overrides: Partial<ProposalListResponse> = {},
): ProposalListResponse {
  return {
    batch_id: 'batch-1',
    total: 1,
    limit: 50,
    offset: 0,
    comparison_status: null,
    review_status: null,
    proposals: [makeProposal()],
    ...overrides,
  };
}

export function makeDecision(overrides: Partial<Decision> = {}): Decision {
  return {
    decision_id: 'decision-1',
    proposal_id: 'proposal-1',
    proposal_version: 2,
    batch_id: 'batch-1',
    action: 'APPROVE',
    reviewer_id: 'sme_001',
    reason: 'Confirmed against official specification page.',
    decided_at: TS,
    previous_status: 'pending',
    new_status: 'approved',
    evidence_reference: 'evidence-ref-1',
    snapshot_id: 'snapshot-1',
    request_id: 'request-1',
    decision_version: 1,
    scope: 'individual',
    ...overrides,
  };
}

export function makeBatchDecisions(
  overrides: Partial<BatchDecisionListResponse> = {},
): BatchDecisionListResponse {
  return {
    batch_id: 'batch-1',
    action: null,
    total: 1,
    limit: 10,
    offset: 0,
    decisions: [makeDecision()],
    ...overrides,
  };
}

export function makeProposalHistory(
  overrides: Partial<ProposalHistoryResponse> = {},
): ProposalHistoryResponse {
  return {
    proposal_id: 'proposal-1',
    proposal_version: 2,
    review_status: 'approved',
    total: 1,
    decisions: [makeDecision()],
    ...overrides,
  };
}

export function makeReviewGroup(overrides: Partial<ReviewGroup> = {}): ReviewGroup {
  return {
    group_id: 'group-1',
    batch_id: 'batch-1',
    list_type: 'CPU',
    field_path: 'tdp',
    original_value: '360W',
    proposed_value: '360 W',
    comparison_status: 'PROPOSED_CHANGE',
    product_key: 'AMD EPYC 9654',
    sku_tokens: ['9654'],
    evidence_summary: {
      attribute: 'tdp',
      verified: true,
      source_url: 'https://www.amd.com/en/products/cpu/amd-epyc-9654',
      snapshot_id: 'snapshot-1',
      parser_version: 'parser-1.0',
      evidence_reference: 'evidence-ref-1',
      verification_reason: 'value_mismatch',
      supporting_text: 'Default TDP: 360W',
      extraction_method: 'regex_table',
      extraction_timestamp: TS,
    },
    proposal_ids: ['proposal-1', 'proposal-2'],
    proposal_versions: { 'proposal-1': 2, 'proposal-2': 2 },
    affected_record_count: 1,
    affected_proposal_count: 2,
    group_status: 'pending',
    review_status: 'pending',
    latest_group_decision_id: null,
    reviewed_at: null,
    reviewed_by: null,
    created_at: TS,
    updated_at: TS,
    ...overrides,
  };
}

export function makeReviewGroupList(
  overrides: Partial<ReviewGroupListResponse> = {},
): ReviewGroupListResponse {
  return {
    batch_id: 'batch-1',
    status: null,
    total: 1,
    limit: 10,
    offset: 0,
    groups: [makeReviewGroup()],
    ...overrides,
  };
}

export function makeExportResult(overrides: Partial<ExportResult> = {}): ExportResult {
  return {
    export_id: 'export-1',
    batch_id: 'batch-1',
    format: 'xlsx',
    include_audit: true,
    status: 'ready',
    record_count: 2,
    correction_count: 1,
    content_hash: 'content-hash-abc',
    decision_set_hash: 'decision-hash-xyz',
    approved_decision_ids: ['decision-1'],
    audit_reference: 'audit-ref-1',
    download_url: '/masterlist/exports/export-1/download',
    created_at: TS,
    idempotent: false,
    ...overrides,
  };
}

export function makeUploadResponse(overrides: Partial<UploadResponse> = {}): UploadResponse {
  return {
    batch_id: 'batch-1',
    filename: 'masterlist.xlsx',
    list_type: 'CPU',
    row_count: 2,
    processing_status: 'completed',
    upload_timestamp: TS,
    failure_reason: null,
    validation_errors: [],
    ...overrides,
  };
}

export function makeDiscoveryJob(overrides: Partial<DiscoveryJob> = {}): DiscoveryJob {
  return {
    discovery_id: 'disc-1',
    status: 'completed',
    input_type: 'ANALYST_EXPORT',
    input_format: 'format_a',
    category: 'CPUModel',
    field_name: 'CPUModel',
    filename: 'cpu_model_export.json',
    created_at: TS,
    completed_at: TS,
    junk_rules_version: '2',
    category_registry_version: '1',
    reference: {
      source: 'configured_masterlist_reference',
      workbook: 'MasterList_v3_CPUModel.xlsx',
      source_files: ['MasterList_v3_CPUModel.xlsx'],
      status: 'available',
      approval_status: 'approval_not_verified',
      candidate_count: 120,
      alias_count: 0,
      issues: [],
      categories: {
        CPUModel: {
          status: 'available',
          approval_status: 'approval_not_verified',
          source_files: ['MasterList_v3_CPUModel.xlsx'],
          source_sheets: ['CPUModel'],
          candidate_count: 120,
          alias_count: 0,
          issues: [],
        },
      },
      registry_version: '1',
    },
    reference_status: 'available',
    input_summary: {
      total_input_rows: 6,
      distinct_value_count: 5,
      duplicate_input_row_count: 1,
      assumed_frequency_row_count: 0,
    },
    classification_counts: {
      EXACT_MATCH: 2,
      NORMALIZED_MATCH: 1,
      POSSIBLE_ALIAS: 1,
      UNRESOLVED: 1,
    },
    category_summary: {
      CPUModel: {
        EXACT_MATCH: 2,
        NORMALIZED_MATCH: 1,
        POSSIBLE_ALIAS: 1,
        POSSIBLE_NEW_ENTRY: 0,
        JUNK_OR_PLACEHOLDER: 0,
        UNRESOLVED: 1,
        NO_REFERENCE_DATA: 0,
      },
    },
    total_affected_frequency: 12,
    report_reference: 'discovery_report:disc-1',
    report_download_url: '/masterlist/discovery/disc-1/download',
    ...overrides,
  };
}


export function makeCatalogRunMetrics(
  overrides: Partial<CatalogRunMetrics> = {},
): CatalogRunMetrics {
  return {
    run_id: 'run-abc123',
    report_version: 'catalog-change-report-v1',
    products_discovered: 134,
    matched_to_existing: 128,
    existing_verified: 511,
    existing_changed: 1,
    new_product_proposals: 6,
    unverifiable: 0,
    unverifiable_products: 0,
    findings: 518,
    reference_entries_total: 163,
    reference_entries_matched: 128,
    recall: 0.785276,
    recall_display: '128/163 (78.53%)',
    recall_gaps: 35,
    recall_gap_not_in_configured_catalogs: 34,
    recall_gap_possible_naming_mismatch: 1,
    recall_gap_catalog_fetch_failed: 0,
    ...overrides,
  };
}

export function makeCatalogRun(overrides: Partial<CatalogRun> = {}): CatalogRun {
  return {
    run_id: 'run-abc123',
    started_at: TS,
    finished_at: TS,
    metrics: makeCatalogRunMetrics(),
    config: { catalog_urls: ['https://www.amd.com/catalog.html'], refresh: false, limit_products: null, user_agent: 'MasterList-Catalog-Discovery/1.0 (+contact: masterlist-automation@example.invalid)' },
    report_sha256: 'a2ae504ec069fe6a355d2eb79f5cab777429d9c6c8385979ea546b6ef545f167',
    report_path: 'reports/catalog_change_report.xlsx',
    report_available: true,
    recall_gaps: [makeCatalogRecallGap()],
    created_at: TS,
    ...overrides,
  };
}

export function makeCatalogFinding(
  overrides: Partial<CatalogFinding> = {},
): CatalogFinding {
  return {
    category: 'existing_verified',
    list_type: 'CPU',
    model: 'AMD EPYC 9654',
    field: 'core_count',
    old_value: '64',
    new_value: '64',
    source_url: 'https://www.amd.com/en/products/processors/server/epyc/9004/amd-epyc-9654',
    evidence_snippet: '# of CPU Cores\n64',
    snapshot_hash: 'abc123',
    run_id: 'run-abc123',
    reason: 'values_match',
    candidate_suggestions: [],
    ...overrides,
  };
}

export function makeCatalogRecallGap(
  overrides: Partial<CatalogRecallGap> = {},
): CatalogRecallGap {
  return {
    list_type: 'CPU',
    model: 'AMD EPYC 7281',
    source_url: 'https://www.amd.com/en/products/processors/server/epyc/7001/amd-epyc-7281',
    batch_id: 'batch-1',
    row_number: 12,
    reason: 'not_in_configured_catalogs',
    candidate_suggestion: '',
    run_id: 'run-abc123',
    ...overrides,
  };
}

export function makeRegistrySummary(
  overrides: Partial<SourceRegistrySummary> = {},
): SourceRegistrySummary {
  return {
    total: 2,
    allowlisted: 1,
    blocked: 1,
    by_kind: { product: 1, catalog: 1, announcement: 0 },
    by_status: { active: 1, blocked: 1 },
    by_list_type: { CPU: 2 },
    by_domain: { 'amd.com': 1, 'www.techpowerup.com': 1 },
    by_extractor: { amd_cpu: 1, none: 1 },
    by_block_reason: { domain_not_allowed: 1 },
    sources: [makeRegistryRow(), makeRegistryRow({
      url: 'https://www.techpowerup.com/cpu-specs/',
      domain: 'www.techpowerup.com',
      hostname: 'www.techpowerup.com',
      kind: 'catalog',
      allowlisted: false,
      extractor: null,
      status: 'blocked',
      block_reason: 'domain_not_allowed',
    })],
    sources_limit: 200,
    sources_offset: 0,
    ...overrides,
  };
}

export function makeRegistryRow(
  overrides: Partial<SourceRegistryRow> = {},
): SourceRegistryRow {
  return {
    url: 'https://www.amd.com/en/products/processors/server/epyc/9004/amd-epyc-9654',
    domain: 'amd.com',
    hostname: 'www.amd.com',
    kind: 'product',
    list_type: 'CPU',
    allowlisted: true,
    extractor: 'amd_cpu',
    added_from: 'uploaded_reference_list:reference.xlsx',
    status: 'active',
    block_reason: null,
    ...overrides,
  };
}
