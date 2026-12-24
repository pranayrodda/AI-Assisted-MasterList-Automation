# AMD AI-Assisted MasterList Automation

The current objective is to reduce manual MasterList maintenance by combining local MasterList analysis with evidence from approved official product pages. Implemented functionality includes read-only gap analysis against the local synthetic EPWD 3.0 MongoDB database, RapidFuzz candidate ranking, MasterList XLSX/JSON upload and persistence, background fetching of allowlisted official product pages into immutable evidence snapshots, and deterministic specification extraction with evidence-backed correction proposals. Task 5 adds a versioned SME review workflow with append-only audit decisions and grouped review. Task 6 adds a safe synchronous export workflow that applies only SME-approved corrections to in-memory copies of uploaded records, generates XLSX or JSON artifacts with an audit report, records export history and hashes, and serves downloads without modifying uploaded entries, snapshots, reference workbooks, or EPWD source records. Task 7 adds the React + TypeScript frontend under `frontend/` that integrates with these existing FastAPI endpoints for upload, batch history/details, verification polling, proposals, SME review, audit history, and export/download. Task 8A adds a standalone backend discovery and triage workflow that accepts analyst-exported distinct values (XLSX/JSON), compares them read-only with the configured MasterList, and generates a three-sheet XLSX discovery report without official website research or AI/LLM calls. Task 8A.1 extends that workflow to category-specific matching for `CPUModel`, `instanceType`, `ServerOEM`, and `OS` through a versioned category registry and a configurable, read-only reference loader; `GPU` remains unsupported. Task 8A.2 makes that discovery workflow the primary React experience: analysts upload RStudio distinct-value exports on Discover Entries, review classifications on the discovery results page, and download the generated XLSX report, while the existing upload/source-fetch/proposal/review/export screens remain available under a separate Reference verification navigation group. Task 9A adds a deterministic official source registry seeded from uploaded reference-list source URLs, an AMD EPYC catalog adapter that discovers product pages and models from configured catalog URLs and extracts specs from fetched snapshots, exact-identity comparison against the AMD CPU reference entries, and a headless XLSX change report with printed run metrics. Nothing is auto-published and no LLM is used.

## Status at a glance

| Area | Status |
|---|---|
| Read-only gap analysis | **Implemented** |
| RapidFuzz candidate suggestions | **Implemented** |
| Analyst export discovery and triage (Task 8A) | **Implemented; backend API and React UI, no website or LLM** |
| Multi-category MasterList matching (Task 8A.1) | **Implemented for CPUModel, instanceType, ServerOEM, and OS; GPU unsupported** |
| Discovery-first frontend workflow (Task 8A.2): upload, results, report download, history, reference baseline | **Implemented; discovery is the primary navigation group** |
| Official source registry, AMD EPYC catalog discovery, and headless XLSX change report (Task 9A) | **Implemented; deterministic, local only, proposals only, no LLM** |
| MasterList XLSX/JSON upload, entry persistence, and batch APIs | **Implemented** |
| Approved official product-page fetching and evidence snapshots | **Implemented; initial allowlist** |
| AMD CPU specification extraction and evidence-backed proposals | **Implemented; deterministic, no LLM** |
| SME review, grouped approval, and versioned audit history | **Implemented; backend API and React UI** |
| Approved-only MasterList export (XLSX/JSON), audit report, export history, downloads | **Implemented; backend API, React UI, local artifact storage** |
| Local synthetic EPWD 3.0 generation and schema checks | **Implemented; retained development utility** |
| Multi-vendor specification extractors | **Planned** |
| Versioned reference knowledge base | **Planned** |
| React frontend for MasterList automation | **Implemented; local Vite app, discovery-first navigation, POC reviewer identity** |
| LLM or external AI API | **Not implemented** |

## Current architecture

1. **MasterList gap analysis** (`backend/app/masterlist_analyzer.py`) reads only allowlisted fields from `compute_benchmark_dw_synthetic`, counts distinct values, normalizes safe formatting differences, and compares them with the configured workbook.
2. **Candidate matching** (`backend/app/masterlist_suggestions.py`) only considers values reported as `UNMATCHED` or `AMBIGUOUS`. RapidFuzz ranks workbook-derived candidates; identifier guards and available metadata checks reduce unsafe matches. Suggestions require human verification.
3. **Reference workbook parsing** (`backend/app/hygiene/masterlist.py`) loads the configured workbook without writing to it. Its deterministic standardization functions are also used by the retained legacy pipeline.
4. **Source evidence fetching** (`backend/app/source_fetching.py`, `backend/app/source_fetch_service.py`) validates product-page URLs against the configurable official-domain allowlist, checks robots.txt, pins DNS-resolved public IPs, fetches HTML without executing JavaScript, and stores immutable cleaned-text snapshots. Batch/job/source/snapshot persistence is limited to `masterlist_automation_poc`.
5. **Specification extraction and comparison** (`backend/app/spec_extraction/`, `backend/app/spec_comparison.py`, `backend/app/proposal_service.py`) deterministically extracts supported AMD CPU attributes from existing cleaned-text snapshots through a pluggable extractor registry. Every verified attribute keeps exact supporting text and snapshot metadata; fabricated values fail validation. Comparisons use existing workbook field mappings and safe unit normalization, gate on exact SKU identity, and store proposals in `masterlist_automation_poc.extractions` and `masterlist_automation_poc.proposals` without modifying uploaded entries or snapshots.
6. **SME review and audit history** (`backend/app/review_service.py`) records reviewer decisions (`APPROVE`, `REJECT`, `REQUEST_CHANGES`) in append-only `masterlist_automation_poc.decisions`, updates proposal review state with optimistic version checks, and derives compatible `masterlist_automation_poc.review_groups` without grouping different SKUs or different source evidence. Group decisions require every member proposal to be pending and compatible, use MongoDB transactions when supported, and otherwise roll back proposal/group changes and remove inserted decision records on failure rather than reporting partial success. Decisions authorize export; they never modify `uploaded_entries`, snapshots, or workbooks.
7. **Approved-only export** (`backend/app/export_service.py`) reads uploaded entries and their proposals, selects only `review_status = approved`, re-validates each linked decision, proposal version, evidence, original value, target path, and conflict rules, then applies approved values to deep-copied records. It generates a new XLSX or JSON artifact with an optional audit report, stores export metadata and SHA-256 hashes in `masterlist_automation_poc.exports`, and writes files to a controlled local export directory outside Git. Export never modifies uploaded entries, snapshots, proposals, decisions, original files, or production databases.
8. **API and database access** (`backend/app/main.py`, `backend/app/database/mongodb.py`) expose health, gap/suggestion, upload/batch, dashboard readiness metrics, source-fetch, proposal, review, and export endpoints. Gap analysis and suggestions read only `compute_benchmark_dw_synthetic`; upload, batch, source-fetch, proposal, review, and export APIs use only `masterlist_automation_poc`. All these paths refuse non-local MongoDB hosts.
9. **Verification readiness breakdown** (`backend/app/verification_readiness.py`, `GET /masterlist/dashboard/metrics`) classifies every entry in completed batches into `verifiable_pending`, `verified_or_processed`, or `not_verifiable` with a reason (`no_source_url`, `unsupported_list_type`, `domain_not_allowlisted`, `no_extractor_for_source`). Supported list types come from the extractor registry and accepted domains come from the configured allowlist through the existing URL validator, so nothing is hardcoded. The breakdown is computed on read and never mutates stored entries, snapshots, proposals, decisions, or exports.
10. **Analyst export discovery and triage** (`backend/app/masterlist_discovery.py`, `backend/app/discovery_registry.py`, `backend/app/discovery_reference.py`, `backend/app/discovery_matching.py`, `backend/app/discovery_rules.py`, `backend/app/discovery_report.py`) parses analyst-exported distinct values (Format A columns or a single distinct-value column), resolves category-specific context, and compares them read-only with the configured MasterList. A versioned category registry declares each category's identity, required context, normalization, matching strategy, identifier protections, and junk scopes, so the pipeline has one dispatch point instead of per-category conditionals. Values are classified as exact, normalized, possible alias, possible new entry, junk/placeholder, unresolved, or no reference data. RapidFuzz candidates reuse the existing identifier guards; versioned junk rules are exact and field-scoped. Frequency is aggregated per value and per composite identity for prioritization, and discovery jobs/results are stored in `masterlist_automation_poc.masterlist_discovery_jobs`. No website fetching, AI, or LLM calls occur in Task 8A or 8A.1.
11. **Discovery-first React frontend** (`frontend/src/pages/DiscoverEntriesPage.tsx`, `DiscoveryResultsPage.tsx`, `DiscoveryHistoryPage.tsx`, `ReferenceBaselinePage.tsx`, `frontend/src/services/masterlistApi.ts`, `frontend/src/services/discoverySession.ts`) calls only the existing discovery endpoints: `POST /masterlist/discovery/upload`, `GET /masterlist/discovery/{discovery_id}`, and `GET /masterlist/discovery/{discovery_id}/download`. The history and reference-baseline screens make no API calls because no listing or baseline-summary endpoint exists, and the most recent discovery is remembered in browser memory only for the current session. No screen reads MongoDB or holds credentials.
12. **Official source registry and AMD catalog discovery (Task 9A)** (`backend/app/source_registry.py`, `backend/app/catalog_discovery.py`, `backend/app/catalog_comparison.py`, `backend/app/catalog_report.py`, `backend/run_catalog_report.py`) stores every official source URL from uploaded reference lists in `masterlist_automation_poc.source_registry` (allowlisted or blocked), discovers AMD EPYC product pages and canonical model names from configured catalog URLs through the existing fetcher and snapshot store, extracts specs with the existing AMD CPU extractor while re-checking that every value appears in page text, compares discovered products with AMD CPU reference entries using exact SKU identity, and writes a deterministic XLSX change report from a headless command. No LLM is used, nothing is auto-published, and uploaded entries are never modified.
13. **Persisted catalog runs and read-only monitoring (Task 9B)** (`backend/app/catalog_run_store.py`, `backend/app/config.py`, `backend/app/main.py`, `frontend/src/pages/Dashboard.tsx`, `frontend/src/pages/CatalogReportPage.tsx`, `frontend/src/pages/SourceRegistryPage.tsx`) uses a configurable honest fetch identity (`CATALOG_USER_AGENT`: tool name, version, contact — never a browser-impersonating string; a refused request is recorded as a fetch failure and reported, never retried under a different identity), persists each CLI run idempotently by `run_id` into `masterlist_automation_poc.catalog_runs` and `catalog_findings`, records a per-entry recall-gap reason for unmatched `amd.com` reference entries (`not_in_configured_catalogs`, `possible_naming_mismatch` with a suggestion-only closest candidate, `catalog_fetch_failed`) in the XLSX `Recall Gaps` sheet and the stored run, and exposes read-only monitoring: a dashboard latest-run section plus the `Catalog Report` and `Source Registry` pages backed only by `GET` endpoints. The UI never triggers fetches and never approves anything; every number comes from a backend response, and with no data it shows `No run yet` with the CLI command to run.

The configured workbook is the only candidate source. The synthetic `processor_catalog` collection is never treated as reference knowledge. The workbook has no approval-status field; API responses therefore identify its approval status as `not_recorded_in_workbook`, and suggestions must not be interpreted as approved values.

## Repository structure

