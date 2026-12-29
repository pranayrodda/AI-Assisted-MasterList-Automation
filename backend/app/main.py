import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from bson.errors import InvalidDocument
from fastapi import (
    BackgroundTasks,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    UploadFile,
    status,
)
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field as PydanticField, field_validator, model_validator
from pymongo.errors import PyMongoError

from .catalog_comparison import CATEGORY_ORDER
from .catalog_proposals import (
    CatalogProposalError,
    list_catalog_proposals,
    record_catalog_proposal_decision,
)
from .catalog_run_store import (
    CatalogRunError,
    get_catalog_run,
    latest_catalog_run,
    list_catalog_findings,
    list_catalog_recall_gaps,
    list_catalog_runs,
    read_catalog_report_download,
)
from .config import Settings, get_settings
from .cpu_list_builder import build_and_evaluate_cpu_list
from .discovery_report import build_discovery_report
from .export_service import (
    ExportError,
    create_batch_export,
    read_export_download,
)
from .masterlist_versions import (
    MasterListVersionError,
    get_current_masterlist_view,
    list_published_versions,
    publish_approved_version,
    read_draft_bytes,
    read_published_version_bytes,
)
from .scheduled_job import (
    DailyDiscoveryScheduler,
    JobAlreadyRunningError,
    get_job_run,
    list_job_runs,
    run_discovery_job,
    scheduler_status,
)
from .database.mongodb import (
    close_mongo_client,
    get_mongo_client,
    is_local_mongodb_uri,
    ping_database,
)
from .masterlist_analyzer import (
    FIELD_REFERENCE_KEYS,
    SYNTHETIC_DATABASE,
    generate_gap_report,
)
from .masterlist_discovery import (
    DISCOVERY_JOB_COLLECTION,
    DiscoveryError,
    build_discovery_job,
    ensure_discovery_indexes,
    parse_discovery_upload,
    public_discovery,
)
from .masterlist_suggestions import generate_suggestion_report
from .masterlist_uploads import (
    MAX_UPLOAD_BYTES,
    UPLOAD_BATCH_COLLECTION,
    UPLOAD_BATCH_DATABASE,
    parse_masterlist_upload,
    safe_upload_filename,
)
from .masterlist_upload_store import (
    UPLOAD_ENTRIES_COLLECTION,
    ensure_upload_indexes,
    persist_uploaded_rows,
)
from .proposal_service import (
    PROPOSAL_COLLECTION,
    analyze_batch_proposals,
    list_batch_proposals,
)
from .review_service import (
    ReviewError,
    decide_proposal,
    decide_review_group,
    get_proposal_history,
    list_batch_decisions,
    list_review_groups,
)
from .source_registry import (
    SOURCE_REGISTRY_COLLECTION,
    summarize_registry_documents,
)
from .source_fetch_service import (
    FETCH_JOB_COLLECTION,
    collect_batch_sources,
    create_fetch_job,
    ensure_source_indexes,
    run_source_fetch_job,
)
from .verification_readiness import (
    compute_verification_breakdown,
    legacy_pending_verification_count,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


class _DecisionRequestBase(BaseModel):
    action: Literal["APPROVE", "REJECT", "REQUEST_CHANGES"]
    reviewer_id: str = PydanticField(min_length=1, max_length=200)
    reason: str | None = PydanticField(default=None, max_length=2000)
    request_id: str = PydanticField(min_length=1, max_length=200)

    @field_validator("reviewer_id", "request_id")
    @classmethod
    def _strip_required_text(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("must not be blank")
        return stripped

    @field_validator("reason")
    @classmethod
    def _clean_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None

    @model_validator(mode="after")
    def _require_reason_for_negative_actions(self):
        if self.action in {"REJECT", "REQUEST_CHANGES"} and not self.reason:
            raise ValueError(
                "A reason is required when rejecting or requesting changes."
            )
        return self


class ProposalDecisionRequest(_DecisionRequestBase):
    expected_proposal_version: int = PydanticField(ge=1)


class ReviewGroupDecisionRequest(_DecisionRequestBase):
    expected_proposal_version: int | None = PydanticField(
        default=None,
        ge=1,
    )


class ExportRequest(BaseModel):
    format: Literal["xlsx", "json"] = "xlsx"
    include_audit: bool = True
    request_id: str | None = PydanticField(default=None, max_length=200)

    @field_validator("request_id")
    @classmethod
    def _strip_request_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("must not be blank")
        return stripped


class CatalogProposalDecisionRequest(BaseModel):
    action: Literal["APPROVE", "REJECT", "REQUEST_CHANGES"]
    reviewer_id: str = PydanticField(min_length=1, max_length=200)
    reason: str | None = PydanticField(default=None, max_length=2000)
    request_id: str = PydanticField(min_length=1, max_length=200)
    expected_proposal_version: int = PydanticField(ge=1)


class PublishMasterListRequest(BaseModel):
    reviewer_id: str = PydanticField(min_length=1, max_length=200)
    confirm: bool = False
    run_id: str | None = None
    category: Literal["CPU", "instanceType"] = "CPU"


class RunJobRequest(BaseModel):
    refresh: bool = False
    target: Literal["amd_cpu", "aws_instancetype"] = "amd_cpu"
    max_instances: int | None = PydanticField(default=None, ge=1, le=5000)


def _run_scheduled_discovery() -> None:
    settings = get_settings()
    if not is_local_mongodb_uri(settings.mongodb_uri):
        logger.warning("Scheduled discovery skipped: non-local MongoDB URI.")
        return
    database = get_mongo_client()[UPLOAD_BATCH_DATABASE]
    run_discovery_job(database, settings, trigger="scheduled", refresh=False)


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings = get_settings()
    scheduler = DailyDiscoveryScheduler(settings, _run_scheduled_discovery)
    scheduler.start()
    try:
        yield
    finally:
        scheduler.stop()
        close_mongo_client()


app = FastAPI(
    title="AMD AI-Assisted MasterList Automation",
    description=(
        "MasterList upload persistence, batch retrieval, gap analysis, and candidate suggestions."
    ),
    lifespan=lifespan,
)

FRONTEND_LEGACY_DIRECTORY = Path(__file__).resolve().parents[2] / "frontend" / "legacy"
app.mount(
    "/ui",
    StaticFiles(directory=FRONTEND_LEGACY_DIRECTORY, html=True),
    name="cpu-run-desk",
)


@app.get("/health", tags=["health"])
def health_check() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/db", tags=["health"])
def database_health_check() -> dict[str, str]:
    try:
        ping_database()
    except (PyMongoError, ValueError) as exc:
        logger.exception("MongoDB health check failed")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MongoDB is unavailable",
        ) from exc

    return {"status": "ok", "database": "connected"}


def _local_synthetic_database() -> tuple[Any, Settings]:
    settings = get_settings()
    if settings.mongodb_source_database != SYNTHETIC_DATABASE:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Refusing to analyze a database other than the synthetic source.",
        )
    if not is_local_mongodb_uri(settings.mongodb_uri):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Refusing to connect to a non-local MongoDB server.",
        )
    return get_mongo_client()[SYNTHETIC_DATABASE], settings


