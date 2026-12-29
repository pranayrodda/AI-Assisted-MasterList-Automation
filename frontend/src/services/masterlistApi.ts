import {
  API_BASE_URL,
  filenameFromDisposition,
  queryString,
  request,
  toApiError,
} from './api';
import type {
  AnalysisResponse,
  BatchDecisionListResponse,
  BatchDetail,
  BatchListResponse,
  DashboardMetrics,
  DecisionRequestBody,
  EntryListResponse,
  ExportRequestBody,
  ExportResult,
  FetchJob,
  GroupDecisionRequestBody,
  ProposalDecisionResponse,
  ProposalHistoryResponse,
  ProposalListResponse,
  ReviewGroupDecisionResponse,
  ReviewGroupListResponse,
  StartFetchResponse,
  UploadResponse,
} from '../types/masterlist';
import type {
  CatalogFindingListResponse,
  CatalogProposalListResponse,
  CatalogRecallGapListResponse,
  CatalogRun,
  CatalogRunListResponse,
  CurrentMasterListResponse,
  DiscoveryJobRun,
  JobHistoryResponse,
  PublishedVersionSummary,
  SourceRegistrySummary,
} from '../types/catalog';
import type {
  DiscoveryJob,
  DiscoveryUploadOptions,
} from '../types/discovery';

export interface ProposalListParams {
  limit?: number;
  offset?: number;
  comparison_status?: string;
  review_status?: string;
}

export interface ReviewGroupParams {
  batch_id?: string;
  status?: string;
  limit?: number;
  offset?: number;
}

export interface DecisionListParams {
  action?: string;
  limit?: number;
  offset?: number;
}

export interface CatalogFindingParams {
  category?: string;
  page?: number;
  page_size?: number;
}