```text
backend/
  app/
    main.py                       # FastAPI health, upload, batch, gap, suggestion, fetch, proposal, review, export, and read-only catalog-run/registry endpoints
    config.py                     # Environment-based settings
    database/mongodb.py           # Local-only MongoDB connection guard and helpers
    masterlist_analyzer.py        # Allowlisted read-only gap analysis
    masterlist_suggestions.py     # RapidFuzz candidate ranking
    masterlist_uploads.py         # In-memory XLSX/JSON validation and metadata extraction
    masterlist_discovery.py       # Analyst export parsing, discovery classification, job storage
    discovery_registry.py         # Versioned category registry (identity, context, matching, protections)
    discovery_reference.py        # Configurable, read-only per-category reference loader
    discovery_matching.py         # Category-specific deterministic matching strategies
    discovery_rules.py            # Versioned, field-scoped junk/placeholder rules
    discovery_report.py           # Three-sheet XLSX discovery report generation
    masterlist_upload_store.py    # Batch lifecycle, entry persistence, and indexes
    source_fetching.py            # URL validation, pinned HTTPS, robots, retries, parsing
    source_fetch_service.py       # Source registry, immutable snapshots, cache, job progress
    source_registry.py            # Task 9A official source registry (allowlisted/blocked, seeded from uploads)
    catalog_discovery.py          # Task 9A AMD EPYC catalog adapter and product evidence collection
    catalog_comparison.py         # Task 9A exact-identity comparison, findings, run ID, metrics/recall
    catalog_report.py             # Task 9A deterministic XLSX change report (Change Report, Summary, Recall Gaps sheets)
    catalog_run_store.py          # Task 9B idempotent run persistence (catalog_runs/catalog_findings)
    spec_extraction/
      __init__.py                 # Extractor registry exports
      base.py                     # Pluggable extractor interface and evidence validation
      amd_cpu.py                  # Deterministic AMD CPU page extractor
      units.py                    # Unit normalization and SKU tokenization
    spec_comparison.py            # Field mapping, identity checks, and comparison statuses
    proposal_service.py           # Extraction/proposal persistence, indexes, batch analysis
    review_service.py             # SME decisions, audit history, grouped review, review indexes
    export_service.py             # Approved-only XLSX/JSON export, conflict checks, audit, exports collection
    verification_readiness.py     # Per-entry verification readiness breakdown and deprecated legacy count
    hygiene/
      masterlist.py               # Shared workbook parser; legacy standardization
      pipeline.py                 # Legacy opt-in hygiene writer
    synthetic_data/
      data_dictionary.py          # EPWD dictionary and processor schema assumptions
      generator.py                # Reproducible synthetic dataset generator
      schema_validation.py        # Reference-schema validation
      analyzer.py                 # Legacy synthetic data profiling/rules
      ml_anomaly.py               # Legacy Isolation Forest report
  seed_synthetic_data.py          # Guarded local synthetic-data seeder
  profile_synthetic_data.py       # Legacy read-only synthetic profiler
  run_hygiene.py                  # Legacy opt-in output writer
  run_catalog_report.py           # Task 9A headless catalog discovery + comparison CLI
frontend/
  index.html                      # Vite entry for the MasterList React frontend
  package.json                    # React, TypeScript, Vite, Tailwind, Vitest scripts
  vite.config.ts                  # Dev server and /masterlist, /health API proxy
  legacy/index.html               # Retained standalone CPU Run Desk prototype (/ui/ mount)
  src/
    App.tsx, main.tsx             # Router and app entry
    pages/                        # Discovery-first: Dashboard, DiscoverEntries, DiscoveryResults, DiscoveryHistory,
                                  # ReferenceBaseline, WorkspacePicker; verification: Upload, Batches, BatchDetails,
                                  # Verification, Proposals, Review, Audit, Export
    components/                   # Layout (grouped navigation), common, proposal, review, and audit UI components
    services/                     # Central fetch wrapper, typed MasterList/discovery API client, session discovery memory
    hooks/                        # In-memory POC reviewer identity context
    types/, utils/, test/         # API types (including discovery job/reference shapes), formatting/safety helpers, test utilities
sample_data/
  .gitkeep                       # Client-provided schemas/workbooks are not tracked
reports/                          # Existing generated synthetic-profile reports
tests/                            # API, analyzer, generator, and legacy regression tests
  fixtures/synthetic_analyst_exports/  # Labelled synthetic analyst exports for Task 8A.1
```

Legacy profiling and hygiene files remain because they are referenced by command-line entry points and current tests. Removing or relocating them would break tested functionality without helping the current MasterList workflow. The existing `/ui/` prototype is likewise retained but is not part of this project phase.

## Setup

Requirements: Python 3.10+ and a **local** MongoDB server.

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
py -m pip install -r backend\requirements.txt
Copy-Item backend\.env.example backend\.env
```

`backend\.env` is ignored by Git. Defaults target `mongodb://localhost:27017`. Do not point this project at production. MongoDB access used by the application and retained scripts is restricted to local loopback hosts. Gap analysis and suggestions use the fixed synthetic source database; upload and batch APIs use the separate fixed `masterlist_automation_poc` database.

AMD-provided schemas, the data dictionary, and MasterList workbooks under `sample_data/` are intentionally excluded from Git until repository storage is explicitly approved. The complete local test suite, synthetic generator, and legacy profiler require those files; a clean checkout needs them provisioned through an approved private process before those commands can run.

| Setting | Purpose | Default |
|---|---|---|
| `MONGODB_URI` | Local MongoDB URI | `mongodb://localhost:27017` |
| `MONGODB_DATABASE` | Database used by `/health/db` | `amd_ai_data_hygiene` |
| `MONGODB_SOURCE_DATABASE` | Synthetic EPWD source for gap analysis, suggestions, and legacy pipeline | `compute_benchmark_dw_synthetic` |
| `MONGODB_HYGIENE_DATABASE` | Separate output database for the legacy writer only | `compute_benchmark_hygiene_synthetic` |
| `MASTERLIST_PATH` | Local combined reference workbook path | `sample_data/MasterList_v3.xlsx` |
| `MASTERLIST_REFERENCE_FILES` | Optional JSON mapping of category to its own reference workbook (read-only) | empty |
| `MASTERLIST_MANUFACTURER_ALIASES` | Optional JSON mapping of approved manufacturer aliases | empty |
| `MONGODB_SERVER_SELECTION_TIMEOUT_MS` | MongoDB server-selection timeout | `5000` |
| `OFFICIAL_SOURCE_DOMAINS` | Comma-separated official host roots; subdomains are allowed | `amd.com,intel.com,dell.com,aws.amazon.com,learn.microsoft.com,cloud.google.com` |
| `AMD_EPYC_CATALOG_URLS` | Comma-separated AMD EPYC catalog/listing URLs used by Task 9A catalog discovery | EPYC series catalog pages for 4004, 4005, 7002, 7003, 8004, 8005, 9004, and 9005 |
| `CATALOG_CONTACT_ADDRESS` | Contact address included in the honest catalog fetch identity (Task 9B) | `masterlist-automation@example.invalid` |
| `CATALOG_USER_AGENT` | Honest User-Agent for catalog discovery fetches (tool name, version, contact). Browser-impersonating strings are never used; a refused request is recorded as a fetch failure and reported instead of being retried under another identity | `MasterList-Catalog-Discovery/1.0 (+contact: masterlist-automation@example.invalid)` |
| `SOURCE_FETCH_TIMEOUT_SECONDS` | Per-request socket timeout | `10` |
| `SOURCE_FETCH_MAX_BYTES` | Maximum response body size (maximum 20 MiB) | `2097152` |
| `SOURCE_FETCH_RETRY_ATTEMPTS` | Attempts for network errors, 429, and 5xx | `3` |
| `SOURCE_FETCH_RATE_LIMIT_SECONDS` | Minimum interval between requests per approved domain | `1` |
| `SOURCE_FETCH_CACHE_TTL_SECONDS` | Reuse window for successful snapshots | `86400` |
| `SOURCE_FETCH_USER_AGENT` | HTTP User-Agent used by the fetcher | `AMD-MasterList-EvidenceBot/1.0` |
| `MASTERLIST_EXPORT_DIR` | Local directory for generated export artifacts; keep outside Git | `~/.amd_masterlist_automation/exports` |
| `VITE_API_PROXY_TARGET` | Vite dev-server proxy target for `/masterlist` and `/health` | `http://127.0.0.1:8000` |
| `VITE_API_BASE_URL` | Optional frontend API origin when not using the dev proxy (same-origin/reverse-proxy only; FastAPI has no CORS middleware) | empty (relative URLs) |

The MasterList workbook is a local input and is excluded from Git. If it is absent or does not contain values for a requested field, the gap API marks matching `PENDING` and the suggestion API returns `REFERENCE_DATA_UNAVAILABLE`.

## Run the API

From the repository root:

```powershell
uvicorn backend.app.main:app --reload --env-file backend\.env
```

OpenAPI documentation is available at `http://127.0.0.1:8000/docs`. The existing `/ui/` route serves the retained standalone prototype (`frontend/legacy/index.html`); it is not connected to these MasterList endpoints. The primary React frontend lives under `frontend/` and is described next.

## Run the frontend

Requirements: Node.js 18+ with npm (use WSL or a shell where `node` and `npm` are on `PATH`), the FastAPI backend running locally, and a local MongoDB server configured through `backend\.env` as described above. Do not point the backend at production.

1. Start MongoDB locally and create `backend\.env` from `backend\.env.example` if you have not already.
2. Start the backend from the repository root:

   ```powershell
   uvicorn backend.app.main:app --reload --env-file backend\.env
   ```

3. Install dependencies and start the Vite dev server from `frontend/`:

   ```powershell
   cd frontend
   npm install
   npm run dev
   ```

4. Open `http://localhost:5173` in a browser.

In local development the Vite server proxies `/masterlist` and `/health` to `http://127.0.0.1:8000` (override with `VITE_API_PROXY_TARGET`). Leave `VITE_API_BASE_URL` unset for the dev proxy. The FastAPI app has no CORS middleware, so setting `VITE_API_BASE_URL` only works when the frontend and API are served from the same origin or behind a reverse proxy. No credentials, AI keys, production URLs, or direct MongoDB access are used by the frontend.

If the frontend runs in WSL while the backend runs on Windows, the Vite proxy must be able to reach the backend across the WSL/Windows boundary. Default NAT networking keeps the two isolated — Windows loopback is not reachable from WSL and the Windows firewall blocks the remaining interfaces — so every proxied call returns `500` and the dashboard shows an `Internal Server Error` alert. The supported local setup is mirrored networking: add `[wsl2]` with `networkingMode=mirrored` to `%USERPROFILE%\.wslconfig`, run `wsl --shutdown`, then restart both dev servers. Mirrored mode shares the Windows network stack, so the proxy's default `http://127.0.0.1:8000` target works while the backend keeps listening on loopback only. Do not bind the backend to `0.0.0.0`, do not add CORS middleware, and do not open firewall ports for local development.

Restart both dev servers after pulling changes. A Vite or uvicorn process started from older code keeps serving that code (a stale backend answers `404` for endpoints it predates), and `vite.config.ts` enables polling file watching because native file-system events are unreliable when the repository lives on a Windows drive mounted in WSL — restart `npm run dev` after editing `vite.config.ts`.

Other useful commands, from `frontend/`:

```powershell
npm run typecheck    # TypeScript type check
npm test             # Vitest + Testing Library tests with mocked API responses
npm run build        # Type check + production build into frontend/dist
npm run preview      # Preview the built app locally
```

### MasterList discovery workflow (primary)

The application starts after an analyst has exported distinct values from RStudio. It does not run RStudio
queries, extract EPDW data, clean benchmark data, or analyze performance. The existing MasterList workbooks are
the reference baseline, and analysts no longer upload the baseline for discovery.

The sidebar groups the screens by workflow:

| Group | Screens |
|---|---|
| Primary workflow | Dashboard (`/`), Discover Entries (`/discover`), Discovery History (`/discover/history`) |
| Reference verification | Batch History (`/batches`), Upload Reference List (`/upload`), Correction Proposals (`/proposals`), SME Review (`/review`), Audit History (`/audit`), Export (`/export`) |
| Reference | Reference Baseline (`/reference-baseline`) |

Steps for an analyst:

1. Export the distinct values from the RStudio query. Two shapes are accepted (maximum 20 MB, `.xlsx` or `.json`):
   a column export with `field_name`/`raw_value` columns plus optional `frequency` and context columns, or a
   single-column export of distinct values.
2. Open **Discover Entries** (`/discover`) and use the **Upload Extracted Values** panel: drop or choose the file,
   select the MasterList category (`CPUModel`, `instanceType`, `ServerOEM`, or `OS`), and enter the field name when
   the export is a single-column JSON payload (the page reads the JSON payload to detect this). The `GPU` option is
   disabled because no reliable reference dataset exists yet.
3. Submit. The page calls `POST /masterlist/discovery/upload`, shows structured validation errors when the file is
   rejected, and opens the results page for the new discovery ID.
4. Review the results (`/discover/:discoveryId`): input totals, distinct values, total affected frequency,
   registry version, the seven classification counts, reference source/status/approval, and the provisional
   classifications notice. Possible aliases are suggestions, possible new entries are provisional,
   `NO_REFERENCE_DATA` means a missing reference workbook rather than a new product, and a fuzzy candidate is
   never presented as verified.
5. Download the generated XLSX report from the results page (`GET /masterlist/discovery/{discovery_id}/download`).
   The report contains Summary, Discovery Results, and Unmatched Priorities, and the browser does not modify it.
6. **Discovery History** (`/discover/history`) explains that no discovery listing API exists yet and links to the
   most recent run from the current session. That shortcut is browser memory only and is cleared on reload.

Screen-to-endpoint mapping:

| Screen | Request |
|---|---|
| Discover Entries | `POST /masterlist/discovery/upload` |
| Discovery Results | `GET /masterlist/discovery/{discovery_id}` and `GET .../download` |
| Discovery History | none — the listing endpoint does not exist yet |
| Reference Baseline | none — configuration only, no baseline summary endpoint |
| Dashboard | existing batch/metrics endpoints plus `GET /masterlist/discovery/{discovery_id}` for the session run |

Dashboard behaviour: the primary cards show Existing Matches (exact + normalized), Possible Aliases, Possible New
Entries, Unresolved Values, and Missing Reference Data for the most recent discovery run in this session.
"Discovery Jobs" shows **Not available** because no discovery listing/aggregate endpoint exists, and no baseline
reference upload is counted as active discovery work. Verification metrics remain in a separate secondary section.

**Discover Entries is not the reference-verification upload.** `POST /masterlist/upload` belongs to the
verification workflow and is never used for analyst distinct-value exports. The distinction is:

- **Discovery** — analyst export → compare with the existing MasterList baseline → read-only discovery report.
  Nothing is written to the MasterList and no correction proposal is created.
- **Verification** — existing MasterList list → official source checks → correction proposals → SME approval →
  approved-only export.