def _local_upload_database() -> Any:
    settings = get_settings()
    if not is_local_mongodb_uri(settings.mongodb_uri):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MasterList uploads require a local MongoDB server.",
        )
    return get_mongo_client()[UPLOAD_BATCH_DATABASE]


def _public_batch(batch: dict[str, Any]) -> dict[str, Any]:
    hidden_fields = {
        "_id",
        "content_sha256",
        "idempotency_key_hash",
        "processing_attempt_id",
    }
    return {key: value for key, value in batch.items() if key not in hidden_fields}


def _batch_failure(database: Any, batch_id: str, attempt_id: str) -> None:
    try:
        database[UPLOAD_BATCH_COLLECTION].update_one(
            {"batch_id": batch_id, "processing_attempt_id": attempt_id},
            {
                "$set": {
                    "processing_status": "failed",
                    "failure_reason": "entry_persistence_failed",
                },
                "$unset": {"processing_attempt_id": ""},
            },
        )
    except PyMongoError as exc:
        logger.error(
            "Could not mark MasterList batch %s failed (%s)",
            batch_id,
            type(exc).__name__,
        )


@app.get("/masterlist/gaps", tags=["masterlist"])
def masterlist_gaps(
    collection: str,
    field_path: str,
    limit: int = Query(default=100, ge=1, le=1000),
) -> dict[str, Any]:
    if (collection, field_path) not in FIELD_REFERENCE_KEYS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Collection or field_path is not in the analyzer allowlist.",
        )

    try:
        database, settings = _local_synthetic_database()
        return generate_gap_report(
            database,
            collection,
            field_path,
            limit,
            masterlist_path=Path(settings.masterlist_path),
        )
    except PyMongoError as exc:
        logger.exception("MasterList gap analysis failed to read MongoDB")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Synthetic MongoDB source is unavailable.",
        ) from exc
    except (OSError, ValueError) as exc:
        logger.exception("MasterList gap analysis failed to load references")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MasterList reference data could not be loaded.",
        ) from exc


@app.get("/masterlist/suggestions", tags=["masterlist"])
def masterlist_suggestions(
    collection: str,
    field_path: str,
    limit: int = Query(default=100, ge=1, le=1000),
) -> dict[str, Any]:
    if (collection, field_path) not in FIELD_REFERENCE_KEYS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Collection or field_path is not in the analyzer allowlist.",
        )
    try:
        database, settings = _local_synthetic_database()
        return generate_suggestion_report(
            database,
            collection,
            field_path,
            limit,
            masterlist_path=Path(settings.masterlist_path),
        )
    except PyMongoError as exc:
        logger.exception("MasterList suggestions failed to read MongoDB")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Synthetic MongoDB source is unavailable.",
        ) from exc
    except (OSError, ValueError) as exc:
        logger.exception("MasterList suggestions failed to load references")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MasterList reference data could not be loaded.",
        ) from exc


