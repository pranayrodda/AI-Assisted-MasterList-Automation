# AMD AI-Assisted MasterList Automation

The current objective is to reduce manual MasterList maintenance by combining local MasterList analysis with evidence from approved official product pages. Implemented functionality includes read-only gap analysis against the local synthetic EPWD 3.0 MongoDB database, RapidFuzz candidate ranking, MasterList XLSX/JSON upload and persistence, and background fetching of allowlisted official product pages into immutable evidence snapshots. Task 4 adds deterministic, evidence-backed specification extraction from those snapshots and correction proposals for human review. Neither workflow decides that a value is correct or automatically updates an uploaded entry, reference workbook, or EPWD source record.

## Status at a glance

| Area | Status |
|---|---|
| Read-only gap analysis | **Implemented** |
| RapidFuzz candidate suggestions | **Implemented** |
| MasterList XLSX/JSON upload, entry persistence, and batch APIs | **Implemented** |
| Approved official product-page fetching and evidence snapshots | **Implemented; initial allowlist** |
| AMD CPU specification extraction and evidence-backed proposals | **Implemented; deterministic, no LLM** |
| Local synthetic EPWD 3.0 generation and schema checks | **Implemented; retained development utility** |
| Multi-vendor specification extractors | **Planned** |
| SME review and approval workflow | **Planned** |
| Versioned reference knowledge base | **Planned** |
| Frontend for MasterList automation | **Not in scope** |
| LLM or external AI API | **Not implemented** |

## Current architecture

1. **MasterList gap analysis** (`backend/app/masterlist_analyzer.py`) reads only allowlisted fields from `compute_benchmark_dw_synthetic`, counts distinct values, normalizes safe formatting differences, and compares them with the configured workbook.
2. **Candidate matching** (`backend/app/masterlist_suggestions.py`) only considers values reported as `UNMATCHED` or `AMBIGUOUS`. RapidFuzz ranks workbook-derived candidates; identifier guards and available metadata checks reduce unsafe matches. Suggestions require human verification.
3. **Reference workbook parsing** (`backend/app/hygiene/masterlist.py`) loads the configured workbook without writing to it. Its deterministic standardization functions are also used by the retained legacy pipeline.
4. **Source evidence fetching** (`backend/app/source_fetching.py`, `backend/app/source_fetch_service.py`) validates product-page URLs against the configurable official-domain allowlist, checks robots.txt, pins DNS-resolved public IPs, fetches HTML without executing JavaScript, and stores immutable cleaned-text snapshots. Batch/job/source/snapshot persistence is limited to `masterlist_automation_poc`.
5. **Specification extraction and comparison** (`backend/app/spec_extraction/`, `backend/app/spec_comparison.py`, `backend/app/proposal_service.py`) deterministically extracts supported AMD CPU attributes from existing cleaned-text snapshots through a pluggable extractor registry. Every verified attribute keeps exact supporting text and snapshot metadata; fabricated values fail validation. Comparisons use existing workbook field mappings and safe unit normalization, gate on exact SKU identity, and store proposals in `masterlist_automation_poc.extractions` and `masterlist_automation_poc.proposals` without modifying uploaded entries or snapshots.
6. **API and database access** (`backend/app/main.py`, `backend/app/database/mongodb.py`) expose health, gap/suggestion, upload/batch, source-fetch, and proposal endpoints. Gap analysis and suggestions read only `compute_benchmark_dw_synthetic`; upload, batch, source-fetch, and proposal APIs use only `masterlist_automation_poc`. All these paths refuse non-local MongoDB hosts.

The configured workbook is the only candidate source. The synthetic `processor_catalog` collection is never treated as reference knowledge. The workbook has no approval-status field; API responses therefore identify its approval status as `not_recorded_in_workbook`, and suggestions must not be interpreted as approved values.

## Repository structure