Task 8A discovery results are not connected to correction proposals; that integration is Task 8B and is not
implemented.

**Reference Baseline** (`/reference-baseline`) is read-only. It documents the configured reference workbooks
(`MASTERLIST_REFERENCE_FILES`, then the category sheet in `MASTERLIST_PATH`, then the registry defaults under
`sample_data/`), the expected sheets, and the identity rules per category. Because the workbooks carry no approval
metadata, every category is shown as `approval_not_verified`; no category is labeled SME-approved, and the page
shows "Configuration only" instead of inventing availability or candidate counts. Per-run availability, candidate
counts, and extraction issues appear on the discovery results page for that job.

### Local reference-verification end-to-end workflow

The screens below remain the existing verification workflow. They are preserved and reachable from the
Reference verification navigation group; discovery is described above.

1. Open the Dashboard (`/`). The primary section summarizes MasterList discovery (see above); the secondary "Reference verification" section shows metrics derived from real backend responses: "Rows uploaded" (entries across completed batches), "Ready to verify" (`verifiable_pending`), and "Cannot be verified yet" with a reason breakdown (`no_source_url`, `unsupported_list_type`, `domain_not_allowlisted`, `no_extractor_for_source`). "Pending verification" is replaced by these readiness metrics. Unavailable metrics display "Not available" rather than fabricated numbers.
2. Upload an `.xlsx` or `.json` MasterList (maximum 20 MB) on `/upload`, choosing a list type when needed. This is the reference-verification upload, not the discovery workflow. The file is validated in the browser, sent to `POST /masterlist/upload`, and the batch details page shows status, batch ID, list type, record count, and validation errors.
3. Browse upload history on `/batches` and open a batch on `/batches/:batchId` to inspect metadata, per-entry verification breakdown, paginated original entries, and source URLs. If the batch has zero verifiable rows (for example `OS_data.xlsx`), "Start source verification" is disabled and a short explanation is shown.
4. Start source fetching on `/batches/:batchId/verify`. The page shows the same per-batch verification breakdown and keeps "Start source verification" disabled with an explanation when there are no verifiable rows. It polls `GET /masterlist/fetch-jobs/{job_id}` until the job completes or fails, stops polling on terminal states/unmount, and enables specification analysis only after fetching completes. Trigger `POST /masterlist/batches/{batch_id}/analyze` to create proposals.
5. Inspect proposals on `/batches/:batchId/proposals`, filtered by comparison or review status. Evidence snippets, exact supporting text, snapshot references, and official source links can be expanded; proposals are clearly marked as suggestions until an SME approves them.
6. Review proposals on `/batches/:batchId/review`. Enter a Reviewer ID (clearly labeled POC-only and unauthenticated), confirm approvals through a dialog, provide a reason for rejection/request changes, and review backend-generated groups with affected counts and evidence before confirming. The UI sends `expected_proposal_version` and a unique `request_id` per action and reloads state on HTTP 409 conflicts.
7. View read-only audit history on `/batches/:batchId/audit` for batch decisions or a proposal's chronological history. No edit or delete controls are provided.
8. Create an export on `/batches/:batchId/export` (XLSX or JSON, optional audit report), inspect the export summary, conflicts, and applied approved corrections, and download the generated file. Only SME-approved corrections are applied to a generated copy; export never updates uploaded entries, snapshots, decisions, or any production MongoDB dataset.

## Implemented API

### Upload a MasterList

```text
POST /masterlist/upload
Content-Type: multipart/form-data
file=<.xlsx or .json>
list_type=<optional: CPU, Cloud instance, OEM server, GPU, or OS>
Idempotency-Key=<optional key to safely retry this upload>
```

Uploads are read and parsed in memory; the original file is not changed or saved. The 20 MiB size limit is enforced from the file bytes. XLSX list types are detected from recognized sheet names or required column signatures; use `list_type` to select a type from an otherwise generic sheet name. A JSON export must be an object with a `list_type` (or `type`) and a `rows` array of objects. `list_type` may also be supplied as a multipart field.

Required columns:

| List type | Required columns |
|---|---|
| CPU | `CPUModel`, `Family`, `Model`, `CPUManufacturer` |
| Cloud instance | `instanceType`, `CPUModel`, `CloudProvider`, `Family` |
| OEM server | `Manufacturer`, `Model` |
| GPU | `GPUModel` or `Model`, and `GPUManufacturer`, `Manufacturer`, or `Vendor` |
| OS | `Canonical Value (Enum)` or `Canonical Value` |

The GPU columns are an initial POC assumption because the current reference parser does not define a GPU schema. Required values must be non-empty. Source URL fields are recognized by common headers such as `Source URL`, `Official URL`, `Product URL`, or `URL`. URLs are extracted only; the endpoint never visits them. The batch summary removes query strings and fragments, and URLs containing embedded credentials are rejected. `uploaded_entries.source_url` retains the original source value, as does `original_fields`.

Valid uploads return HTTP 201 after all parsed entries are persisted; invalid uploads return HTTP 422 with a rejected-batch summary and validation errors. Batch metadata is stored in the fixed local database `masterlist_automation_poc`, collection `masterlist_upload_batches`. Valid row data is stored separately in `uploaded_entries`; raw file bytes are not stored. Each entry retains `original_fields`, the detected list type, 1-based row number, product key, optional source URL, `verification_status: "pending"`, and UTC `uploaded_at`.

The batch lifecycle is `processing` → `completed`, or `processing` → `failed` if entry persistence fails. Validation failures are recorded as `rejected`. Entries are only returned by the entries API after the batch is `completed`; partial rows from a failed attempt remain hidden from that API. A safe `failure_reason` is recorded without copying database exception details or uploaded values. Retrying an upload with the same optional `Idempotency-Key` and identical file reuses the batch ID; a completed batch is returned with HTTP 200, while a failed batch is retried and returns HTTP 201 on success. Failed rows are upserted by `(batch_id, row_number)` so retries do not duplicate entries. Reusing the key for different content returns HTTP 409. A request using a key for a batch still being processed returns HTTP 409. Without the header, each request creates a new batch.

The app creates indexes on batch ID and product key, plus a unique `(batch_id, row_number)` index for entries and a unique batch ID index. Writes and reads for these APIs are refused unless the configured MongoDB URI points to one local loopback host; only `masterlist_automation_poc` is selected, never the EPWD or production database. Upload persistence uses a visible batch-status gate rather than a MongoDB multi-document transaction, so incomplete batches cannot be mistaken for completed uploads.

### Fetch official source evidence

```text
POST /masterlist/batches/{batch_id}/fetch-sources?refresh=false
GET  /masterlist/fetch-jobs/{job_id}
```

The POST accepts only a completed batch. It extracts distinct `source_url` values from that batch's entries, removes query strings/fragments during canonicalization, rejects homepages and any URL outside the configured allowlist, and queues a background job. It returns HTTP 202 with a job ID, queued status, and total source count; it does not wait for network fetches. `refresh=true` bypasses the successful-snapshot cache.

Initial approved domain roots are `amd.com`, `intel.com`, `dell.com`, `aws.amazon.com`, `learn.microsoft.com`, and `cloud.google.com`; each root and its subdomains are accepted, but lookalikes and other hosts are rejected. Fetches require HTTPS on port 443, no URL credentials, a non-root product path, and public DNS answers. Every redirect is independently checked against the allowlist, DNS safety rules, homepage restriction, and that host's robots.txt rules. DNS is resolved for each request, all answers must be globally routable, and the connection is pinned to a validated IP while TLS verifies the original hostname. Environment proxy settings are not used.

The fetcher uses a configurable timeout, response-byte ceiling, exponential retries for network failures/429/5xx, process-local per-domain rate limiting, and configured User-Agent. It refuses files and non-HTML content without reading non-HTML response bodies, does not execute JavaScript, and parses visible HTML text while excluding script/style content. Robots.txt errors other than 404 are fail-closed. This POC does not crawl links or fetch general homepages.

The source registry is `masterlist_automation_poc.sources`, immutable evidence records are appended to `masterlist_automation_poc.snapshots`, and job state is stored in `masterlist_automation_poc.fetch_jobs`. Each snapshot records source ID, requested canonical URL, final redirect URL when successful, fetch timestamp, HTTP status, SHA-256 of cleaned text, cleaned text, fetch outcome/error category, parser version, and its network-fetch/cache indicator. Cache hits reuse a recent successful snapshot within the configured TTL and are recorded as cached job results; no snapshot is created or modified for a cache hit. Explicit refresh creates a new snapshot and never overwrites prior evidence. Source records are deduplicated by canonical URL.

Job polling reports status, source total, completed/failed/cached counts, and categorized error counts. URLs rejected before a fetch contribute only their error category; the rejected user-supplied URL is not written to the job. No uploaded-entry fields or approved workbooks are modified.

Example enqueue response:

```json
{"job_id":"<uuid>","status":"queued","total_sources":2}
```

Example job response:

```json
{
  "job_id": "<uuid>",
  "batch_id": "<uuid>",
  "status": "completed",
  "total_sources": 2,
  "completed": 1,
  "failed": 0,
  "cached": 1,
  "error_summary": {}
}
```

Security and operations limitations: the domain allowlist is configuration, not an approval workflow; maintainers must verify that each enabled site permits this use under its terms. robots.txt is honored but is not a substitute for legal or contractual review. DNS pinning and IP checks reduce SSRF and rebinding risk but are not a replacement for outbound network egress controls. Rate limits are per process and may not coordinate across multiple application workers. Jobs run through the API process's background-task mechanism, not a durable worker queue, so a process stop may interrupt a job. The fetch parser stores cleaned page text; structured product facts are extracted separately from stored snapshots by the proposal workflow, which never modifies snapshots or automatically applies corrections.

Example successful response:

```json
{
  "batch_id": "5b1cfd6f-87b0-42db-a159-32030e65c018",
  "filename": "cpu-masterlist.json",
  "list_type": "CPU",
  "upload_timestamp": "2026-12-22T06:58:00Z",
  "row_count": 1,
  "entry_count": 1,
  "column_names": ["CPUModel", "Family", "Model", "CPUManufacturer"],
  "product_identifiers": ["AMD EPYC 9654"],
  "source_urls": [],
  "processing_status": "completed",
  "validation_errors": []
}
```

### Extract specifications and generate proposals

```text
POST /masterlist/batches/{batch_id}/analyze
GET  /masterlist/batches/{batch_id}/proposals?limit=100&offset=0&comparison_status=&review_status=
```

`POST /masterlist/batches/{batch_id}/analyze` requires a completed batch and uses only snapshots already stored in `masterlist_automation_poc.snapshots`; it does not fetch the network. For each CPU entry with a valid allowlisted `source_url`, it selects the latest successful snapshot for that canonical URL, runs the matching extractor, persists an extraction record, and creates pending proposals. Entries without a snapshot, with an unsupported source/extractor, or with a list type other than `CPU` are skipped and counted in the response summary (`entries_total`, `entries_analyzed`, `entries_skipped`, `skip_reasons`, `snapshots_used`, `extractions_created`, `extractions_reused`, `proposals_created`, `proposals_existing`, `proposal_status_summary`). Non-completed batches return HTTP 409; unknown batches return HTTP 404; non-local database configuration returns HTTP 503.

The current extractor (`amd_cpu`, parser version `amd-cpu-text-v1`) supports AMD CPU product pages only. It deterministically reads labels and values from the stored cleaned page text for product name, processor model/SKU, core count, thread count, base clock, boost clock, L3 cache, TDP, and socket. Missing attributes are never invented. Each verified attribute records its source URL, snapshot ID, exact supporting text, extraction method, parser version, and UTC extraction timestamp. Supporting text must occur in the snapshot and must contain the extracted value; failed validations are discarded and remain unverified. The `SpecificationExtractor` interface and registry in `backend/app/spec_extraction/` are designed so Intel, Dell, AWS, Azure, and GCP extractors can be added later without changing proposal storage or comparison logic. No external LLM or AI service is called.

Comparison runs only when the page product identity matches the uploaded entry's SKU exactly, preserving suffixes such as `9654` versus `9654P`. Missing or ambiguous page/entry identities flow to `IDENTITY_MISMATCH` or `CANNOT_VERIFY` without comparing specifications. Field names are mapped from the existing workbook/parser conventions (`CPUModel`, `No.ofCores`, `Threads`, `Base Clock`, `Max Boost Clock`, `L3 Cache`, `Default TDP`, `Socket`, and other supported aliases). Numeric units are normalized safely (GHz/MHz, KB/MB/GB, mW/W/kW); ambiguous unitless clock values are not guessed. Each comparison is classified as `VERIFIED`, `FORMAT_DIFFERENCE`, `PROPOSED_CHANGE`, `CANNOT_VERIFY`, or `IDENTITY_MISMATCH`; missing attributes or missing original values are never treated as proof of a correction.

Proposals are stored in `masterlist_automation_poc.proposals` and extraction records in `masterlist_automation_poc.extractions`. Each proposal includes `proposal_id`, `batch_id`, `uploaded_entry_id`, `product_key`, `field_path`, `original_value`, `proposed_value`, `comparison_status`, `evidence_reference`, embedded `evidence`, `source_url`, `snapshot_id`, `parser_version`, `review_status` (`pending`), and `created_at`. Unique indexes on proposal identity `(batch_id, snapshot_id, uploaded_entry_id, field_path)` and extraction identity `(batch_id, snapshot_id, parser_version)` make reprocessing the same batch and snapshot idempotent. Original uploaded values, snapshots, and reference workbooks are never modified, and no proposal is automatically approved.