@app.post("/masterlist/upload", tags=["masterlist"])
async def upload_masterlist(
    file: UploadFile = File(...),
    list_type: str | None = Form(default=None),
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key",
        min_length=1,
        max_length=200,
    ),
) -> JSONResponse:
    filename = safe_upload_filename(file.filename)
    try:
        content = await file.read(MAX_UPLOAD_BYTES + 1)
    finally:
        await file.close()

    parsed = parse_masterlist_upload(filename, content, list_type)
    upload_timestamp = datetime.now(timezone.utc)
    key_value = idempotency_key.strip() if idempotency_key else None
    if idempotency_key is not None and not key_value:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Idempotency-Key must not be blank.",
        )
    idempotency_hash = (
        sha256(key_value.encode("utf-8")).hexdigest() if key_value else None
    )
    content_hash = sha256(content).hexdigest()
    batch = {
        "filename": filename,
        "list_type": parsed.list_type,
        "upload_timestamp": upload_timestamp,
        "row_count": parsed.row_count,
        "column_names": parsed.column_names,
        "product_identifiers": parsed.product_identifiers,
        "source_urls": parsed.source_urls,
        "processing_status": "rejected" if parsed.validation_errors else "processing",
        "validation_errors": parsed.validation_errors,
        "content_sha256": content_hash,
    }
    if idempotency_hash:
        batch["idempotency_key_hash"] = idempotency_hash

    try:
        database = _local_upload_database()
        ensure_upload_indexes(database)
        batches = database[UPLOAD_BATCH_COLLECTION]
        existing = (
            batches.find_one({"idempotency_key_hash": idempotency_hash})
            if idempotency_hash
            else None
        )
        if existing:
            if (
                existing.get("content_sha256") != content_hash
                or existing.get("list_type") != parsed.list_type
            ):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Idempotency-Key was already used for different upload content.",
                )
            if existing.get("processing_status") == "completed":
                return JSONResponse(
                    status_code=status.HTTP_200_OK,
                    content=jsonable_encoder(_public_batch(existing)),
                )
            if existing.get("processing_status") == "rejected":
                return JSONResponse(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    content=jsonable_encoder(_public_batch(existing)),
                )
            if existing.get("processing_status") == "processing":
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="This upload batch is already processing.",
                )
            batch_id = existing["batch_id"]
            upload_timestamp = existing.get("upload_timestamp", upload_timestamp)
            attempt_id = str(uuid4())
            batch.update(
                {
                    "batch_id": batch_id,
                    "processing_status": "processing",
                    "processing_attempt_id": attempt_id,
                }
            )
            batches.update_one(
                {"batch_id": batch_id},
                {
                    "$set": {
                        "processing_status": "processing",
                        "processing_attempt_id": attempt_id,
                    },
                    "$unset": {"failure_reason": ""},
                },
            )
        else:
            batch_id = str(uuid4())
            batch.update({"_id": batch_id, "batch_id": batch_id})
            attempt_id = None
            if not parsed.validation_errors:
                attempt_id = str(uuid4())
                batch["processing_attempt_id"] = attempt_id
            batches.insert_one(batch)
    except HTTPException:
        raise
    except (PyMongoError, ValueError) as exc:
        logger.error(
            "MasterList upload batch could not be initialized (%s)",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Upload batch could not be initialized in the local POC database.",
        ) from exc

    if parsed.validation_errors:
        response = _public_batch(batch)
        response.pop("content_sha256", None)
        response.pop("idempotency_key_hash", None)
        response.pop("processing_attempt_id", None)
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content=jsonable_encoder(response),
        )

    if attempt_id is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Upload batch could not be initialized.",
        )

    try:
        total_entries = persist_uploaded_rows(
            database,
            batch_id,
            parsed.list_type or "",
            parsed.rows,
            upload_timestamp,
        )
        batches.update_one(
            {"batch_id": batch_id, "processing_attempt_id": attempt_id},
            {
                "$set": {
                    "processing_status": "completed",
                    "entry_count": total_entries,
                },
                "$unset": {"processing_attempt_id": "", "failure_reason": ""},
            },
        )
        stored_batch = batches.find_one({"batch_id": batch_id})
        if not stored_batch or stored_batch.get("processing_status") != "completed":
            raise RuntimeError("batch_completion_not_confirmed")
    except (PyMongoError, InvalidDocument, RuntimeError, ValueError) as exc:
        _batch_failure(database, batch_id, attempt_id)
        logger.error(
            "MasterList upload entries failed for batch %s (%s)",
            batch_id,
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "message": "Uploaded entries could not be persisted.",
                "batch_id": batch_id,
                "failure_reason": "entry_persistence_failed",
            },
        ) from exc

    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=jsonable_encoder(_public_batch(stored_batch)),
    )


@app.get("/masterlist/batches", tags=["masterlist"])
def list_masterlist_batches(
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    try:
        batches = _local_upload_database()[UPLOAD_BATCH_COLLECTION]
        total = batches.count_documents({})
        page = list(
            batches.find(
                {},
                {
                    "_id": 0,
                    "batch_id": 1,
                    "filename": 1,
                    "list_type": 1,
                    "row_count": 1,
                    "processing_status": 1,
                    "upload_timestamp": 1,
                    "failure_reason": 1,
                },
            )
            .sort("upload_timestamp", -1)
            .skip(offset)
            .limit(limit)
        )
        return {
            "total": total,
            "limit": limit,
            "offset": offset,
            "batches": page,
        }
    except (PyMongoError, ValueError) as exc:
        logger.error("Could not list MasterList batches (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MasterList batches are unavailable.",
        ) from exc


@app.get("/masterlist/batches/{batch_id}", tags=["masterlist"])
def get_masterlist_batch(batch_id: str) -> dict[str, Any]:
    try:
        database = _local_upload_database()
        batch = database[UPLOAD_BATCH_COLLECTION].find_one({"batch_id": batch_id})
        if not batch:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="MasterList batch was not found.",
            )
        entries = database[UPLOAD_ENTRIES_COLLECTION]
        verification_summary: dict[str, int] = {}
        entry_rows = list(
            entries.find(
                {"batch_id": batch_id},
                {
                    "_id": 1,
                    "batch_id": 1,
                    "row_number": 1,
                    "list_type": 1,
                    "source_url": 1,
                    "verification_status": 1,
                },
            )
        )
        for entry in entry_rows:
            verification_status = entry.get("verification_status", "unknown")
            verification_summary[verification_status] = (
                verification_summary.get(verification_status, 0) + 1
            )
        processed_ids = _processed_entry_ids(database, batch_id)
        result = _public_batch(batch)
        result["total_entries"] = len(entry_rows)
        # Retained for backward compatibility. Raw verification_status values
        # are stored entry state and are not a verification-readiness metric;
        # use ``verification_breakdown`` instead.
        result["verification_status_summary"] = verification_summary
        result["verification_breakdown"] = compute_verification_breakdown(
            entry_rows,
            get_settings(),
            processed_entry_ids=processed_ids,
        )
        return result
    except HTTPException:
        raise
    except (PyMongoError, ValueError) as exc:
        logger.error("Could not read MasterList batch (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MasterList batch is unavailable.",
        ) from exc