```text
backend/
  app/
    main.py                       # FastAPI health, upload, batch, gap, suggestion, fetch, and proposal endpoints
    config.py                     # Environment-based settings
    database/mongodb.py           # Local-only MongoDB connection guard and helpers
    masterlist_analyzer.py        # Allowlisted read-only gap analysis
    masterlist_suggestions.py     # RapidFuzz candidate ranking
    masterlist_uploads.py         # In-memory XLSX/JSON validation and metadata extraction
    masterlist_upload_store.py    # Batch lifecycle, entry persistence, and indexes
    source_fetching.py            # URL validation, pinned HTTPS, robots, retries, parsing
    source_fetch_service.py       # Source registry, immutable snapshots, cache, job progress
    spec_extraction/
      __init__.py                 # Extractor registry exports
      base.py                     # Pluggable extractor interface and evidence validation
      amd_cpu.py                  # Deterministic AMD CPU page extractor
      units.py                    # Unit normalization and SKU tokenization
    spec_comparison.py            # Field mapping, identity checks, and comparison statuses
    proposal_service.py           # Extraction/proposal persistence, indexes, batch analysis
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
frontend/
  index.html                      # Existing standalone CPU Run Desk prototype
sample_data/
  .gitkeep                       # Client-provided schemas/workbooks are not tracked
reports/                          # Existing generated synthetic-profile reports
tests/                            # API, analyzer, generator, and legacy regression tests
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
| `MASTERLIST_PATH` | Local reference workbook path | `sample_data/MasterList_v3.xlsx` |
| `MONGODB_SERVER_SELECTION_TIMEOUT_MS` | MongoDB server-selection timeout | `5000` |
| `OFFICIAL_SOURCE_DOMAINS` | Comma-separated official host roots; subdomains are allowed | `amd.com,intel.com,dell.com,aws.amazon.com,learn.microsoft.com,cloud.google.com` |
| `SOURCE_FETCH_TIMEOUT_SECONDS` | Per-request socket timeout | `10` |
| `SOURCE_FETCH_MAX_BYTES` | Maximum response body size (maximum 20 MiB) | `2097152` |
| `SOURCE_FETCH_RETRY_ATTEMPTS` | Attempts for network errors, 429, and 5xx | `3` |
| `SOURCE_FETCH_RATE_LIMIT_SECONDS` | Minimum interval between requests per approved domain | `1` |
| `SOURCE_FETCH_CACHE_TTL_SECONDS` | Reuse window for successful snapshots | `86400` |
| `SOURCE_FETCH_USER_AGENT` | HTTP User-Agent used by the fetcher | `AMD-MasterList-EvidenceBot/1.0` |

The MasterList workbook is a local input and is excluded from Git. If it is absent or does not contain values for a requested field, the gap API marks matching `PENDING` and the suggestion API returns `REFERENCE_DATA_UNAVAILABLE`.

## Run the API

From the repository root:

```powershell
uvicorn backend.app.main:app --reload --env-file backend\.env
```

OpenAPI documentation is available at `http://127.0.0.1:8000/docs`. The existing `/ui/` route serves a standalone browser prototype; it is not connected to these MasterList endpoints.

## Implemented API

### Upload a MasterList