`GET /masterlist/batches/{batch_id}/proposals` returns paginated proposals ordered by row number, with `total`, `limit`, `offset`, and optional exact filters `comparison_status` and `review_status` (`limit` 1–500, default 100; `offset` non-negative). The response shape is intended to remain compatible with a future React review UI. Batches still processing or failed return HTTP 409; unknown batches return HTTP 404.

Example proposal response item:

```json
{
  "proposal_id": "<uuid>",
  "batch_id": "<uuid>",
  "uploaded_entry_id": "entry-1",
  "product_key": "AMD EPYC 9654",
  "field_path": "tdp",
  "source_field": "Default TDP",
  "original_value": "360W",
  "proposed_value": "360 W",
  "comparison_status": "VERIFIED",
  "review_status": "pending",
  "evidence_reference": "<extraction-id>:tdp",
  "evidence": {
    "attribute": "tdp",
    "verified": true,
    "value": "360W",
    "normalized_value": 360.0,
    "display_value": "360 W",
    "supporting_text": "Default TDP\n360W",
    "extraction_method": "text_label_next_line_v1",
    "source_url": "https://www.amd.com/en/products/processors/server/epyc/9004/amd-epyc-9654",
    "snapshot_id": "<snapshot-id>",
    "parser_version": "amd-cpu-text-v1",
    "extraction_timestamp": "2026-12-22T12:00:00Z"
  },
  "source_url": "https://www.amd.com/en/products/processors/server/epyc/9004/amd-epyc-9654",
  "snapshot_id": "<snapshot-id>",
  "parser_version": "amd-cpu-text-v1",
  "created_at": "2026-12-22T12:01:00Z"
}
```

### Review correction proposals and audit decisions

#### Review lifecycle

Proposals keep their original values, proposed values, evidence, snapshot references, and parser provenance. Review metadata adds `review_status`, `proposal_version` (starts at `1`), `reviewed_at`, `reviewed_by`, `latest_decision_id`, and `updated_at`. Stored status values follow the existing lowercase convention: `pending`, `approved`, `rejected`, and `needs_changes` (the lifecycle statuses PENDING, APPROVED, REJECTED, NEEDS_CHANGES). Request `action` values are uppercase: `APPROVE`, `REJECT`, `REQUEST_CHANGES`.

| Current status | Action | New status | Notes |
|---|---|---|---|
| `pending` | `APPROVE` | `approved` | Reason optional |
| `pending` | `REJECT` | `rejected` | Reason required |
| `pending` | `REQUEST_CHANGES` | `needs_changes` | Reason required |
| `needs_changes` | revised proposal submitted | `pending` | Increments `proposal_version`; no revision HTTP endpoint yet |

The backend service exposes `reopen_proposal_with_revision` to transition `needs_changes` to `pending` with a new `proposal_version` after a revision is submitted. `approved` and `rejected` are terminal decisions for that proposal version. Previous decisions are never overwritten or deleted; a reversal requires a new proposal version or a future explicit superseding decision workflow. Decision records are append-only.

Approval authorizes the correction to be applied by the export workflow described below. It does not modify `uploaded_entries.original_fields`, any snapshot, any original workbook, or any EPWD/production database.

#### Record a proposal decision

```text
POST /masterlist/proposals/{proposal_id}/decision
```

Request body:

```json
{
  "action": "APPROVE",
  "reviewer_id": "sme_001",
  "reason": "Verified against official AMD source",
  "expected_proposal_version": 1,
  "request_id": "8e5d4e0e-6a4f-4a7f-b3e8-9a1f3c2d7b10"
}
```

Supported actions are `APPROVE`, `REJECT`, and `REQUEST_CHANGES`. `reason` is required for `REJECT` and `REQUEST_CHANGES`. `reviewer_id`, `request_id`, and `expected_proposal_version` are required. The endpoint validates the proposal exists (HTTP 404), is in a reviewable state (HTTP 409), matches `expected_proposal_version` (HTTP 409), and has not already reached a terminal decision (HTTP 409). It records the reviewer and UTC timestamp, appends a decision record, conditionally updates the proposal review state, and returns the updated proposal with its new `decision`.

Example response:

```json
{
  "proposal_id": "<uuid>",
  "batch_id": "<batch-uuid>",
  "field_path": "core_count",
  "original_value": "64",
  "proposed_value": "96",
  "comparison_status": "PROPOSED_CHANGE",
  "review_status": "approved",
  "proposal_version": 1,
  "reviewed_at": "2026-12-22T12:30:00Z",
  "reviewed_by": "sme_001",
  "latest_decision_id": "<decision-uuid>",
  "updated_at": "2026-12-22T12:30:00Z",
  "idempotent": false,
  "decision": {
    "decision_id": "<decision-uuid>",
    "proposal_id": "<uuid>",
    "proposal_version": 1,
    "batch_id": "<batch-uuid>",
    "action": "APPROVE",
    "reviewer_id": "sme_001",
    "reason": "Verified against official AMD source",
    "decided_at": "2026-12-22T12:30:00Z",
    "previous_status": "pending",
    "new_status": "approved",
    "evidence_reference": "<extraction-id>:core_count",
    "snapshot_id": "<snapshot-id>",
    "request_id": "8e5d4e0e-6a4f-4a7f-b3e8-9a1f3c2d7b10",
    "decision_version": 1
  }
}
```

Example rejection request body (reason required):

```json
{
  "action": "REJECT",
  "reviewer_id": "sme_001",
  "reason": "Source evidence does not match this SKU variant",
  "expected_proposal_version": 1,
  "request_id": "4f8596f4-3d9a-4f1b-92be-2a0d5a8e2c31"
}
```

#### Grouped review

```text
GET  /masterlist/review-groups?batch_id=<uuid>&status=pending&limit=100&offset=0
POST /masterlist/review-groups/{group_id}/decision
```

`GET /masterlist/review-groups` supports optional `batch_id` and `status` filters plus pagination (`limit` 1–500, default 100; `offset` non-negative). Status filters are case-insensitive. Each group includes `group_id`, `batch_id`, `list_type`, `field_path`, `original_value`, `proposed_value`, `comparison_status`, `product_key`, `sku_tokens`, `evidence_summary`, `proposal_ids`, `affected_record_count`, `affected_proposal_count`, `group_status`, `review_status`, `created_at`, and `updated_at`. Unknown `batch_id` returns HTTP 404.

Grouping is derived from stored proposals and refreshed during batch analysis, single decisions, and group listing. Proposals are grouped only when they share batch ID, list type, field path, normalized original value, proposed value, comparison status, product/SKU identity tokens, and evidence/verification context (`source_url`, `snapshot_id`, parser version, evidence reference, verification reason, supporting text, extraction method, and SKU tokens). Different CPU SKUs and different source evidence are never grouped merely because values look similar. `affected_record_count` counts distinct `uploaded_entry_id` records.

The group decision endpoint accepts the same body shape as a proposal decision, with `expected_proposal_version` optional (when supplied it must match every proposal in the group; otherwise stored group versions are checked). It validates that every member proposal still exists, belongs to the complete current group membership, has compatible SKU/source evidence, is `pending`, and matches the expected version. It prevents mixed-SKU, mixed-source, partial, and partially reviewed group approvals. A successful decision creates one decision per proposal sharing one `group_decision_id` (and `group_id`, `scope: "group"`) so individual proposal traceability is preserved while recording one group decision reference. The group's `group_status`, `latest_group_decision_id`, `reviewed_at`, and `reviewed_by` are updated consistently. Group decisions support `APPROVE`, `REJECT`, and `REQUEST_CHANGES` with the same reason requirements.

If the local MongoDB deployment supports transactions (replica set/mongos), group updates and decision inserts run in one transaction. If transactions are unavailable, the service validates all members first, applies conditional updates, then records the group update and decisions, and on failure rolls back applied proposal/group state and deletes decision records inserted during the failed attempt. A partial group failure returns HTTP 409 (conflict) or HTTP 503 and never reports success; if automatic rollback itself cannot be confirmed, the API returns HTTP 503 with a manual-reconciliation message.

Example group response item:

```json
{
  "group_id": "rg-<fingerprint-prefix>",
  "batch_id": "<batch-uuid>",
  "list_type": "CPU",
  "field_path": "core_count",
  "original_value": "64",
  "proposed_value": "96",
  "comparison_status": "PROPOSED_CHANGE",
  "product_key": "AMD EPYC 9654",
  "sku_tokens": ["9654"],
  "proposal_ids": ["<uuid-1>", "<uuid-2>"],
  "affected_record_count": 2,
  "affected_proposal_count": 2,
  "group_status": "pending",
  "review_status": "pending",
  "evidence_summary": {
    "attribute": "core_count",
    "verified": true,
    "source_url": "https://www.amd.com/en/products/processors/server/epyc/9004/amd-epyc-9654",
    "snapshot_id": "<snapshot-id>",
    "parser_version": "amd-cpu-text-v1",
    "evidence_reference": "<extraction-id>:core_count",
    "supporting_text": "# of CPU Cores\n96",
    "extraction_method": "text_label_next_line_v1",
    "sku_tokens": ["9654"]
  },
  "created_at": "2026-12-22T12:01:00Z"
}
```

Example group decision request (approve; add a non-empty reason for reject/request changes):

```json
{
  "action": "APPROVE",
  "reviewer_id": "sme_001",
  "reason": "All entries in group verified against the same AMD source snapshot",
  "request_id": "a2f0d6a0-3a2e-4f0d-9a7c-5c91f6a4d2e7",
  "expected_proposal_version": 1
}
```

#### Audit history

```text
GET /masterlist/proposals/{proposal_id}/history
GET /masterlist/batches/{batch_id}/decisions?action=APPROVE&limit=100&offset=0
```

Proposal history returns chronological decisions ordered by decision timestamp and decision version, including `action`, `reviewer_id`, `reason`, `decided_at`, `previous_status`, `new_status`, `proposal_version`, `decision_version`, `evidence_reference`, `snapshot_id`, and `request_id`. Unknown proposals return HTTP 404.

Batch decisions returns paginated append-only decision records for the batch (`limit` 1–500, default 100; `offset` non-negative) with an optional exact `action` filter (`APPROVE`, `REJECT`, `REQUEST_CHANGES`). Unknown batches return HTTP 404; an invalid action filter returns HTTP 422. Decision records are never deleted or rewritten, and there are no update/delete decision endpoints.

Example proposal history response:

```json
{
  "proposal_id": "<uuid>",
  "proposal_version": 2,
  "review_status": "approved",
  "total": 2,
  "decisions": [
    {
      "decision_id": "<decision-1>",
      "proposal_id": "<uuid>",
      "proposal_version": 1,
      "batch_id": "<batch-uuid>",
      "action": "REQUEST_CHANGES",
      "reviewer_id": "sme_001",
      "reason": "Please attach an updated source snapshot",
      "decided_at": "2026-12-22T12:10:00Z",
      "previous_status": "pending",
      "new_status": "needs_changes",
      "evidence_reference": "<extraction-id>:core_count",
      "snapshot_id": "<snapshot-id>",
      "request_id": "<request-1>",
      "decision_version": 1
    },
    {
      "decision_id": "<decision-2>",
      "proposal_id": "<uuid>",
      "proposal_version": 2,
      "batch_id": "<batch-uuid>",
      "action": "APPROVE",
      "reviewer_id": "sme_001",
      "reason": "Revised proposal verified",
      "decided_at": "2026-12-22T12:20:00Z",
      "previous_status": "pending",
      "new_status": "approved",
      "evidence_reference": "<extraction-id>:core_count",
      "snapshot_id": "<snapshot-id>",
      "request_id": "<request-2>",
      "decision_version": 2
    }
  ]
}
```

#### MongoDB collections and indexes

All review writes are limited to the fixed local database `masterlist_automation_poc`:

- `proposals` (existing) now also stores `proposal_version`, `reviewed_at`, `reviewed_by`, `latest_decision_id`, and `updated_at`; original/proposed values, evidence, snapshot reference, batch ID, entry ID, source URL, and parser version are preserved.
- `decisions` (new, append-only) stores `decision_id`, `proposal_id`, `proposal_version`, `batch_id`, `action`, `reviewer_id`, `reason`, `decided_at`, `previous_status`, `new_status`, `evidence_reference`, `snapshot_id`, `request_id`, `decision_version`, plus group fields `group_id`, `group_decision_id`, and `scope` for group decisions.
- `review_groups` (new) stores `group_id`, `batch_id`, `list_type`, `field_path`, `original_value`, `proposed_value`, normalized grouping values, `comparison_status`, `product_key`, `sku_tokens`, `group_fingerprint`, `evidence_summary`, `proposal_ids`, `proposal_versions`, `affected_record_count`, `group_status`, `latest_group_decision_id`, `created_at`, and `updated_at`.