def _processed_entry_ids(database: Any, batch_id: str) -> set[str]:
    processed: set[str] = set()
    for proposal in database[PROPOSAL_COLLECTION].find(
        {"batch_id": batch_id},
        {"_id": 0, "uploaded_entry_id": 1},
    ):
        entry_id = proposal.get("uploaded_entry_id")
        if entry_id:
            processed.add(str(entry_id))
    return processed


@app.get("/masterlist/dashboard/metrics", tags=["masterlist"])
@app.get("/masterlist/metrics", tags=["masterlist"], include_in_schema=False)
def get_masterlist_dashboard_metrics() -> dict[str, Any]:
    try:
        database = _local_upload_database()
        settings = get_settings()
        entry_rows: list[dict[str, Any]] = []
        processed_ids: set[str] = set()
        completed_batches = list(
            database[UPLOAD_BATCH_COLLECTION].find(
                {"processing_status": "completed"},
                {"_id": 0, "batch_id": 1},
            )
        )
        for batch in completed_batches:
            batch_id = batch.get("batch_id")
            if not batch_id:
                continue
            entry_rows.extend(
                database[UPLOAD_ENTRIES_COLLECTION].find(
                    {"batch_id": batch_id},
                    {
                        "_id": 1,
                        "batch_id": 1,
                        "row_number": 1,
                        "list_type": 1,
                        "source_url": 1,
                        "verification_status": 1,
                    },
                )
            )
            processed_ids.update(_processed_entry_ids(database, batch_id))
        breakdown = compute_verification_breakdown(
            entry_rows,
            settings,
            processed_entry_ids=processed_ids,
        )
        # Deprecated: kept only for backward compatibility with the old
        # "Pending verification" card. It counts raw verification_status ==
        # "pending" rows, which is not verifiable work. Use
        # ``verifiable_pending`` instead.
        breakdown["pending_verification"] = legacy_pending_verification_count(
            entry_rows
        )
        # Task 9B: latest persisted catalog discovery run, or null when no
        # run exists yet. Every discovery number in the UI comes from here.
        breakdown["latest_run"] = latest_catalog_run(database)
        return breakdown
    except (PyMongoError, ValueError) as exc:
        logger.error(
            "Could not compute MasterList dashboard metrics (%s)",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MasterList dashboard metrics are unavailable.",
        ) from exc


@app.get("/masterlist/batches/{batch_id}/entries", tags=["masterlist"])
def list_masterlist_batch_entries(
    batch_id: str,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    verification_status: str | None = Query(default=None, min_length=1, max_length=50),
) -> dict[str, Any]:
    try:
        database = _local_upload_database()
        batch = database[UPLOAD_BATCH_COLLECTION].find_one({"batch_id": batch_id})
        if not batch:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="MasterList batch was not found.",
            )
        if batch.get("processing_status") in {"processing", "failed"}:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Entries are unavailable until batch persistence completes.",
            )

        query: dict[str, Any] = {"batch_id": batch_id}
        if verification_status is not None:
            query["verification_status"] = verification_status
        entries = database[UPLOAD_ENTRIES_COLLECTION]
        total = entries.count_documents(query)
        page = list(
            entries.find(query, {"_id": 0})
            .sort("row_number", 1)
            .skip(offset)
            .limit(limit)
        )
        return {
            "batch_id": batch_id,
            "total": total,
            "limit": limit,
            "offset": offset,
            "verification_status": verification_status,
            "entries": page,
        }
    except HTTPException:
        raise
    except (PyMongoError, ValueError) as exc:
        logger.error(
            "Could not list MasterList batch entries (%s)",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MasterList batch entries are unavailable.",
        ) from exc


@app.post(
    "/masterlist/batches/{batch_id}/fetch-sources",
    status_code=status.HTTP_202_ACCEPTED,
    tags=["masterlist"],
)
def fetch_masterlist_sources(
    batch_id: str,
    background_tasks: BackgroundTasks,
    refresh: bool = Query(default=False),
) -> dict[str, Any]:
    try:
        database = _local_upload_database()
        batch = database[UPLOAD_BATCH_COLLECTION].find_one({"batch_id": batch_id})
        if not batch:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="MasterList batch was not found.",
            )
        if batch.get("processing_status") != "completed":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Sources can only be fetched for completed batches.",
            )

        settings = get_settings()
        entries = list(
            database[UPLOAD_ENTRIES_COLLECTION].find(
                {"batch_id": batch_id},
                {
                    "_id": 0,
                    "source_url": 1,
                    "list_type": 1,
                    "product_key": 1,
                },
            )
        )
        sources, validation_errors = collect_batch_sources(entries, settings)
        ensure_source_indexes(database)
        job_id = create_fetch_job(
            database,
            batch_id,
            sources,
            validation_errors,
            refresh,
        )
        background_tasks.add_task(
            run_source_fetch_job,
            database,
            job_id,
            sources,
            settings,
            refresh,
        )
        return {
            "job_id": job_id,
            "status": "queued",
            "total_sources": len(sources) + sum(validation_errors.values()),
        }
    except HTTPException:
        raise
    except (PyMongoError, ValueError) as exc:
        logger.error("Could not enqueue source fetching (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Source fetching could not be queued.",
        ) from exc


