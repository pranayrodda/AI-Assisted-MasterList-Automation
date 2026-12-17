# AMD AI-Assisted MasterList Automation

The current objective is to reduce manual MasterList maintenance. The implemented workflow finds values in the local synthetic EPWD 3.0 MongoDB database that are not represented in the configured MasterList workbook, then ranks possible workbook matches for human review. It does not decide that a value is correct or update a reference or source record.

## Status at a glance

| Area | Status |
|---|---|
| Read-only gap analysis | **Implemented** |
| RapidFuzz candidate suggestions | **Implemented** |
| Local synthetic EPWD 3.0 generation and schema checks | **Implemented; retained development utility** |
| Reference discovery from external or internal sources | **Planned** |
| SME review and approval workflow | **Planned** |
| Versioned reference knowledge base | **Planned** |
| Frontend for MasterList automation | **Not in scope** |
| LLM or external AI API | **Not implemented** |

## Current architecture

1. **MasterList gap analysis** (`backend/app/masterlist_analyzer.py`) reads only allowlisted fields from `compute_benchmark_dw_synthetic`, counts distinct values, normalizes safe formatting differences, and compares them with the configured workbook.
2. **Candidate matching** (`backend/app/masterlist_suggestions.py`) only considers values reported as `UNMATCHED` or `AMBIGUOUS`. RapidFuzz ranks workbook-derived candidates; identifier guards and available metadata checks reduce unsafe matches. Suggestions require human verification.
3. **Reference workbook parsing** (`backend/app/hygiene/masterlist.py`) loads the configured workbook without writing to it. Its deterministic standardization functions are also used by the retained legacy pipeline.
4. **API and database access** (`backend/app/main.py`, `backend/app/database/mongodb.py`) expose health and MasterList endpoints. MasterList endpoints are read-only and refuse non-local MongoDB hosts or a source database other than `compute_benchmark_dw_synthetic`.

The configured workbook is the only candidate source. The synthetic `processor_catalog` collection is never treated as reference knowledge. The workbook has no approval-status field; API responses therefore identify its approval status as `not_recorded_in_workbook`, and suggestions must not be interpreted as approved values.

## Repository structure

```text
backend/
  app/
    main.py                       # FastAPI health, gap, and suggestion endpoints
    config.py                     # Environment-based settings
    database/mongodb.py           # Local-only MongoDB connection guard and helpers
    masterlist_analyzer.py        # Allowlisted read-only gap analysis
    masterlist_suggestions.py     # RapidFuzz candidate ranking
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

Legacy profiling and hygiene files remain because they are referenced by command-line entry points and current tests. Removing or relocating them would break tested functionality without helping the current read-only MasterList workflow. The existing `/ui/` prototype is likewise retained but is not part of this project phase.

## Setup

Requirements: Python 3.10+ and a **local** MongoDB server.

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
py -m pip install -r backend\requirements.txt
Copy-Item backend\.env.example backend\.env
```

`backend\.env` is ignored by Git. Defaults target `mongodb://localhost:27017`. Do not point this project at production. MongoDB access used by the application and retained scripts is restricted to local loopback hosts; the MasterList APIs additionally require the fixed synthetic source database.

AMD-provided schemas, the data dictionary, and MasterList workbooks under `sample_data/` are intentionally excluded from Git until repository storage is explicitly approved. The complete local test suite, synthetic generator, and legacy profiler require those files; a clean checkout needs them provisioned through an approved private process before those commands can run.

| Setting | Purpose | Default |
|---|---|---|
| `MONGODB_URI` | Local MongoDB URI | `mongodb://localhost:27017` |
| `MONGODB_DATABASE` | Database used by `/health/db` | `amd_ai_data_hygiene` |
| `MONGODB_SOURCE_DATABASE` | Synthetic EPWD source for the MasterList APIs and legacy pipeline | `compute_benchmark_dw_synthetic` |
| `MONGODB_HYGIENE_DATABASE` | Separate output database for the legacy writer only | `compute_benchmark_hygiene_synthetic` |
| `MASTERLIST_PATH` | Local reference workbook path | `sample_data/MasterList_v3.xlsx` |
| `MONGODB_SERVER_SELECTION_TIMEOUT_MS` | MongoDB server-selection timeout | `5000` |

The MasterList workbook is a local input and is excluded from Git. If it is absent or does not contain values for a requested field, the gap API marks matching `PENDING` and the suggestion API returns `REFERENCE_DATA_UNAVAILABLE`.

## Run the API

From the repository root:

```powershell
uvicorn backend.app.main:app --reload --env-file backend\.env
```

OpenAPI documentation is available at `http://127.0.0.1:8000/docs`. The existing `/ui/` route serves a standalone browser prototype; it is not connected to these MasterList endpoints.

## Implemented API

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

Both MasterList endpoints only read the synthetic database and configured workbook. They do not update MongoDB or approve suggestions. No external websites or AI services are contacted.

## Retained legacy utilities (not the current project workflow)

These are preserved for existing users and tests, not positioned as the future product:

- `python -m backend.seed_synthetic_data` creates the deterministic EPWD sample in the synthetic database only when all target collections are empty. It is not safe to rerun after data exists; it never drops collections.
- `python -m backend.profile_synthetic_data` is read-only and produces schema, relationship, profiling, and legacy Isolation Forest reports.
- `python -m backend.run_hygiene` runs the older correction/review pipeline and writes to the distinct configured hygiene output database. It is not used by the MasterList APIs.

These commands have local MongoDB guards. Do not use the legacy writer as the MasterList automation workflow; it remains only to preserve existing tested functionality.

## Planned architecture

1. **Reference discovery:** discover and evaluate candidate facts from approved internal data sources; no discovery connectors or external retrieval exist yet.
2. **SME approval:** review, accept, reject, and provide rationale for proposed reference updates; no approval UI or workflow exists yet.
3. **Versioned reference knowledge:** store provenance, source evidence, approval state, and revisions in a governed reference store; the current workbook has no version or approval metadata.

The next development task should define the reference-knowledge record and provenance/approval model before adding any automatic discovery source. That will establish what counts as an approved fact and preserve its evidence and history.

## Tests

Run the full suite from the repository root:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

The suite covers API validation, read-only gap/suggestion behavior, candidate ranking and identifier protection, metadata conflicts, missing references, synthetic generation, and retained legacy behavior.

## Known limitations

- The workbook is not versioned and does not record approval status; its values are used as the configured reference, but the API cannot verify that they are approved or current.
- Metadata checks only run for supported contexts when source and workbook metadata are present. Missing or conflicting source metadata is not inferred.
- Candidate scoring is lexical and deterministic; domain-specific evidence beyond the listed metadata and identifiers is not considered.
- Reference discovery, SME approval, version history, and a production-grade UI are planned, not implemented.