Indexes added: unique `decisions.decision_id`; unique `(request_id, proposal_id)` and `(proposal_id, decision_version)` on decisions; lookup indexes on `decision.proposal_id`, `batch_id`, `(batch_id, action)`, `group_id`, and `group_decision_id`; unique `review_groups.group_id` plus `batch_id`, `(batch_id, group_status)`, and `group_status` indexes. Existing proposal indexes remain.

#### Concurrency and idempotency

- **Optimistic concurrency:** proposal updates are conditional on `proposal_id`, `expected_proposal_version`, and the current `review_status`. Two concurrent conflicting decisions on the same proposal version cannot both succeed; the loser receives HTTP 409. Group decisions validate every member version and require every member to still be `pending`.
- **Request idempotency:** `request_id` is persisted in each decision and protected by a unique `(request_id, proposal_id)` index. Retrying the exact same request returns the stored outcome with `idempotent: true` and creates no duplicate decision. Reusing a `request_id` for a different proposal, action, reviewer, reason, version, or group returns HTTP 409.
- **Decision versions:** each proposal's decisions increment `decision_version` under a unique `(proposal_id, decision_version)` index. Historical decisions are append-only and returned chronologically.
- **Failure safety:** for a single proposal, if decision history cannot be inserted after the proposal update, the proposal review state is restored and HTTP 503 is returned. For groups, a supported MongoDB transaction is used when available; otherwise applied proposal/group changes are rolled back and decision records inserted during the failed attempt are removed on failure, and partial group approval is never reported as successful.

#### Review API authentication limitation

This local POC has no authentication or authorization layer. `reviewer_id` is supplied by the request body and is recorded as claimed reviewer identity; it is not verified. Do not deploy this workflow as production-grade access control without adding authenticated identity, role checks, and authorization audit logging. Local-only MongoDB guards still apply; non-local database configuration returns HTTP 503 before any client connection is used.

#### Frontend integration

All review endpoints return JSON-friendly pagination and stable IDs consumed by the React frontend under `frontend/`. Proposal responses include review state and embedded decision; group responses include `original_value`, `proposed_value`, `evidence_summary`, `affected_proposal_count`, and `review_status`; history responses expose chronological decisions with evidence references. The frontend renders exact `supporting_text` and snapshot metadata, uses `expected_proposal_version` from the loaded proposal, generates a UUID `request_id` per user action, surfaces HTTP 409 conflicts for reload, and has no auto-approve action.

### Export approved corrections

```text
POST /masterlist/batches/{batch_id}/export
GET  /masterlist/exports/{export_id}/download
```

`POST /masterlist/batches/{batch_id}/export` is synchronous and bounded for the POC. It requires a completed batch (incomplete or failed batches return HTTP 409, unknown batches HTTP 404) and accepts:

```json
{
  "format": "xlsx",
  "include_audit": true,
  "request_id": "optional-idempotency-key"
}
```

`format` must be `xlsx` or `json`; unsupported formats return HTTP 422. `include_audit` defaults to `true`. `request_id` is optional and may alternatively be supplied with the `Idempotency-Key` header; if both are supplied they must match. A successful export returns HTTP 200 with the export ID, status, format, record count, correction count, content hash, decision-set hash, approved decision IDs, audit reference, and download URL when ready:

```json
{
  "export_id": "<export-uuid>",
  "batch_id": "<batch-uuid>",
  "format": "xlsx",
  "include_audit": true,
  "status": "ready",
  "record_count": 2,
  "correction_count": 1,
  "content_hash": "<sha256-of-primary-file-bytes>",
  "decision_set_hash": "<sha256-of-canonical-decision-set>",
  "approved_decision_ids": ["<decision-id>"],
  "audit_reference": "worksheet:Audit",
  "download_url": "/masterlist/exports/<export-uuid>/download",
  "created_at": "2026-12-22T12:45:00Z",
  "idempotent": false
}
```

For JSON exports with an audit, `audit_reference` is `json:audit`; when `include_audit` is `false` it is `null`.

#### Approved-only correction behavior

- Only proposals with `review_status = approved` are considered. `pending`, `rejected`, and `needs_changes` proposals are ignored and counted in the audit summary.
- Each approved proposal must have its linked SME decision (`latest_decision_id`), the decision must be an `APPROVE` resulting in `approved`, the proposal and decision versions must agree, batch/evidence/snapshot references must match, and the stored evidence must support the proposed value.
- Approved values are applied to deep copies of `original_fields`; top-level fields and dot-separated nested object fields are supported. Unrelated fields, nested objects, and arrays remain unchanged.
- `uploaded_entries.original_fields`, snapshots, proposals, decisions, original workbooks, and synthetic/production databases are never modified by export.

#### Conflict detection

Before generating any file or export metadata, export validates every approved proposal and blocks with HTTP 409 and a safe conflict summary when any of the following is detected:

- Multiple approved proposals with conflicting values for the same entry and field (`conflicting_approved_values`).
- Duplicate approved proposals targeting the same entry and field with the same value (`duplicate_approval_reference`).
- An approved proposal references an uploaded entry that does not exist (`missing_entry`).
- The proposal's `original_value` does not match the uploaded entry's current original value (`original_value_mismatch`).
- Missing, invalid, stale, or duplicate SME decision references (`missing_decision`, `invalid_decision`, `stale_approval_reference`, `duplicate_approval_reference`).
- Proposal and decision versions do not agree (`decision_version_mismatch`).
- Unsupported field paths (`unsupported_field_path`), including missing fields, empty segments, and unsafe path segments.
- Ambiguous nested updates (`ambiguous_nested_update`), including bracket/index syntax, array traversal, scalar traversal, and overlapping parent/child updates.
- Missing proposed value or missing/unverified/unsupported evidence (`missing_proposed_value`, `missing_evidence`, `evidence_not_verified`, `proposed_value_not_supported`).
- Invalid, duplicate, ambiguous, or incomplete sheet metadata (`invalid_sheet_metadata`, `ambiguous_sheet_metadata`, `incomplete_sheet_metadata`).

Conflict responses have the shape `{"message": "Export blocked: approved corrections have conflicts.", "batch_id": ..., "conflict_count": ..., "conflicts": [{"code": ..., "message": ..., "proposal_id": ..., "uploaded_entry_id": ..., "field_path": ...}]}`. Export never silently chooses one correction, never writes a partial artifact, and never records export metadata when conflicts exist. All original records remain unchanged.

#### XLSX and JSON formats

- **XLSX** is generated as a new workbook with `openpyxl`. Column names, original row order, unrelated columns, and nested values serialized as compact JSON are preserved. The default sheet name comes from batch `sheet_name`, else sanitized `list_type`, else `MasterList`. If the batch document contains `sheets` or `sheet_metadata`, each sheet's `name`/`sheet_name`, `columns`/`column_names`, and record selectors (`row_numbers`, `entry_ids`/`uploaded_entry_ids`, or `list_type`) are used to reconstruct multiple sheets; every stored record must be assigned exactly once and duplicate/overlapping sheets are rejected. No sheet names or layout are invented. Formula injection is prevented by writing untrusted strings as text with a leading apostrophe when they begin with (or after whitespace begin with) `=`, `+`, `-`, `@`, or a tab/CR; illegal XML control characters are stripped. The original uploaded workbook is never opened or overwritten.
- **JSON** is UTF-8 with `ensure_ascii=False`. It preserves original field names, record order, nested objects, and arrays, applies approved changes to copies, and serializes supported BSON/date values safely (datetime/date to ISO strings, ObjectId/Decimal/Decimal128 to strings, bytes to base64). It contains no `_id`, credentials, internal MongoDB metadata, or unrelated database fields.

##### XLSX formatting limitation

The upload pipeline stores parsed entries, not original workbook bytes, styles, formulas, macros, merged cells, column widths, or form validation. Export therefore creates a clean data workbook and cannot preserve those elements exactly. Today's upload parser also does not persist per-sheet source metadata, so a normal upload is exported as a single data sheet unless sheet metadata is present on the batch document; incomplete metadata blocks export with HTTP 409 instead of guessing. Exact original-workbook reconstruction is not implemented.

#### Audit report

When `include_audit` is `true`, XLSX exports include an `Audit` worksheet (renamed with a numeric suffix only if collision requires it; `audit_reference` reflects the actual sheet title) and JSON exports include a root `audit` object. The audit contains a summary and one correction record per applied change.

Summary keys: `total_records`, `approved_corrections_applied`, `unchanged_records`, `pending_proposals_ignored`, `rejected_proposals_ignored`, `needs_changes_proposals_ignored`, and `export_timestamp`.

Each applied correction includes `export_id`, `batch_id`, `proposal_id`, `uploaded_entry_id`, `field_path`, `source_field`, `target_path`, `original_value`, `approved_value`, `reviewer_id`, `approval_timestamp`, `decision_id`, `proposal_version`, `source_url`, `snapshot_id`, and `evidence_reference`.

Example audit correction record:

```json
{
  "export_id": "<export-uuid>",
  "batch_id": "<batch-uuid>",
  "proposal_id": "<proposal-uuid>",
  "uploaded_entry_id": "entry-1",
  "field_path": "core_count",
  "source_field": "No.ofCores",
  "target_path": "No.ofCores",
  "original_value": "64",
  "approved_value": "96",
  "reviewer_id": "sme_001",
  "approval_timestamp": "2026-12-22T12:30:00Z",
  "decision_id": "<decision-uuid>",
  "proposal_version": 1,
  "source_url": "https://www.amd.com/en/products/processors/server/epyc/9004/amd-epyc-9654",
  "snapshot_id": "<snapshot-id>",
  "evidence_reference": "<extraction-id>:core_count"
}
```

#### Export history and idempotency

Export metadata is stored in `masterlist_automation_poc.exports` with: `export_id`, `batch_id`, `format`, `include_audit`, `created_at`, `record_count`, `correction_count`, `status` (`ready`), `content_hash` (SHA-256 of generated primary file bytes), `audit_reference`, `approved_decision_ids`, `decision_set_hash` (SHA-256 of the canonical sorted `{decision_id, proposal_id, proposal_version}` set), `stored_filename`, `byte_size`, `summary`, and optional `request_id`. Indexes include unique `export_id`, unique sparse `request_id`, `(batch_id, created_at)` history lookup, and `(batch_id, format, include_audit, decision_set_hash)` reuse lookup.

Every distinct approved decision set produces a new `export_id`; previous export metadata and files are preserved and never overwritten. Retrying with the same `request_id` for the same batch/format/audit setting returns the existing export with `idempotent: true`; reusing that `request_id` for a different request returns HTTP 409. Exporting the same batch/format/audit setting with an unchanged decision set also reuses the ready export idempotently. Generated files are written via a temporary file and atomic replace; if metadata insertion fails, the generated file is removed and the request fails with HTTP 503/409 rather than leaving an unlinked artifact.

#### Download and security safeguards

`GET /masterlist/exports/{export_id}/download` returns the generated XLSX or JSON with the matching Content-Type and a safe `Content-Disposition` filename. Unknown exports return HTTP 404; non-ready exports, missing files, invalid stored filenames, path traversal attempts, and content-hash mismatches return HTTP 409. Only basename filenames inside the configured `MASTERLIST_EXPORT_DIR` are served; arbitrary local files cannot be read. Export files default to `~/.amd_masterlist_automation/exports` (outside the Git repository). The only new MongoDB writes are export metadata in `masterlist_automation_poc.exports`; existing local-MongoDB loopback guards remain enforced, no external AI calls are made, and exports are created only on explicit SME-approved export requests from the React frontend.

### Verification readiness and dashboard metrics

```text
GET /masterlist/dashboard/metrics
```

Returns a per-entry verification readiness breakdown across all entries in completed batches. `GET /masterlist/metrics` is an undocumented alias with the same response. `total_entries` counts entries in completed batches; every entry is counted in exactly one bucket, so `verifiable_pending + verified_or_processed + not_verifiable == total_entries` and the reason counts sum to `not_verifiable`.

- `verifiable_pending`: list type is supported by a registered extractor, the entry has a non-empty source URL, the URL is accepted by the configured official-domain allowlist, a registered extractor exists for that source and list type, and no verification or comparison result exists yet.
- `verified_or_processed`: the entry already has a stored verification/comparison result, such as a proposal referencing the entry or an explicit non-pending verification result.
- `not_verifiable`: the entry cannot currently be verified. `not_verifiable_reasons` breaks the count into `no_source_url`, `unsupported_list_type`, `domain_not_allowlisted`, and `no_extractor_for_source`. Entries are checked in that classification order: processed first, then unsupported list type, then missing source URL, then URL validation (invalid, blocked, homepage, and non-allowlisted URLs are bucketed under `domain_not_allowlisted`), then extractor availability.

Both supported list types and extracted source domains are derived from the extractor registry, and the domain check uses the existing `validate_source_url` allowlist with `OFFICIAL_SOURCE_DOMAINS`; no domains or list types are hardcoded. If metrics cannot be computed, the endpoint returns HTTP 503.

Example response:

```json
{
  "total_entries": 7,
  "verifiable_pending": 1,
  "verified_or_processed": 2,
  "not_verifiable": 4,
  "not_verifiable_reasons": {
    "no_source_url": 1,
    "unsupported_list_type": 1,
    "domain_not_allowlisted": 1,
    "no_extractor_for_source": 1
  },
  "pending_verification": 6
}
```