@app.get("/masterlist/fetch-jobs/{job_id}", tags=["masterlist"])
def get_masterlist_fetch_job(job_id: str) -> dict[str, Any]:
    try:
        job = _local_upload_database()[FETCH_JOB_COLLECTION].find_one(
            {"job_id": job_id},
            {
                "_id": 0,
                "job_id": 1,
                "batch_id": 1,
                "status": 1,
                "total_sources": 1,
                "completed": 1,
                "failed": 1,
                "cached": 1,
                "error_summary": 1,
                "created_at": 1,
                "started_at": 1,
                "completed_at": 1,
            },
        )
        if not job:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Fetch job was not found.",
            )
        return job
    except HTTPException:
        raise
    except (PyMongoError, ValueError) as exc:
        logger.error("Could not read source-fetch job (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Source-fetch job is unavailable.",
        ) from exc


@app.post("/masterlist/batches/{batch_id}/analyze", tags=["masterlist"])
def analyze_masterlist_batch(batch_id: str) -> dict[str, Any]:
    try:
        database = _local_upload_database()
        batch = database[UPLOAD_BATCH_COLLECTION].find_one({"batch_id": batch_id})
        if not batch:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="MasterList batch was not found.",
            )
        if batch.get("processing_status") != "completed":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Proposals can only be generated for completed batches.",
            )
        return analyze_batch_proposals(database, batch_id, get_settings())
    except HTTPException:
        raise
    except (PyMongoError, InvalidDocument, ValueError) as exc:
        logger.error("MasterList analysis failed (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MasterList analysis could not be completed.",
        ) from exc


@app.get("/masterlist/batches/{batch_id}/proposals", tags=["masterlist"])
def list_masterlist_batch_proposals(
    batch_id: str,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    comparison_status: str | None = Query(
        default=None,
        min_length=1,
        max_length=50,
    ),
    review_status: str | None = Query(
        default=None,
        min_length=1,
        max_length=50,
    ),
) -> dict[str, Any]:
    try:
        database = _local_upload_database()
        batch = database[UPLOAD_BATCH_COLLECTION].find_one({"batch_id": batch_id})
        if not batch:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="MasterList batch was not found.",
            )
        if batch.get("processing_status") in {"processing", "failed"}:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Proposals are unavailable until batch persistence completes.",
            )
        return list_batch_proposals(
            database,
            batch_id,
            limit=limit,
            offset=offset,
            comparison_status=comparison_status,
            review_status=review_status,
        )
    except HTTPException:
        raise
    except (PyMongoError, ValueError) as exc:
        logger.error(
            "Could not list MasterList proposals (%s)",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MasterList proposals are unavailable.",
        ) from exc


@app.post("/masterlist/proposals/{proposal_id}/decision", tags=["masterlist"])
def decide_masterlist_proposal(
    proposal_id: str,
    request: ProposalDecisionRequest,
) -> dict[str, Any]:
    try:
        database = _local_upload_database()
        return decide_proposal(
            database,
            proposal_id,
            action=request.action,
            reviewer_id=request.reviewer_id,
            reason=request.reason,
            expected_proposal_version=request.expected_proposal_version,
            request_id=request.request_id,
        )
    except ReviewError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=exc.detail,
        ) from exc
    except HTTPException:
        raise
    except (PyMongoError, InvalidDocument, ValueError) as exc:
        logger.error(
            "Could not record proposal decision (%s)",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Proposal decision could not be completed.",
        ) from exc


@app.get("/masterlist/review-groups", tags=["masterlist"])
def list_masterlist_review_groups(
    batch_id: str | None = Query(default=None, min_length=1, max_length=200),
    status_filter: str | None = Query(
        default=None,
        alias="status",
        min_length=1,
        max_length=50,
    ),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    try:
        database = _local_upload_database()
        return list_review_groups(
            database,
            batch_id=batch_id,
            status=status_filter,
            limit=limit,
            offset=offset,
        )
    except ReviewError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=exc.detail,
        ) from exc
    except HTTPException:
        raise
    except (PyMongoError, InvalidDocument, ValueError) as exc:
        logger.error(
            "Could not list review groups (%s)",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Review groups are unavailable.",
        ) from exc


@app.post("/masterlist/review-groups/{group_id}/decision", tags=["masterlist"])
def decide_masterlist_review_group(
    group_id: str,
    request: ReviewGroupDecisionRequest,
) -> dict[str, Any]:
    try:
        database = _local_upload_database()
        return decide_review_group(
            database,
            group_id,
            action=request.action,
            reviewer_id=request.reviewer_id,
            reason=request.reason,
            request_id=request.request_id,
            expected_proposal_version=request.expected_proposal_version,
        )
    except ReviewError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=exc.detail,
        ) from exc
    except HTTPException:
        raise
    except (PyMongoError, InvalidDocument, ValueError) as exc:
        logger.error(
            "Could not record review group decision (%s)",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Review group decision could not be completed.",
        ) from exc


@app.get("/masterlist/proposals/{proposal_id}/history", tags=["masterlist"])
def get_masterlist_proposal_history(proposal_id: str) -> dict[str, Any]:
    try:
        database = _local_upload_database()
        return get_proposal_history(database, proposal_id)
    except ReviewError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=exc.detail,
        ) from exc
    except HTTPException:
        raise
    except (PyMongoError, InvalidDocument, ValueError) as exc:
        logger.error(
            "Could not read proposal history (%s)",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Proposal history is unavailable.",
        ) from exc