```text
POST /masterlist/upload
Content-Type: multipart/form-data
file=<.xlsx or .json>
list_type=<optional: CPU, Cloud instance, OEM server, or GPU>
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

### Read upload batches and entries

- `GET /masterlist/batches?limit=100&offset=0` lists batches, newest first, with pagination.
- `GET /masterlist/batches/{batch_id}` returns batch metadata, persisted-entry count, and counts by verification status.
- `GET /masterlist/batches/{batch_id}/entries?limit=100&offset=0&verification_status=pending` returns original uploaded fields with pagination and an optional exact status filter. `limit` is 1–500; `offset` must be non-negative. Failed or in-progress batch entries return HTTP 409 rather than exposing partial data.

The batch list returns `{ "total": 1, "limit": 100, "offset": 0, "batches": [...] }`; each batch includes its ID, filename, list type, row count, status, timestamp, and safe failure reason when present. Batch detail adds `total_entries` and a `verification_status_summary`, for example `{ "total_entries": 1, "verification_status_summary": { "pending": 1 } }`.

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

## Retained legacy utilities (not the current project workflow)

These are preserved for existing users and tests, not positioned as the future product:

- `python -m backend.seed_synthetic_data` creates the deterministic EPWD sample in the synthetic database only when all target collections are empty. It is not safe to rerun after data exists; it never drops collections.
- `python -m backend.profile_synthetic_data` is read-only and produces schema, relationship, profiling, and legacy Isolation Forest reports.
- `python -m backend.run_hygiene` runs the older correction/review pipeline and writes to the distinct configured hygiene output database. It is not used by the MasterList APIs.

These commands have local MongoDB guards. Do not use the legacy writer as the MasterList automation workflow; it remains only to preserve existing tested functionality.

## Next steps

1. **SME approval workflow:** add review status transitions (accept/reject with rationale) and audit history for stored proposals. No approval API or UI exists yet, and proposals remain `pending`.
2. **React review UI:** build a review interface over the paginated proposal API showing original values, proposed values, comparison status, and exact snapshot evidence.
3. **Additional official-source extractors:** implement Intel, Dell, AWS, Azure, and GCP extractors behind the existing pluggable interface.
4. **Versioned reference knowledge:** store provenance, source evidence, approval state, and revisions in a governed reference store; the current workbook has no version or approval metadata.
5. **Discovery and operations hardening:** add approved discovery connectors and durable job processing/reconciliation.

Do not treat Task 4 proposals as approved facts; the next task should define the review and provenance model before any automatic correction.

## Tests

Run the full suite from the repository root:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

The suite covers API validation, read-only gap/suggestion behavior, candidate ranking and identifier protection, upload and batch persistence, official source URL/redirect/robots/DNS protections, mocked fetch behavior, caching, immutable snapshots, background jobs, deterministic AMD CPU specification extraction, evidence validation, SKU identity/suffix protection, unit normalization, comparison statuses, duplicate proposal prevention, MongoDB write isolation, proposal API pagination/filtering, synthetic generation, and retained legacy behavior. No live website requests are made by tests.

## Known limitations

- The workbook is not versioned and does not record approval status; its values are used as the configured reference, but the API cannot verify that they are approved or current.
- Metadata checks only run for supported contexts when source and workbook metadata are present. Missing or conflicting source metadata is not inferred.
- Candidate scoring is lexical and deterministic; domain-specific evidence beyond the listed metadata and identifiers is not considered.
- The upload endpoint handles one recognized list type per file. JSON field values retain their JSON types and nested structures; XLSX cells are retained as text by the current workbook reader. Entry row numbers are 1-based data-row ordinals (the XLSX header is not counted). The upload stores the source URL exactly in each entry; only the batch summary and fetcher canonical URL remove query strings and fragments. Evidence fetching is limited to initial configured hosts; specification extraction is a separate deterministic step limited to AMD CPU pages.
- Specification extraction currently supports AMD CPU product pages only and relies on deterministic labels and patterns in stored cleaned page text. Pages that render specifications only through JavaScript, use unmodeled layouts, or omit labels can remain unverified.
- Proposals are suggestions backed by snapshot evidence; they do not prove the official page is current or authoritative. No SME review/approval API, frontend, versioned reference store, or automatic correction is implemented.
- Extraction idempotency includes the parser version, while proposal idempotency is keyed to batch, snapshot, entry, and field. A new snapshot can produce a new set of proposals; a new parser version for the same snapshot creates a new extraction record but reuses existing proposals.
- Fetch jobs are process-background tasks rather than durable queue workers. A process restart can leave a job in `processing`; no job recovery/reconciliation endpoint is implemented yet.
- Site terms and robots policies can change; administrators must maintain the domain allowlist and review terms. The fetcher does not establish that page content is official beyond the configured hostname and has no human approval/provenance workflow yet.
- Reference discovery, SME approval, version history, and a production-grade UI are planned, not implemented.