**Deprecated:** `pending_verification` is kept only for backward compatibility. It mirrors the legacy raw `verification_status == "pending"` row count, which is effectively the uploaded row count because every entry starts pending and analysis does not mutate entry status. It is not a readiness or action-queue metric; use `verifiable_pending` instead.

### Read upload batches and entries

- `GET /masterlist/batches?limit=100&offset=0` lists batches, newest first, with pagination.
- `GET /masterlist/batches/{batch_id}` returns batch metadata, persisted-entry count, a per-entry `verification_breakdown`, and the deprecated raw `verification_status_summary`.
- `GET /masterlist/batches/{batch_id}/entries?limit=100&offset=0&verification_status=pending` returns original uploaded fields with pagination and an optional exact status filter. `limit` is 1–500; `offset` must be non-negative. Failed or in-progress batch entries return HTTP 409 rather than exposing partial data.

The batch list returns `{ "total": 1, "limit": 100, "offset": 0, "batches": [...] }`; each batch includes its ID, filename, list type, row count, status, timestamp, and safe failure reason when present. Batch detail adds `total_entries`, `verification_breakdown` (the same fields as the dashboard metrics response without the deprecated `pending_verification` field), and `verification_status_summary`. `verification_status_summary` is **deprecated** and retained for backward compatibility only; its raw stored `pending` count is not a readiness metric because every uploaded entry starts pending and batch analysis does not change stored entry status. Use `verification_breakdown` to determine whether a batch has verifiable rows.

Example entry response:

```json
{
  "batch_id": "5b1cfd6f-87b0-42db-a159-32030e65c018",
  "total": 1,
  "limit": 100,
  "offset": 0,
  "verification_status": "pending",
  "entries": [
    {
      "batch_id": "5b1cfd6f-87b0-42db-a159-32030e65c018",
      "list_type": "CPU",
      "row_number": 1,
      "product_key": "AMD EPYC 9654",
      "original_fields": {
        "CPUModel": "AMD EPYC 9654",
        "Family": "Genoa",
        "Model": "EPYC 9004",
        "CPUManufacturer": "AMD"
      },
      "source_url": null,
      "verification_status": "pending",
      "uploaded_at": "2026-12-22T06:58:00Z"
    }
  ]
}
```

### Health

- `GET /health` checks that the API process is responding.
- `GET /health/db` pings the locally configured application database.

### Find gaps

```text
GET /masterlist/gaps?collection=benchmark_executions&field_path=benchmark_name&limit=100
```

`collection` and `field_path` must match the allowlist in `masterlist_analyzer.py`; arbitrary MongoDB names and paths are rejected. `limit` is optional (default 100, range 1–1000). The response contains each raw value, its normalized value and frequency, match status, matched reference when present, and missing/null counts. Match statuses are `EXACT_MATCH`, `NORMALIZED_MATCH`, `AMBIGUOUS`, `UNMATCHED`, or `PENDING` when a reference is unavailable.

### Suggest candidates

```text
GET /masterlist/suggestions?collection=platform_profiles&field_path=platform_profile.Chassis.Systems.Processor.Model&limit=100
```

The endpoint uses the same allowlist and only processes `UNMATCHED` and `AMBIGUOUS` gap results. It returns up to three candidates per value, with similarity and adjusted ranking scores, explanation, source workbook and sheet, metadata checks/mismatches, and the workbook's approval-status limitation. Candidates below a 75-point RapidFuzz similarity threshold or with mismatched protected identifiers are excluded; if none remain, the value is marked `NO_SUITABLE_CANDIDATE`.

SKU suffixes, numeric identifiers/version tokens, cloud instance generation/size tokens, and `Enabled`/`Disabled` states must agree before a candidate can rank. Available CPU manufacturer/family/core-count and instance provider/family/core-count metadata are checked against workbook row metadata. A mismatch flags the candidate and reduces its ranking. Similarity is not a probability or confirmation; all candidates require manual verification.

Gap analysis and suggestions only read the synthetic database and configured workbook. They do not update MongoDB or approve suggestions. Official pages are accessed only through the separately described allowlisted fetch API; no AI services are contacted.

### Analyst export discovery and triage (Task 8A / 8A.1)

```text
POST /masterlist/discovery/upload
Content-Type: multipart/form-data
file=<.xlsx or .json>
category=<CPUModel | instanceType | ServerOEM | GPU | OS>
field_name=<required for single-column Format B>
GET  /masterlist/discovery/{discovery_id}
GET  /masterlist/discovery/{discovery_id}/download
```

Task 8A runs after analysts export distinct values from RStudio. It compares those values with the existing configured MasterList reference workbooks, which are used read-only. Analyst-exported values are never treated as approved reference data and are never promoted into the MasterList. Because the workbooks have no approval field, the reference approval status is reported as `approval_not_verified`; no SME approval metadata is fabricated. **No official website fetching, AI, or LLM calls occur in Task 8A or 8A.1.**

#### Category registry (Task 8A.1)

`backend/app/discovery_registry.py` is the single source of truth for how each category is parsed, matched, and reported. Each registry entry declares the category name, accepted input fields, reference source, canonical identity, required context, normalization, matching strategy, identifier-protection rule, junk scopes, reference approval status, and the registry version (`CATEGORY_REGISTRY_VERSION`, currently `1`). Behaviour is configuration rather than scattered category conditionals, and every stored discovery job records the registry version and the per-category settings that produced its classifications. Original analyst field names are preserved in reports.

| Category | Composite identity | Required context | Identifier protection | Matching strategy |
|---|---|---|---|---|
| `CPUModel` | CPUModel + CPUManufacturer when available | none (a missing manufacturer is flagged when it affects the identity) | model numbers, SKU suffixes, processor generations | deterministic exact/normalized, approved alias, RapidFuzz candidates |
| `instanceType` | CloudProvider + instanceType | `CloudProvider` | instance family, generation, size, provider | deterministic exact/normalized, approved alias, RapidFuzz candidates |
| `ServerOEM` | Manufacturer + Model | `Manufacturer` | manufacturer identity, model numbers and suffixes | deterministic exact/normalized, approved alias, RapidFuzz candidates |
| `OS` | Distribution + exact version | `Version` or a parseable version token | exact version tokens (`8.10 != 8.1`), no cross-distribution matching | exact version-token matching; no fuzzy equivalence |
| `GPU` | not defined | n/a | n/a | not implemented; values are stored and reported as `UNRESOLVED` |

#### Reference configuration (Task 8A.1)

Reference values are read from XLSX workbooks and never written:

- `MASTERLIST_REFERENCE_FILES` — optional JSON object mapping a category to its own workbook, for example `{"CPUModel": "C:/refs/MasterList_v3_CPUModel.xlsx", "OS": "C:/refs/OS_data.xlsx"}`. Category keys accept the same aliases as the upload API.
- Without a mapping, each category falls back to its sheet in the combined workbook (`MASTERLIST_PATH`), then to the registry default path (`sample_data/MasterList_v3_CPUModel.xlsx`, `sample_data/MasterList_v3_instanceType.xlsx`, `sample_data/MasterList_v3_OEM_server.xlsx`, `sample_data/OS_data.xlsx`).
- `MASTERLIST_MANUFACTURER_ALIASES` — optional JSON object of approved manufacturer aliases, for example `{"Hewlett Packard Enterprise": "HPE"}`. Legal entity names are not assumed equivalent without such an alias.

Reference entries are deduplicated by composite identity for matching; the stored workbook is never rewritten, sorted, or promoted. When no usable reference exists for a category, values are classified as `NO_REFERENCE_DATA` (never `POSSIBLE_NEW_ENTRY`), the job reports `reference.status = missing`, and the report instructs the analyst to configure the workbook first. Reference workbooks supplied through these settings are treated as approved-by-configuration only, which is why the approval status remains `approval_not_verified`.

#### Supported input formats

Accepted inputs (maximum 20 MiB):

- **Format A** — `field_name`, `raw_value`, optional `frequency`, optional `context`, plus any category context column (for example `CPUManufacturer`, `CloudProvider`, `Manufacturer`, `Distribution`, `Version`). XLSX uses these as headers; JSON uses `{ "category": "CPUModel", "rows": [ { "field_name": "CPUModel", "raw_value": "AMD EPYC 9654", "frequency": 12, "CPUManufacturer": "AMD" } ] }`.
- **Format B** — one column of distinct values. The request (or JSON payload) must supply `category` and `field_name`. JSON may use `{ "category": "CPUModel", "field_name": "CPUModel", "values": ["AMD EPYC 9654"] }`.

Validation rejects unsupported extensions, files over 20 MiB, empty files, malformed XLSX/JSON, missing `raw_value`, invalid frequencies (non-integral, non-numeric, or below 1), unsupported categories, and missing category/field metadata with HTTP 422 and a `validation_errors` list. Blank `raw_value` cells are retained and classified as placeholders rather than discarded. Duplicate raw values are aggregated; original row references and frequencies are preserved.

Context columns are optional but discriminating: `CPUModel` accepts `CPUManufacturer`, `Model` (full model name), `Family`, and `Core count`; `instanceType` accepts `CloudProvider` and `Instance family`; `ServerOEM` accepts `Manufacturer` and `Model`; `OS` accepts `Distribution` and `Version`. Context that is genuinely unavailable does not block the upload, but the composite identity is marked ambiguous (`identity_ambiguous`) and the row requires SME confirmation. Context participates in frequency aggregation: rows that differ only by a composite-identity discriminator are never merged.

#### Matching rules per category

Matching is deterministic and identity-aware; fuzzy similarity only produces candidates:

- **CPUModel** — exact value, then deterministic normalization, then an approved alias, then RapidFuzz candidates. `9654 != 9654P`, `9754 != 9754S`, and `9654 != 9655`, because digit-bearing model tokens must agree exactly. When the export also carries the full `Model` name, both identifiers must agree; a CPUModel/Model conflict is `UNRESOLVED`.
- **instanceType** — the cloud provider is part of the identity. The same instance name under two providers is never merged, and a missing provider produces an ambiguous deterministic match that requires SME confirmation. Generation and size tokens (`m7a.4xlarge` vs `m7a.8xlarge`) are protected.
- **ServerOEM** — the manufacturer is part of the identity. `Dell PowerEdge R760` and `HPE PowerEdge R760` stay separate even though the model is identical, and a composite `Manufacturer Model` value can match its equivalent reference row. `Models not publicly listed` is a scoped placeholder.
- **OS** — the distribution and the exact version token form the identity. `RHEL 9.6 != RHEL 9.5`, `RHEL 8.10 != RHEL 8.1`, and `Ubuntu` values are never compared with `RHEL` values. Versions are never fuzzy-equivalent; unknown distributions remain `UNRESOLVED`.

Each analysis run matches against exactly one category and one reference set; the report summary still groups counts by category so multi-upload reviews stay comparable.

Deterministic normalization trims whitespace, collapses repeated spaces, case-folds for comparison, and treats dashes/underscores as safe separators. Model numbers, SKU suffixes, and version tokens are never removed, so `AMD EPYC_9654` may normalize to the same reference as `AMD EPYC 9654`, while `EPYC 9654` and `EPYC 9654P` remain distinct products.

Classifications:

| Classification | Meaning |
|---|---|
| `EXACT_MATCH` | The raw value exactly equals a configured reference value. |
| `NORMALIZED_MATCH` | Normalization maps the value to exactly one reference value. |
| `POSSIBLE_ALIAS` | RapidFuzz suggests a reference candidate; provisional and requires SME review. |
| `POSSIBLE_NEW_ENTRY` | No compatible candidate exists; provisional and requires official research and SME review. |
| `JUNK_OR_PLACEHOLDER` | Matched a deterministic, versioned, field-scoped junk rule (`N/A`, `NA`, `Unknown`, `Null`, `To Be Filled By O.E.M.`, `Default string`, or empty). |
| `UNRESOLVED` | Conflicting candidates or composite identities, tied fuzzy results, insufficient identity context, an unsupported category, or an unrecognized OS distribution. |
| `NO_REFERENCE_DATA` | No usable reference workbook exists for the category, so the value was not compared and is not a new entry. |

Junk rules use exact, case-insensitive, whitespace-collapsed matching (no substring matching) and are versioned (`JUNK_RULES_VERSION`, currently `2`). The OEM placeholder `Models not publicly listed` is scoped to `ServerOEM`/server-model fields. Fuzzy similarity never establishes correctness: at most three candidates are returned with similarity/ranking scores, workbook/sheet, explanation, and identifier-mismatch warnings. Candidates whose SKU/model/instance/version identifiers differ (for example `9654` vs `9654P`, or `m7a.4xlarge` vs `m7a.8xlarge`) are excluded from alias suggestions and surfaced only as warnings; no aliases are created automatically.

Frequency defaults to 1 and is marked assumed when absent. Duplicate raw values aggregate frequencies and keep the original row references. Frequency is used only to prioritize work, never as evidence of correctness.