@app.get("/masterlist/batches/{batch_id}/decisions", tags=["masterlist"])
def list_masterlist_batch_decisions(
    batch_id: str,
    action: str | None = Query(default=None, min_length=1, max_length=50),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    try:
        database = _local_upload_database()
        return list_batch_decisions(
            database,
            batch_id,
            limit=limit,
            offset=offset,
            action=action,
        )
    except ReviewError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=exc.detail,
        ) from exc
    except HTTPException:
        raise
    except (PyMongoError, InvalidDocument, ValueError) as exc:
        logger.error(
            "Could not list batch decisions (%s)",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Batch decisions are unavailable.",
        ) from exc


@app.post("/masterlist/batches/{batch_id}/export", tags=["masterlist"])
def export_masterlist_batch(
    batch_id: str,
    request: ExportRequest,
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key",
        min_length=1,
        max_length=200,
    ),
) -> dict[str, Any]:
    try:
        header_request_id = (
            idempotency_key.strip() if idempotency_key is not None else None
        )
        if idempotency_key is not None and not header_request_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Idempotency-Key must not be blank.",
            )
        if (
            request.request_id is not None
            and header_request_id is not None
            and request.request_id != header_request_id
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Body request_id and Idempotency-Key must match when both are supplied.",
            )
        database = _local_upload_database()
        settings = get_settings()
        return create_batch_export(
            database,
            batch_id,
            export_format=request.format,
            include_audit=request.include_audit,
            export_directory=settings.export_directory,
            request_id=request.request_id or header_request_id,
        )
    except ExportError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=exc.detail,
        ) from exc
    except HTTPException:
        raise
    except (PyMongoError, InvalidDocument, ValueError, OSError) as exc:
        logger.error(
            "MasterList export failed (%s)",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MasterList export could not be completed.",
        ) from exc


@app.get("/masterlist/exports/{export_id}/download", tags=["masterlist"])
def download_masterlist_export(export_id: str) -> Response:
    try:
        database = _local_upload_database()
        settings = get_settings()
        content, media_type, filename = read_export_download(
            database,
            export_id,
            export_directory=settings.export_directory,
        )
        return Response(
            content=content,
            media_type=media_type,
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
            },
        )
    except ExportError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=exc.detail,
        ) from exc
    except HTTPException:
        raise
    except (PyMongoError, InvalidDocument, ValueError, OSError) as exc:
        logger.error(
            "MasterList export download failed (%s)",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MasterList export download is unavailable.",
        ) from exc


@app.get("/masterlist/catalog/runs", tags=["masterlist"])
def list_masterlist_catalog_runs(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """Read-only: persisted catalog discovery runs, newest first."""
    try:
        database = _local_upload_database()
        runs, total = list_catalog_runs(database, limit=limit, offset=offset)
        return {
            "total": total,
            "limit": limit,
            "offset": offset,
            "runs": runs,
        }
    except HTTPException:
        raise
    except (PyMongoError, ValueError) as exc:
        logger.error(
            "Could not list catalog runs (%s)",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Catalog runs are unavailable.",
        ) from exc


@app.get("/masterlist/catalog/runs/{run_id}", tags=["masterlist"])
def get_masterlist_catalog_run(run_id: str) -> dict[str, Any]:
    """Read-only: one catalog run with its metrics and configuration."""
    try:
        database = _local_upload_database()
        run = get_catalog_run(database, run_id)
        if run is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Catalog run was not found.",
            )
        return run
    except HTTPException:
        raise
    except (PyMongoError, ValueError) as exc:
        logger.error(
            "Could not read catalog run (%s)",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Catalog runs are unavailable.",
        ) from exc


@app.get("/masterlist/catalog/runs/{run_id}/findings", tags=["masterlist"])
def list_masterlist_catalog_findings(
    run_id: str,
    category: str | None = Query(default=None, min_length=1, max_length=50),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    """Read-only: findings of one catalog run, optionally by category."""
    if category is not None and category not in CATEGORY_ORDER:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "message": "Unknown finding category.",
                "allowed": list(CATEGORY_ORDER),
            },
        )
    try:
        database = _local_upload_database()
        if get_catalog_run(database, run_id) is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Catalog run was not found.",
            )
        rows, total = list_catalog_findings(
            database,
            run_id,
            category=category,
            page=page,
            page_size=page_size,
        )
        return {
            "run_id": run_id,
            "category": category,
            "page": page,
            "page_size": page_size,
            "total": total,
            "findings": rows,
        }
    except HTTPException:
        raise
    except (PyMongoError, ValueError) as exc:
        logger.error(
            "Could not list catalog findings (%s)",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Catalog findings are unavailable.",
        ) from exc


@app.get("/masterlist/catalog/runs/{run_id}/recall-gaps", tags=["masterlist"])
def list_masterlist_catalog_recall_gaps(run_id: str) -> dict[str, Any]:
    """Read-only: unmatched amd.com reference entries with a reason each."""
    try:
        database = _local_upload_database()
        gaps = list_catalog_recall_gaps(database, run_id)
        return {
            "run_id": run_id,
            "total": len(gaps),
            "recall_gaps": gaps,
        }
    except CatalogRunError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=exc.detail,
        ) from exc
    except HTTPException:
        raise
    except (PyMongoError, ValueError) as exc:
        logger.error(
            "Could not list catalog recall gaps (%s)",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Catalog recall gaps are unavailable.",
        ) from exc