export const masterlistApi = {
  uploadMasterlist(file: File, listType?: string, idempotencyKey?: string) {
    const form = new FormData();
    form.append('file', file);
    if (listType) form.append('list_type', listType);
    const headers: Record<string, string> = {};
    if (idempotencyKey) headers['Idempotency-Key'] = idempotencyKey;
    return request<UploadResponse>('/masterlist/upload', {
      method: 'POST',
      body: form,
      headers,
    });
  },

  listBatches(limit = 20, offset = 0) {
    return request<BatchListResponse>(
      `/masterlist/batches${queryString({ limit, offset })}`,
    );
  },

  getDashboardMetrics() {
    return request<DashboardMetrics>('/masterlist/dashboard/metrics');
  },

  getBatch(batchId: string) {
    return request<BatchDetail>(`/masterlist/batches/${encodeURIComponent(batchId)}`);
  },

  listEntries(
    batchId: string,
    params: { limit?: number; offset?: number; verification_status?: string } = {},
  ) {
    return request<EntryListResponse>(
      `/masterlist/batches/${encodeURIComponent(batchId)}/entries${queryString({
        limit: params.limit,
        offset: params.offset,
        verification_status: params.verification_status,
      })}`,
    );
  },

  startSourceFetch(batchId: string, refresh = false) {
    return request<StartFetchResponse>(
      `/masterlist/batches/${encodeURIComponent(batchId)}/fetch-sources${queryString({
        refresh: refresh || undefined,
      })}`,
      { method: 'POST' },
    );
  },

  getFetchJob(jobId: string) {
    return request<FetchJob>(`/masterlist/fetch-jobs/${encodeURIComponent(jobId)}`);
  },

  analyzeBatch(batchId: string) {
    return request<AnalysisResponse>(
      `/masterlist/batches/${encodeURIComponent(batchId)}/analyze`,
      { method: 'POST' },
    );
  },

  listProposals(batchId: string, params: ProposalListParams = {}) {
    return request<ProposalListResponse>(
      `/masterlist/batches/${encodeURIComponent(batchId)}/proposals${queryString({
        limit: params.limit,
        offset: params.offset,
        comparison_status: params.comparison_status,
        review_status: params.review_status,
      })}`,
    );
  },

  decideProposal(proposalId: string, body: DecisionRequestBody) {
    return request<ProposalDecisionResponse>(
      `/masterlist/proposals/${encodeURIComponent(proposalId)}/decision`,
      { method: 'POST', json: body },
    );
  },

  listReviewGroups(params: ReviewGroupParams = {}) {
    return request<ReviewGroupListResponse>(
      `/masterlist/review-groups${queryString({
        batch_id: params.batch_id,
        status: params.status,
        limit: params.limit,
        offset: params.offset,
      })}`,
    );
  },

  decideReviewGroup(groupId: string, body: GroupDecisionRequestBody) {
    return request<ReviewGroupDecisionResponse>(
      `/masterlist/review-groups/${encodeURIComponent(groupId)}/decision`,
      { method: 'POST', json: body },
    );
  },

  getProposalHistory(proposalId: string) {
    return request<ProposalHistoryResponse>(
      `/masterlist/proposals/${encodeURIComponent(proposalId)}/history`,
    );
  },

  listBatchDecisions(batchId: string, params: DecisionListParams = {}) {
    return request<BatchDecisionListResponse>(
      `/masterlist/batches/${encodeURIComponent(batchId)}/decisions${queryString({
        action: params.action,
        limit: params.limit,
        offset: params.offset,
      })}`,
    );
  },

  createExport(batchId: string, body: ExportRequestBody) {
    return request<ExportResult>(
      `/masterlist/batches/${encodeURIComponent(batchId)}/export`,
      { method: 'POST', json: body },
    );
  },

  async downloadExport(exportId: string): Promise<{ blob: Blob; filename: string }> {
    const response = await fetch(
      `${API_BASE_URL}/masterlist/exports/${encodeURIComponent(exportId)}/download`,
    );
    if (!response.ok) throw await toApiError(response);
    const blob = await response.blob();
    const filename = filenameFromDisposition(
      response.headers.get('content-disposition'),
      `masterlist_${exportId}`,
    );
    return { blob, filename };
  },

  /**
   * Uploads an analyst distinct-value export to the discovery workflow.
   * This is not the reference-verification upload at POST /masterlist/upload.
   */
  uploadDiscovery(file: File, options: DiscoveryUploadOptions = {}) {
    const form = new FormData();
    form.append('file', file);
    if (options.category) form.append('category', options.category);
    const fieldName = options.fieldName?.trim();
    if (fieldName) form.append('field_name', fieldName);
    return request<DiscoveryJob>('/masterlist/discovery/upload', {
      method: 'POST',
      body: form,
    });
  },

  getDiscovery(discoveryId: string) {
    return request<DiscoveryJob>(
      `/masterlist/discovery/${encodeURIComponent(discoveryId)}`,
    );
  },

  // Read-only catalog discovery monitoring (Task 9B). These endpoints never
  // trigger fetches or approvals; runs are written by the headless CLI only.

  listCatalogRuns(limit = 20, offset = 0) {
    return request<CatalogRunListResponse>(
      `/masterlist/catalog/runs${queryString({ limit, offset })}`,
    );
  },

  getCatalogRun(runId: string) {
    return request<CatalogRun>(
      `/masterlist/catalog/runs/${encodeURIComponent(runId)}`,
    );
  },

  listCatalogFindings(runId: string, params: CatalogFindingParams = {}) {
    return request<CatalogFindingListResponse>(
      `/masterlist/catalog/runs/${encodeURIComponent(runId)}/findings${queryString({
        category: params.category,
        page: params.page,
        page_size: params.page_size,
      })}`,
    );
  },

  listCatalogRecallGaps(runId: string) {
    return request<CatalogRecallGapListResponse>(
      `/masterlist/catalog/runs/${encodeURIComponent(runId)}/recall-gaps`,
    );
  },

  async downloadCatalogReport(
    runId: string,
  ): Promise<{ blob: Blob; filename: string; sha256: string | null }> {
    const response = await fetch(
      `${API_BASE_URL}/masterlist/catalog/runs/${encodeURIComponent(runId)}/download`,
    );
    if (!response.ok) throw await toApiError(response);
    const blob = await response.blob();
    const filename = filenameFromDisposition(
      response.headers.get('content-disposition'),
      `catalog_change_report_${runId}.xlsx`,
    );
    return { blob, filename, sha256: response.headers.get('x-report-sha256') };
  },

  getRegistrySummary(params: { limit?: number; offset?: number } = {}) {
    return request<SourceRegistrySummary>(
      `/masterlist/registry/summary${queryString({
        limit: params.limit,
        offset: params.offset,
      })}`,
    );
  },

  async downloadDiscoveryReport(
    discoveryId: string,
  ): Promise<{ blob: Blob; filename: string }> {
    const response = await fetch(
      `${API_BASE_URL}/masterlist/discovery/${encodeURIComponent(discoveryId)}/download`,
    );
    if (!response.ok) throw await toApiError(response);
    const blob = await response.blob();
    const filename = filenameFromDisposition(
      response.headers.get('content-disposition'),
      `masterlist_discovery_${discoveryId}.xlsx`,
    );
    return { blob, filename };
  },

  listCatalogProposals(params: { run_id?: string; review_status?: string; list_type?: string; limit?: number; offset?: number } = {}) {
    return request<CatalogProposalListResponse>(
      `/masterlist/catalog/proposals${queryString(params)}`,
    );
  },

  decideCatalogProposal(
    proposalId: string,
    body: {
      action: 'APPROVE' | 'REJECT' | 'REQUEST_CHANGES';
      reviewer_id: string;
      reason?: string;
      request_id: string;
      expected_proposal_version: number;
    },
  ) {
    return request<{ decision: Record<string, unknown>; proposal: Record<string, unknown>; idempotent: boolean }>(
      `/masterlist/catalog/proposals/${encodeURIComponent(proposalId)}/decision`,
      { method: 'POST', json: body },
    );
  },

  getCurrentMasterList(limit = 200, offset = 0, category: 'CPU' | 'instanceType' = 'CPU') {
    return request<CurrentMasterListResponse>(
      `/masterlist/published/current${queryString({ limit, offset, category })}`,
    );
  },

  listPublishedVersions(category?: 'CPU' | 'instanceType') {
    return request<{ total: number; versions: PublishedVersionSummary[] }>(
      `/masterlist/published/versions${queryString({ category })}`,
    );
  },

  publishMasterList(body: { reviewer_id: string; confirm: boolean; run_id?: string; category?: 'CPU' | 'instanceType' }) {
    return request<PublishedVersionSummary & { changelog: Record<string, unknown>[]; conflicts: Record<string, unknown>[] }>(
      '/masterlist/published/publish',
      { method: 'POST', json: body },
    );
  },

  async downloadPublishedVersion(version: number, category?: 'CPU' | 'instanceType'): Promise<{ blob: Blob; filename: string }> {
    const response = await fetch(
      `${API_BASE_URL}/masterlist/published/versions/${encodeURIComponent(String(version))}/download${queryString({ category })}`,
    );
    if (!response.ok) throw await toApiError(response);
    const blob = await response.blob();
    const filename = filenameFromDisposition(
      response.headers.get('content-disposition'),
      `masterlist_v${version}.xlsx`,
    );
    return { blob, filename };
  },

  async downloadDraftMasterList(jobId: string): Promise<{ blob: Blob; filename: string }> {
    const response = await fetch(
      `${API_BASE_URL}/masterlist/published/drafts/${encodeURIComponent(jobId)}/download`,
    );
    if (!response.ok) throw await toApiError(response);
    const blob = await response.blob();
    const filename = filenameFromDisposition(
      response.headers.get('content-disposition'),
      `masterlist_draft_${jobId}.xlsx`,
    );
    return { blob, filename };
  },

  listJobs(limit = 50, offset = 0) {
    return request<JobHistoryResponse>(
      `/masterlist/jobs${queryString({ limit, offset })}`,
    );
  },

  runJobNow(refresh = false, target: 'amd_cpu' | 'aws_instancetype' = 'amd_cpu') {
    return request<DiscoveryJobRun>('/masterlist/jobs/run', {
      method: 'POST',
      json: { refresh, target },
    });
  },
};