Discovery jobs are stored in `masterlist_automation_poc.masterlist_discovery_jobs` with input type `ANALYST_EXPORT`, format, category/field, input summary, classification counts, category-wise counts, total affected frequency, report reference, timestamps, status, and results. Each job also records the category-registry version and per-category matching settings, plus per-category reference status, approval status, source files, and extraction issues. The only database access is through the existing local-loopback MongoDB guard. The reference workbooks, `uploaded_entries`, proposals, decisions, snapshots, exports, and EPWD databases are not modified.

Example upload response:

```json
{
  "discovery_id": "0c3b0d0c-2a2b-4f7e-9e63-6c2f2f0f6a11",
  "status": "completed",
  "input_type": "ANALYST_EXPORT",
  "input_format": "format_a",
  "category": "CPUModel",
  "field_name": "CPUModel",
  "input_summary": {
    "total_input_rows": 4,
    "distinct_value_count": 3,
    "duplicate_input_row_count": 1,
    "assumed_frequency_row_count": 0
  },
  "classification_counts": {
    "EXACT_MATCH": 1,
    "NORMALIZED_MATCH": 1,
    "POSSIBLE_ALIAS": 1
  },
  "category_summary": {
    "CPUModel": {
      "EXACT_MATCH": 1,
      "NORMALIZED_MATCH": 1,
      "POSSIBLE_ALIAS": 1,
      "POSSIBLE_NEW_ENTRY": 0,
      "JUNK_OR_PLACEHOLDER": 0,
      "UNRESOLVED": 0,
      "NO_REFERENCE_DATA": 0
    }
  },
  "total_affected_frequency": 12,
  "category_registry_version": "1",
  "reference_status": "available",
  "reference": {
    "source": "configured_masterlist_reference",
    "workbook": "MasterList_v3.xlsx",
    "source_files": ["MasterList_v3.xlsx"],
    "status": "available",
    "approval_status": "approval_not_verified",
    "candidate_count": 120,
    "alias_count": 0,
    "categories": {
      "CPUModel": {"status": "available", "approval_status": "approval_not_verified"}
    },
    "registry_version": "1"
  },
  "report_reference": "discovery_report:0c3b0d0c-...",
  "report_download_url": "/masterlist/discovery/0c3b0d0c-.../download"
}
```

`GET /masterlist/discovery/{discovery_id}` returns the same summary, classification counts, and processing status. `GET /masterlist/discovery/{discovery_id}/download` returns the XLSX report; unknown IDs return 404 and non-completed jobs return 409.

The report has exactly three sheets:

1. **Summary** — discovery metadata, category registry version, reference source/status/files and per-category approval status, input totals, one count per classification, category-wise discovery counts, and total affected record frequency.
2. **Discovery Results** — MasterList category, field name, original value, frequency, normalized value, match classification, suggested canonical value, candidate references, similarity scores, identifier-mismatch warnings, context used, reference source, reference approval status, requires official research, requires SME review, and reason.
3. **Unmatched Priorities** — unmatched value, frequency, candidate category, suggested next action, classification, and MasterList category, sorted by descending frequency.

The uploaded file is parsed in memory and is not modified. Task 8B (official-source discovery for provisional new entries) is not implemented.

## Official source registry, AMD catalog discovery, and headless change report (Task 9A)

Task 9A is a deterministic, local-only, no-LLM pipeline. It reuses the existing allowlist, fetcher, snapshot store, AMD CPU extractor, specification comparison, and field mappings. It never modifies uploaded entries, workbooks, or snapshots, never writes to a non-local MongoDB host, and never auto-publishes or creates proposals/exports. Every `new_product` row is a proposal only.

### Source registry

`masterlist_automation_poc.source_registry` stores one document per `(url, list_type)` with `url`, `domain`, `kind` (`product`, `catalog`, or `announcement`), `list_type`, `allowlisted` (bool), `extractor` (nullable), `added_from`, and `status` (`active` or `blocked`). Each run seeds the registry idempotently from the `source_url` column of all uploaded reference-list entries (and discoverable catalog/product sources). `kind` is classified from the URL path/slug and `added_from` records the upload batch/filename label or the AMD catalog config/discovery origin. Third-party and non-allowlisted domains, homepages, and invalid URLs are still stored, but marked `blocked` with a reason (`domain_not_allowed`, `homepage_not_allowed`, `invalid_url`, or `catalog_domain_not_supported`) and are never fetched. `extractor` is set (for example `amd_cpu`) only for active sources with a matching registered extractor.

### AMD EPYC catalog adapter

Configured catalog/listing URLs default to `AMD_EPYC_CATALOG_URLS` (the EPYC 4004, 4005, 7002, 7003, 8004, 8005, 9004, and 9005 series pages). For each allowlisted AMD catalog URL the adapter parses embedded `data-json` catalog entries and AMD EPYC product links to discover canonical product page URLs and model names, records the discovered list in the catalog snapshot, and registers the product URLs in the source registry. Catalog and product pages are fetched only through the existing `OfficialSourceFetcher` (HTTPS/allowlist/robots/DNS pinning/rate limits/snapshots), and successful snapshots are reused on later runs unless `--refresh` is passed. Product specs are extracted with the existing `AmdCpuExtractor`; each extracted value and its supporting text are re-checked against the stored cleaned page text, and any fabricated or unverifiable evidence is downgraded rather than reported as verified.

### Comparison and report

Discovered products are compared with the AMD CPU entries of uploaded reference lists (list type `CPU` with an `amd.com` source URL). Identity is matched exactly by SKU token (`9754` and `9754S` are different products; `9654` and `9654P` are different products); fuzzy matching is only reported as candidate suggestions and never decides identity. Each product is classified as:

- `existing_verified` — every compared reference field matches the extracted evidence.
- `existing_changed` — the reference value differs from the evidence-backed extracted value (old/new values and evidence are reported).
- `new_product` — no exact identity match exists in the reference list (proposal only, with optional fuzzy candidate suggestions).
- `unverifiable` — the product cannot be verified (for example a fetch failure, blocked source, missing/ambiguous model identity, or a page-identity mismatch), with a reason.

### Headless command

From the repository root:

```powershell
.\.venv\Scripts\python.exe backend\run_catalog_report.py
```

Options: `--catalog-url URL` (repeatable or comma-separated; overrides `AMD_EPYC_CATALOG_URLS`), `--output PATH` (default `reports/catalog_change_report.xlsx`), `--refresh` (bypass snapshot reuse), `--limit-products N` (cap products for a quick probe), and `--user-agent UA` (an optional override of the configured `CATALOG_USER_AGENT`; the help text never suggests browser strings). Fetches use the honest catalog identity by default; a site that refuses the request is recorded as a fetch failure and reported at the end of the run, and is never retried under a different identity. Tests never make live requests. The command loads `backend/.env`, requires a local MongoDB URI, seeds the registry, runs discovery and comparison, writes the XLSX report, and prints the metrics at the end of each run:

- products discovered
- matched to existing reference entries
- existing verified findings and existing changed findings
- new product proposals
- unverifiable findings
- recall against existing entries with an `amd.com` source (`matched/total (percent)`)
- catalog failures, catalog snapshots fetched/reused, and source-registry totals
- recall gaps with per-reason counts (`not_in_configured_catalogs`, `possible_naming_mismatch`, `catalog_fetch_failed`), fetch failures per URL, and whether the run was stored or already stored (persistence is idempotent by run ID)

The workbook has a `Change Report` sheet with one row per finding and the columns `category`, `list type`, `model`, `field`, `old value`, `new value`, `source URL`, `evidence snippet`, `snapshot hash`, `run id`, `reason`, and `candidate suggestions`, plus `Summary` and `Recall Gaps` sheets (one row per unmatched `amd.com` reference entry with its reason and, for `possible_naming_mismatch`, a suggestion-only closest candidate). Report bytes are deterministic: the `run id` is a SHA-256 content address of the report version, discovered products (URL, model, snapshot hash, error reason), reference fingerprint, and findings; workbook core properties, zip entry order/timestamps, and cell formatting are normalized. Re-running on the same snapshots produces the identical report SHA-256 and run ID. After each CLI run (or shared service call) the run is stored in `masterlist_automation_poc.catalog_runs` (run ID, start/finish times, metrics, config used, report SHA-256, the XLSX bytes, and the recall gaps) and its findings in `catalog_findings`; re-running the same content does not duplicate the stored run.

## Persisted catalog runs and read-only monitoring (Task 9B)

Task 9B aligns the UI with the catalog-discovery workflow and keeps it strictly read-only: it never triggers fetches and never approves anything, and every number or label shown comes from a backend response.

### Honest fetch identity

Catalog discovery fetches use a configurable `CATALOG_USER_AGENT` defaulting to an honest identifier (`MasterList-Catalog-Discovery/1.0 (+contact: <CATALOG_CONTACT_ADDRESS>)`). Browser-impersonating defaults were removed and the CLI help never suggests browser strings. If a site refuses the request, the fetch failure is recorded and reported (CLI `Fetch failures` lines, `catalog_failure_details`, and the `catalog_fetch_failed` recall-gap reason) and is never retried with a different identity.

### Run persistence and recall gaps

Each CLI run (or shared service call) is stored idempotently by `run_id` in `masterlist_automation_poc.catalog_runs` (run ID, `started_at`/`finished_at`, metrics, config used, report SHA-256, stored XLSX bytes, recall gaps) and `catalog_findings` (category, list type, model, field, old/new value, source URL, evidence snippet, snapshot hash). Re-running the same content does not create duplicates. Reference entries with an `amd.com` source that no discovered product matched are recorded per entry with a reason — `not_in_configured_catalogs`, `possible_naming_mismatch` (closest discovered candidate included as a suggestion only; it never decides identity), or `catalog_fetch_failed` — in the XLSX `Recall Gaps` sheet and in the stored run.

### Read-only API (GET only)

- `GET /masterlist/catalog/runs` — stored runs, newest first (`total`, `limit`, `offset`, `runs`).
- `GET /masterlist/catalog/runs/{run_id}` — run summary and metrics.
- `GET /masterlist/catalog/runs/{run_id}/findings?category=&page=&page_size=` — paginated findings, filterable by `existing_verified`, `existing_changed`, `new_product`, `unverifiable`.
- `GET /masterlist/catalog/runs/{run_id}/recall-gaps` — recall-gap rows with reasons and suggestions.
- `GET /masterlist/catalog/runs/{run_id}/download` — the stored XLSX with an `X-Report-SHA256` header.
- `GET /masterlist/registry/summary` — source-registry counts by domain, kind, status, list type, extractor, and blocked reason, plus a paginated sources listing.
- `GET /masterlist/dashboard/metrics` — extended with `latest_run` (or `null` when no run exists).

Missing runs return 404, unknown finding categories 422, and MongoDB errors 503. The endpoints never write data.

### Read-only monitoring UI

The dashboard's "Catalog discovery" section shows the latest persisted run (run ID and start time, products discovered, matched to existing, new product proposals labeled `Proposal only, not verified by an SME`, changed, unverifiable, and recall) and the intro copy describes the source-first workflow (official sources → discovery → comparison → proposals → SME review → export) with analyst upload positioned as optional. The `Catalog Report` page provides a run selector, run metrics, a category-filterable findings table (model, field, old/new value, evidence snippet, source link), the recall-gap table, and an XLSX download; the `Source Registry` page shows totals, the six breakdowns, and the sources table. "Catalog Discovery" (Catalog Report, Source Registry) is the first navigation group, before "Discover Entries (analyst upload)" and the existing verification screens. With no data, pages show `No run yet` and the CLI command to run; with the backend stopped they show a clear error state instead of zeros.

## Retained legacy utilities (not the current project workflow)

These are preserved for existing users and tests, not positioned as the future product:

- `python -m backend.seed_synthetic_data` creates the deterministic EPWD sample in the synthetic database only when all target collections are empty. It is not safe to rerun after data exists; it never drops collections.
- `python -m backend.profile_synthetic_data` is read-only and produces schema, relationship, profiling, and legacy Isolation Forest reports.
- `python -m backend.run_hygiene` runs the older correction/review pipeline and writes to the distinct configured hygiene output database. It is not used by the MasterList APIs.

These commands have local MongoDB guards. Do not use the legacy writer as the MasterList automation workflow; it remains only to preserve existing tested functionality.

## Next steps

1. **Authenticated review, audit, and export UI:** replace the POC request-supplied reviewer ID with authenticated identity, role checks, and authorization audit logging, and add production deployment/configuration for the React frontend.
2. **Reviewed-proposal revision endpoint:** expose the backend `needs_changes` → `pending` transition with a new proposal version after a revised proposal is submitted.
3. **Export enhancements (planned):** capture original workbook sheet metadata and layout during upload for exact multi-sheet reconstruction, add authenticated export authorization, and add durable asynchronous export/reconciliation for large batches.
4. **Additional official-source extractors:** implement Intel, Dell, AWS, Azure, and GCP extractors behind the existing pluggable interface.
5. **Versioned reference knowledge:** store provenance, source evidence, approval state, and revisions in a governed reference store; the current workbook has no version or approval metadata.
6. **Discovery follow-ups (Task 8B):** add official-source research for provisional new entries and aliases, durable discovery job processing/reconciliation, a persisted discovery listing/history API behind the existing Discovery History screen, aggregate discovery metrics for the dashboard, a reference-baseline summary endpoint, and SME-approved junk-rule additions; Task 8B is not implemented.