@app.get("/masterlist/catalog/proposals", tags=["masterlist"])
def list_masterlist_catalog_proposals(
    run_id: str | None = Query(default=None),
    review_status: str | None = Query(default=None),
    proposal_type: str | None = Query(default=None),
    list_type: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """Read-only: list persisted catalog proposals (no mutations or approval)."""
    try:
        database = _local_upload_database()
        rows, total = list_catalog_proposals(
            database,
            run_id=run_id,
            review_status=review_status,
            proposal_type=proposal_type,
            list_type=list_type,
            limit=limit,
            offset=offset,
        )
        return {
            "total": total,
            "limit": limit,
            "offset": offset,
            "proposals": rows,
        }
    except HTTPException:
        raise
    except (PyMongoError, ValueError) as exc:
        logger.error(
            "Could not list catalog proposals (%s)",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Catalog proposals are unavailable.",
        ) from exc


@app.post(
    "/masterlist/catalog/proposals/{proposal_id}/decision",
    tags=["masterlist"],
)
def decide_masterlist_catalog_proposal(
    proposal_id: str,
    body: CatalogProposalDecisionRequest,
) -> dict[str, Any]:
    """Record an SME decision on a catalog proposal (append-only, version-checked)."""
    try:
        database = _local_upload_database()
        return record_catalog_proposal_decision(
            database,
            proposal_id=proposal_id,
            action=body.action,
            reviewer_id=body.reviewer_id,
            request_id=body.request_id,
            expected_version=body.expected_proposal_version,
            reason=body.reason,
        )
    except CatalogProposalError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except HTTPException:
        raise
    except (PyMongoError, ValueError) as exc:
        logger.error("Could not record catalog proposal decision (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Catalog proposal decision could not be recorded.",
        ) from exc


@app.get("/masterlist/published/current", tags=["masterlist"])
def get_published_masterlist_current(
    category: Literal["CPU", "instanceType"] = Query(default="CPU"),
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """Return current published MasterList XLSX view (or baseline preview)."""
    try:
        database = _local_upload_database()
        settings = get_settings()
        return get_current_masterlist_view(
            database,
            settings.masterlist_artifact_dir,
            category=category,
            limit=limit,
            offset=offset,
        )
    except HTTPException:
        raise
    except (PyMongoError, ValueError, OSError) as exc:
        logger.error("Could not load current MasterList (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Current MasterList is unavailable.",
        ) from exc


@app.get("/masterlist/published/versions", tags=["masterlist"])
def get_published_masterlist_versions(
    category: Literal["CPU", "instanceType"] | None = Query(default=None),
) -> dict[str, Any]:
    """Return immutable published MasterList version history from XLSX artifacts."""
    settings = get_settings()
    versions = list_published_versions(settings.masterlist_artifact_dir, category=category)
    return {"total": len(versions), "versions": versions}


@app.get(
    "/masterlist/published/versions/{version}/download",
    tags=["masterlist"],
)
def download_published_masterlist_version(
    version: int,
    category: Literal["CPU", "instanceType"] | None = Query(default=None),
) -> Response:
    """Download a published MasterList XLSX artifact by version number."""
    settings = get_settings()
    try:
        content, meta = read_published_version_bytes(
            settings.masterlist_artifact_dir, version, category=category
        )
    except MasterListVersionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    filename = str(meta.get("filename") or f"masterlist_v{version}.xlsx")
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-SHA256": str(meta.get("sha256") or ""),
        },
    )


@app.get(
    "/masterlist/published/drafts/{job_id}/download",
    tags=["masterlist"],
)
def download_draft_masterlist(job_id: str) -> Response:
    """Download a draft MasterList XLSX artifact generated for a job."""
    settings = get_settings()
    try:
        content, meta = read_draft_bytes(settings.masterlist_artifact_dir, job_id)
    except MasterListVersionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    filename = str(meta.get("filename") or f"masterlist_draft_{job_id}.xlsx")
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-SHA256": str(meta.get("sha256") or ""),
        },
    )


@app.post("/masterlist/published/publish", tags=["masterlist"])
def publish_masterlist_version(body: PublishMasterListRequest) -> dict[str, Any]:
    """Publish a new MasterList XLSX artifact applying ONLY approved proposals."""
    try:
        database = _local_upload_database()
        settings = get_settings()
        built_rows = (
            build_and_evaluate_cpu_list(database, user_agent=settings.catalog_user_agent).get("built_rows")
            if body.category == "CPU"
            else None
        )
        return publish_approved_version(
            database,
            settings.masterlist_artifact_dir,
            reviewer_id=body.reviewer_id,
            confirm=body.confirm,
            run_id=body.run_id,
            built_rows=built_rows,
            category=body.category,
        )
    except MasterListVersionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except HTTPException:
        raise
    except (PyMongoError, ValueError, OSError) as exc:
        logger.error("Could not publish MasterList version (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MasterList version could not be published.",
        ) from exc


@app.get("/masterlist/jobs", tags=["masterlist"])
def get_masterlist_jobs(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """Return scheduled/manual discovery job history and scheduler status."""
    try:
        database = _local_upload_database()
        settings = get_settings()
        jobs, total = list_job_runs(database, limit=limit, offset=offset)
        return {
            "scheduler": scheduler_status(settings),
            "total": total,
            "limit": limit,
            "offset": offset,
            "jobs": jobs,
        }
    except HTTPException:
        raise
    except (PyMongoError, ValueError) as exc:
        logger.error("Could not list discovery jobs (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Discovery jobs are unavailable.",
        ) from exc


@app.get("/masterlist/jobs/{job_id}", tags=["masterlist"])
def get_masterlist_job_detail(job_id: str) -> dict[str, Any]:
    """Return a single scheduled/manual discovery job run."""
    try:
        database = _local_upload_database()
        job = get_job_run(database, job_id)
        if job is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Discovery job was not found.",
            )
        return job
    except HTTPException:
        raise
    except (PyMongoError, ValueError) as exc:
        logger.error("Could not load discovery job (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Discovery job is unavailable.",
        ) from exc


@app.post("/masterlist/jobs/run", tags=["masterlist"])
def trigger_masterlist_job(body: RunJobRequest | None = None) -> dict[str, Any]:
    """Manually execute one non-overlapping source-driven discovery job."""
    try:
        database = _local_upload_database()
        settings = get_settings()
        return run_discovery_job(
            database,
            settings,
            trigger="manual",
            target=body.target if body else "amd_cpu",
            refresh=bool(body.refresh) if body else False,
            max_instances=body.max_instances if body else None,
        )
    except JobAlreadyRunningError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except HTTPException:
        raise
    except (PyMongoError, ValueError, OSError) as exc:
        logger.error("Manual discovery job failed (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Manual discovery job could not be completed.",
        ) from exc


@app.get("/masterlist/catalog/runs/{run_id}/download", tags=["masterlist"])
def download_masterlist_catalog_report(run_id: str) -> Response:
    """Read-only: the stored XLSX report for a run, with its sha256."""
    try:
        database = _local_upload_database()
        content, digest = read_catalog_report_download(database, run_id)
        filename = f"catalog_change_report_{run_id}.xlsx"
        return Response(
            content=content,
            media_type=(
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "X-Report-SHA256": digest,
            },
        )
    except CatalogRunError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=exc.detail,
        ) from exc
    except HTTPException:
        raise
    except (PyMongoError, ValueError) as exc:
        logger.error(
            "Could not read catalog report download (%s)",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Catalog report download is unavailable.",
        ) from exc


@app.get("/masterlist/registry/summary", tags=["masterlist"])
def get_masterlist_registry_summary(
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """Read-only: source registry totals, breakdowns, and source rows."""
    try:
        database = _local_upload_database()
        registry = database[SOURCE_REGISTRY_COLLECTION]
        summary = summarize_registry_documents(list(registry.find({})))
        sources = [
            {
                key: value
                for key, value in document.items()
                if key not in {"_id", "registry_id"}
            }
            for document in registry.find({})
            .sort(
                [
                    ("domain", 1),
                    ("kind", 1),
                    ("url", 1),
                    ("list_type", 1),
                ]
            )
            .skip(offset)
            .limit(limit)
        ]
        summary["sources"] = sources
        summary["sources_limit"] = limit
        summary["sources_offset"] = offset
        return summary
    except HTTPException:
        raise
    except (PyMongoError, ValueError) as exc:
        logger.error(
            "Could not summarize source registry (%s)",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Source registry summary is unavailable.",
        ) from exc


@app.post(
    "/masterlist/discovery/upload",
    status_code=status.HTTP_201_CREATED,
    tags=["masterlist"],
)
async def upload_masterlist_discovery(
    file: UploadFile = File(...),
    category: str | None = Form(default=None),
    field_name: str | None = Form(default=None),
) -> JSONResponse:
    filename = safe_upload_filename(file.filename)
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    await file.close()
    parsed = parse_discovery_upload(
        filename,
        content,
        category=category,
        field_name=field_name,
    )
    if parsed.validation_errors:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "message": "Analyst export validation failed.",
                "validation_errors": parsed.validation_errors,
            },
        )
    try:
        database = _local_upload_database()
        ensure_discovery_indexes(database)
        job = build_discovery_job(
            parsed,
            get_settings(),
            filename=filename,
            content_hash=sha256(content).hexdigest(),
        )
        database[DISCOVERY_JOB_COLLECTION].insert_one(job)
    except DiscoveryError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=exc.detail,
        ) from exc
    except (PyMongoError, InvalidDocument, ValueError, OSError) as exc:
        logger.error(
            "MasterList discovery upload failed (%s)",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MasterList discovery is unavailable.",
        ) from exc
    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=jsonable_encoder(public_discovery(job)),
    )


@app.get("/masterlist/discovery/{discovery_id}", tags=["masterlist"])
def get_masterlist_discovery(discovery_id: str) -> dict[str, Any]:
    try:
        job = _local_upload_database()[DISCOVERY_JOB_COLLECTION].find_one(
            {"discovery_id": discovery_id}
        )
    except (PyMongoError, ValueError) as exc:
        logger.error(
            "Could not read MasterList discovery job (%s)",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MasterList discovery is unavailable.",
        ) from exc
    if not job:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="MasterList discovery job was not found.",
        )
    return public_discovery(job)


@app.get(
    "/masterlist/discovery/{discovery_id}/download",
    tags=["masterlist"],
)
def download_masterlist_discovery(discovery_id: str) -> Response:
    try:
        job = _local_upload_database()[DISCOVERY_JOB_COLLECTION].find_one(
            {"discovery_id": discovery_id}
        )
        if not job:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="MasterList discovery job was not found.",
            )
        if job.get("status") != "completed":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Discovery report is available only for completed jobs.",
            )
        content = build_discovery_report(job)
    except DiscoveryError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=exc.detail,
        ) from exc
    except HTTPException:
        raise
    except (PyMongoError, ValueError) as exc:
        logger.error(
            "MasterList discovery download failed (%s)",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MasterList discovery report is unavailable.",
        ) from exc
    return Response(
        content=content,
        media_type=(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        ),
        headers={
            "Content-Disposition": (
                f'attachment; filename="masterlist_discovery_{discovery_id}.xlsx"'
            ),
        },
    )