Approved corrections are applied only by the export workflow to in-memory copies and newly generated output files. Export does not modify uploaded entries, snapshots, proposals, decisions, or workbooks.

## Tests

Run the full suite from the repository root:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

The suite covers API validation, read-only gap/suggestion behavior, candidate ranking and identifier protection, upload and batch persistence, verification readiness breakdown classification (allowlisted AMD CPU rows, CPU rows without URLs, OS rows, non-allowlisted domains, allowlisted domains without extractors, already processed entries, registry/allowlist-driven behavior, sum invariants, and deprecated compatibility fields), official source URL/redirect/robots/DNS protections, mocked fetch behavior, caching, immutable snapshots, background jobs, deterministic AMD CPU specification extraction, evidence validation, SKU identity/suffix protection, unit normalization, comparison statuses, duplicate proposal prevention, MongoDB write isolation, proposal API pagination/filtering, SME approval/rejection/request-changes decisions, version conflicts, duplicate request IDs, concurrent decisions, append-only audit history, grouped review, SKU and source-evidence isolation, group approval/rejection, partial group failure and decision-insert rollback, original-value preservation, approved-only XLSX/JSON export, pending/rejected/needs-changes filtering, multiple approved fields per entry, conflict detection (conflicting values, duplicate approvals, missing entries, original-value mismatch, missing/invalid decisions, version mismatch, unsupported/ambiguous paths, overlapping updates, incomplete sheet metadata), nested JSON updates, multi-sheet export from metadata, audit completeness, export history and decision-set identity, idempotent retries, download API errors and path-traversal protection, integrity hash checks, unsupported formats, database write isolation, Excel formula injection prevention, export content hashing, Task 8A discovery (XLSX/JSON Format A, single-column Format B, missing category, exact and normalized matches, similar-SKU rejection, provisional aliases/new entries, versioned junk rules, unresolved conflicts, frequency aggregation/defaults/validation, candidate ranking, report generation/download and headers, summary accuracy, read-only reference hashing, MongoDB write isolation, and existing API regressions), Task 8A.1 multi-category matching (CPU exact/suffix/manufacturer conflicts and CPUModel-vs-Model cross-checks, cloud composite identity/provider isolation/size protection/approved alias, OEM composite identity/manufacturer isolation/placeholder/possible alias, OS exact/version/distribution protection, missing context, missing reference data reported as `NO_REFERENCE_DATA`, identity-aware frequency aggregation, the 16-column report and category-wise summary, original-value preservation, configurable per-category reference files, the labelled synthetic exports under `tests/fixtures/synthetic_analyst_exports/`, MongoDB write isolation, and existing API regressions), Task 9A official source registry and catalog discovery (registry seeding/classification/idempotency/blocking, allowlisted-only catalog and product fetching, blocked and non-allowlisted domains never fetched, catalog parsing from data-json and anchors, snapshot reuse, page-text evidence checks and fabricated-evidence downgrade, SKU identity edge cases including 9754 vs 9754S and 9654 vs 9654P, comparison categories and unverifiable reasons, recall/metrics, report columns, byte-deterministic XLSX with pinned core timestamps, and rerun-on-same-snapshots producing identical report hashes and run IDs), Task 9B persisted catalog runs and read-only monitoring (honest `CATALOG_USER_AGENT` and CLI help without browser strings, fetch-failure recording without identity retry, idempotent `catalog_runs`/`catalog_findings` persistence including empty states, recall-gap reasons and suggestion-only candidates across all three reasons, the `Recall Gaps` XLSX sheet, the read-only catalog runs/run/findings/recall-gaps/download and registry summary endpoints with 404/422/503 handling, dashboard `latest_run`, and MongoDB write isolation), synthetic generation, and retained legacy behavior. No live MongoDB or website requests are made by automated tests. The Task 5 grouped-approval fallback was additionally checked against a disposable local standalone MongoDB database (successful group approval, simulated second-decision insert failure rollback, and retry); that disposable database was removed after the check and existing local databases were left untouched.

Frontend tests are run from `frontend/`:

```powershell
cd frontend
npm install
npm run typecheck
npm test
npm run build
```

The Vitest + Testing Library suite uses mocked API responses and makes no live backend, MongoDB, or website requests. It covers upload file validation (type, emptiness, 20 MB limit), successful upload with idempotency key and navigation, rejected and failed uploads, batch listing and pagination, batch details with verification breakdown, entries pagination, disabled start-verification actions for zero-verifiable batches, dashboard readiness cards and reason breakdown, fetch-job polling and cleanup, analysis triggering after a completed fetch job, proposal comparison statuses and evidence expansion, individual approval confirmation, rejection with required reason, 409 version conflicts, group review evidence/counts/confirmation/conflicts, audit history and filters, XLSX and JSON exports, conflict and download failures, API error handling, empty states, and export download filename parsing. Task 8A.2 adds discovery coverage: file validation and the 20 MB limit, the four selectable categories with `GPU` disabled, the single-column field-name requirement, unsupported-extension rejection without an API call, the successful upload response and navigation to the result, structured 422 `validation_errors`, 503 upload errors, discovery result summary and all seven classification badges, `NO_REFERENCE_DATA` handling, the reference approval warning, XLSX report download success and failure, the report-disabled state while processing, 404 and retried result errors, the discovery-history "API not available" state and session shortcut, the reference-baseline configuration page, grouped navigation and routing, and preserved verification screens. Task 9B adds read-only catalog monitoring coverage: the dashboard's latest-run discovery cards and source-first intro copy, the `No run yet` empty state with the CLI command, the Catalog Report page (loading, empty, error, and populated states, the run selector, category-filtered findings through the backend endpoint, `Proposal only, not verified by an SME` labels, recall-gap rows, and XLSX download), the Source Registry page (totals, breakdowns, and the sources table), the reordered `Catalog Discovery` navigation group, and the backend-down error state that shows error banners and `Not available` instead of fabricated zeros. The build must pass `tsc --noEmit` and Vite production bundling.

## Known limitations

- The workbook is not versioned and does not record approval status; its values are used as the configured reference, but the API cannot verify that they are approved or current.
- Metadata checks only run for supported contexts when source and workbook metadata are present. Missing or conflicting source metadata is not inferred.
- Candidate scoring is lexical and deterministic; domain-specific evidence beyond the listed metadata and identifiers is not considered.
- The upload endpoint handles one recognized list type per file. JSON field values retain their JSON types and nested structures; XLSX cells are retained as text by the current workbook reader. Entry row numbers are 1-based data-row ordinals (the XLSX header is not counted). The upload stores the source URL exactly in each entry; only the batch summary and fetcher canonical URL remove query strings and fragments. Evidence fetching is limited to initial configured hosts; specification extraction is a separate deterministic step limited to AMD CPU pages.
- Specification extraction currently supports AMD CPU product pages only and relies on deterministic labels and patterns in stored cleaned page text. Pages that render specifications only through JavaScript, use unmodeled layouts, or omit labels can remain unverified.
- Proposals are suggestions backed by snapshot evidence; they do not prove the official page is current or authoritative. Review decisions are recorded with a request-supplied, unauthenticated `reviewer_id`; the React review/export UI is a local POC, and authenticated identity, revised-proposal HTTP endpoint, versioned reference store, and production authorization are not implemented.
- Extraction idempotency includes the parser version, while proposal idempotency is keyed to batch, snapshot, entry, and field. A new snapshot can produce a new set of proposals; a new parser version for the same snapshot creates a new extraction record but reuses existing proposals.
- Fetch jobs are process-background tasks rather than durable queue workers. A process restart can leave a job in `processing`; no job recovery/reconciliation endpoint is implemented yet.
- Site terms and robots policies can change; administrators must maintain the domain allowlist and review terms. The fetcher does not establish that page content is official beyond the configured hostname, and source-domain approval is still configuration rather than an SME workflow.
- Group decisions use MongoDB transactions when supported; otherwise a fallback validates all members, rolls back applied proposal/group changes and removes inserted decision records on failure. Rare storage failures during rollback itself can still require manual reconciliation, reported as HTTP 503 rather than success.
- Export reconstructs data workbooks from stored parsed entries only. Original workbook bytes, styles, formulas, macros, merged cells, column widths, and data validation are not stored or recovered; formatting preservation is not guaranteed. The upload parser currently does not persist per-sheet metadata, so a normal upload exports as a single data sheet (named from batch `sheet_name`, sanitized `list_type`, or `MasterList`); multi-sheet reconstruction is available only when complete and unambiguous `sheets`/`sheet_metadata` exists on the batch document, otherwise export blocks with HTTP 409 rather than guessing. Sheet names and layout are not invented.
- Export is synchronous and writes artifacts to a single local export directory; it is not a durable object store or distributed worker. Export metadata is recorded only in `masterlist_automation_poc.exports`; generated files are linked to metadata by `stored_filename` and verified by SHA-256 on download. Export has no separate authentication/authorization layer beyond the local-only MongoDB guard and request validation; do not expose download files or export APIs as production-grade access control without adding authenticated identity and authorization.
- Reference discovery, source approval workflow, revised-proposal HTTP endpoint, workbook-layout-preserving export, and production-grade authentication/authorization and frontend deployment are planned, not implemented.
- The React frontend is a local Vite development app; it does not add production hosting, authentication, or CORS configuration, and relies on the Vite dev proxy in local development. Serving it from WSL against a Windows-hosted backend requires WSL mirrored networking (`networkingMode=mirrored` in `%USERPROFILE%\.wslconfig`); under default NAT networking neither the dev proxy nor WSL itself can reach Windows loopback, so the backend and MongoDB must stay in the same environment the proxy can reach.
- Reviewer identity is kept only in browser memory for the session and sent as an unauthenticated request-supplied `reviewer_id`; reloading clears it. Uploaded MasterList contents are never persisted to `localStorage` or `sessionStorage`, and no credentials or AI keys are bundled in the frontend.
- Frontend downloads use a short-lived browser blob URL for the generated export file; authoritative artifacts and hashes remain on the backend. The UI does not implement proposal revision reopening (the `needs_changes` → `pending` HTTP endpoint is still absent) or any production MongoDB update.
- Dashboard metrics are derived only from completed real API responses. If the batch list exceeds 500 entries or a needed request fails, unavailable metrics show "Not available" instead of being fabricated; the dashboard does not display partial guessed totals. The metrics API retains the legacy `pending_verification` field as deprecated for backward compatibility; the UI uses the per-entry `verifiable_pending` and `not_verifiable` breakdown instead.
- Task 8A discovery has a React UI (Task 8A.2) but still performs no official website research and no AI/LLM reasoning; `POSSIBLE_ALIAS`, `POSSIBLE_NEW_ENTRY`, and `UNRESOLVED` are provisional and require SME review. `GPU` has no reliable reference dataset yet, so the UI disables GPU selection and the API reports GPU values as `UNRESOLVED`. Discovery jobs and results are stored only in `masterlist_automation_poc.masterlist_discovery_jobs` with no retention/cleanup job.
- There is no discovery listing, aggregate, or history API, so Discovery History states that the API is unavailable and the dashboard shows `Discovery Jobs` as `Not available`. The only cross-screen analyst-upload discovery shortcut is the most recent run held in browser memory for the current session; it is not persisted and is cleared on reload. Since Task 9B the dashboard's discovery cards instead show the persisted latest catalog run from `masterlist_automation_poc.catalog_runs`.
- There is no reference-baseline summary API, so the Reference Baseline page documents configured workbook paths and identity rules only. It does not read the workbooks, count candidates, or report runtime availability, and every category is shown as `approval_not_verified` because the workbooks carry no approval metadata.
- Task 8A discovery results are not connected to correction proposals or SME review; promoting provisional entries and aliases is Task 8B and is not implemented.
- Task 8A.1 reference data is only as complete as the configured workbooks. The default per-category paths are not tracked in Git, so without `MASTERLIST_REFERENCE_FILES` or a combined `MASTERLIST_PATH` workbook the affected categories report `NO_REFERENCE_DATA` rather than guessing. Reference workbooks carry no approval metadata, so every reference is reported as `approval_not_verified` even when it is configured per category. Approved aliases exist only when the workbook provides an alias sheet or `MASTERLIST_MANUFACTURER_ALIASES` is set; otherwise near matches remain `POSSIBLE_ALIAS`.
- Task 9A catalog discovery covers only the AMD EPYC series pages configured in `AMD_EPYC_CATALOG_URLS` and only product pages discovered from those catalogs; reference entries for other series, legacy catalog pages, or models absent from those catalogs remain unmatched, which lowers recall. Recall is reported against uploaded CPU entries whose source URL is on `amd.com` and is a coverage signal, not an accuracy guarantee. `new_product` rows are proposals only and require SME review before any MasterList change; the headless command never writes to uploaded entries, proposals, exports, or workbooks. amd.com may refuse the honest catalog User-Agent (`CATALOG_USER_AGENT`); such a fetch failure is recorded and reported and is never retried under a different identity — browser-impersonating strings are not used. Task 9B itemizes every unmatched entry in the `Recall Gaps` sheet and stored run with a per-entry reason.
