from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
from typing import Any
from uuid import uuid4

from bson.errors import InvalidDocument
from pymongo import ASCENDING, DESCENDING
from pymongo.database import Database
from pymongo.errors import PyMongoError

from .config import Settings
from .source_fetching import (
    PARSER_VERSION,
    OfficialSourceFetcher,
    SourceFetchError,
    validate_source_url,
)


SOURCE_COLLECTION = "sources"
SNAPSHOT_COLLECTION = "snapshots"
FETCH_JOB_COLLECTION = "fetch_jobs"
MAX_SOURCES_PER_BATCH = 100


def ensure_source_indexes(database: Database) -> None:
    database[SOURCE_COLLECTION].create_index("canonical_url", unique=True)
    database[SNAPSHOT_COLLECTION].create_index("snapshot_id", unique=True)
    database[SNAPSHOT_COLLECTION].create_index(
        [("canonical_url", ASCENDING), ("fetched_at", DESCENDING)]
    )
    database[FETCH_JOB_COLLECTION].create_index("job_id", unique=True)
    database[FETCH_JOB_COLLECTION].create_index(
        [("batch_id", ASCENDING), ("created_at", DESCENDING)]
    )


def collect_batch_sources(
    entries: list[dict[str, Any]],
    settings: Settings,
) -> tuple[list[dict[str, str | None]], dict[str, int]]:
    sources: dict[str, dict[str, str | None]] = {}
    validation_errors: dict[str, int] = {}
    rejected_values: set[str] = set()
    for entry in entries:
        raw_url = entry.get("source_url")
        if not isinstance(raw_url, str) or not raw_url.strip():
            continue
        try:
            validated = validate_source_url(
                raw_url,
                settings.official_source_domains,
            )
        except SourceFetchError as exc:
            fingerprint = sha256(raw_url.strip().encode("utf-8")).hexdigest()
            if fingerprint not in rejected_values:
                rejected_values.add(fingerprint)
                validation_errors[exc.category] = (
                    validation_errors.get(exc.category, 0) + 1
                )
            continue
        existing = sources.get(validated.canonical_url)
        if existing is None:
            sources[validated.canonical_url] = {
                "canonical_url": validated.canonical_url,
                "domain": validated.domain,
                "list_type": entry.get("list_type") if isinstance(entry.get("list_type"), str) else None,
                "product_key": entry.get("product_key") if isinstance(entry.get("product_key"), str) else None,
            }
    if len(sources) > MAX_SOURCES_PER_BATCH:
        overflow = len(sources) - MAX_SOURCES_PER_BATCH
        validation_errors["source_limit_exceeded"] = overflow
        sources = dict(list(sources.items())[:MAX_SOURCES_PER_BATCH])
    return list(sources.values()), validation_errors


def _record_result(
    jobs: Any,
    job_id: str,
    *,
    counter: str,
    result: dict[str, Any],
    error_category: str | None = None,
) -> None:
    update: dict[str, Any] = {
        "$inc": {counter: 1},
        "$push": {"results": result},
    }
    if error_category:
        update["$inc"][f"error_summary.{error_category}"] = 1
    jobs.update_one({"job_id": job_id}, update)


def create_fetch_job(
    database: Database,
    batch_id: str,
    sources: list[dict[str, str | None]],
    validation_errors: dict[str, int],
    refresh: bool,
) -> str:
    job_id = str(uuid4())
    database[FETCH_JOB_COLLECTION].insert_one(
        {
            "_id": job_id,
            "job_id": job_id,
            "batch_id": batch_id,
            "status": "queued",
            "total_sources": len(sources) + sum(validation_errors.values()),
            "completed": 0,
            "failed": sum(validation_errors.values()),
            "cached": 0,
            "error_summary": dict(validation_errors),
            "results": [],
            "refresh": refresh,
            "created_at": datetime.now(timezone.utc),
        }
    )
    return job_id


def run_source_fetch_job(
    database: Database,
    job_id: str,
    sources: list[dict[str, str | None]],
    settings: Settings,
    refresh: bool,
    fetcher: OfficialSourceFetcher | None = None,
) -> None:
    jobs = database[FETCH_JOB_COLLECTION]
    snapshots = database[SNAPSHOT_COLLECTION]
    registry = database[SOURCE_COLLECTION]
    now = datetime.now(timezone.utc)
    jobs.update_one(
        {"job_id": job_id},
        {
            "$set": {
                "status": "processing",
                "started_at": now,
            }
        },
    )
    fetcher = fetcher or OfficialSourceFetcher(
        configured_domains=settings.official_source_domains,
        timeout_seconds=settings.source_fetch_timeout_seconds,
        max_bytes=settings.source_fetch_max_bytes,
        retry_attempts=settings.source_fetch_retry_attempts,
        rate_limit_seconds=settings.source_fetch_rate_limit_seconds,
        user_agent=settings.source_fetch_user_agent,
    )

    try:
        for source_data in sources:
            canonical_url = source_data["canonical_url"]
            source_id = str(uuid4())
            created_at = datetime.now(timezone.utc)
            registry.update_one(
                {"canonical_url": canonical_url},
                {
                    "$setOnInsert": {
                        "source_id": source_id,
                        "canonical_url": canonical_url,
                        "domain": source_data["domain"],
                        "list_type": source_data["list_type"],
                        "product_key": source_data["product_key"],
                        "active": True,
                        "created_at": created_at,
                        "last_fetched_at": None,
                    }
                },
                upsert=True,
            )
            source = registry.find_one({"canonical_url": canonical_url})
            if not source or not source.get("active", True):
                category = "source_inactive"
                failed_source_id = source["source_id"] if source else source_id
                snapshots.insert_one(
                    _failure_snapshot(
                        failed_source_id,
                        canonical_url,
                        category,
                        None,
                    )
                )
                _record_result(
                    jobs,
                    job_id,
                    counter="failed",
                    error_category=category,
                    result={
                        "canonical_url": canonical_url,
                        "fetch_status": "failed",
                        "cached": False,
                        "error_category": category,
                    },
                )
                continue

            source_id = source["source_id"]
            cutoff = datetime.now(timezone.utc) - timedelta(
                seconds=settings.source_fetch_cache_ttl_seconds
            )
            cached = None
            if not refresh and settings.source_fetch_cache_ttl_seconds > 0:
                cached = (
                    snapshots.find(
                        {
                            "canonical_url": canonical_url,
                            "fetch_status": "success",
                            "fetched_at": {"$gte": cutoff},
                        }
                    )
                    .sort("fetched_at", -1)
                    .limit(1)
                )
                cached = next(iter(cached), None)
            if cached:
                _record_result(
                    jobs,
                    job_id,
                    counter="cached",
                    result={
                        "canonical_url": canonical_url,
                        "source_id": source_id,
                        "snapshot_id": cached["snapshot_id"],
                        "fetch_status": "success",
                        "cached": True,
                    },
                )
                continue

            try:
                validated, http_status, cleaned_text, final_url = fetcher.fetch(
                    canonical_url
                )
                fetched_at = datetime.now(timezone.utc)
                snapshot = {
                    "snapshot_id": str(uuid4()),
                    "source_id": source_id,
                    "canonical_url": validated.canonical_url,
                    "final_url": final_url,
                    "fetched_at": fetched_at,
                    "http_status": http_status,
                    "content_hash": sha256(cleaned_text.encode("utf-8")).hexdigest(),
                    "cleaned_page_text": cleaned_text,
                    "fetch_status": "success",
                    "error_category": None,
                    "parser_version": PARSER_VERSION,
                    "cached": False,
                }
                snapshots.insert_one(snapshot)
                registry.update_one(
                    {"source_id": source_id},
                    {"$set": {"last_fetched_at": fetched_at}},
                )
                _record_result(
                    jobs,
                    job_id,
                    counter="completed",
                    result={
                        "canonical_url": canonical_url,
                        "source_id": source_id,
                        "snapshot_id": snapshot["snapshot_id"],
                        "final_url": final_url,
                        "fetch_status": "success",
                        "cached": False,
                    },
                )
            except SourceFetchError as exc:
                fetched_at = datetime.now(timezone.utc)
                snapshot = _failure_snapshot(
                    source_id,
                    canonical_url,
                    exc.category,
                    exc.http_status,
                    fetched_at,
                )
                snapshots.insert_one(snapshot)
                registry.update_one(
                    {"source_id": source_id},
                    {"$set": {"last_fetched_at": fetched_at}},
                )
                _record_result(
                    jobs,
                    job_id,
                    counter="failed",
                    error_category=exc.category,
                    result={
                        "canonical_url": canonical_url,
                        "final_url": None,
                        "source_id": source_id,
                        "snapshot_id": snapshot["snapshot_id"],
                        "fetch_status": "failed",
                        "cached": False,
                        "error_category": exc.category,
                    },
                )
        jobs.update_one(
            {"job_id": job_id},
            {
                "$set": {
                    "status": "completed",
                    "completed_at": datetime.now(timezone.utc),
                }
            },
        )
    except (PyMongoError, InvalidDocument, RuntimeError, ValueError) as exc:
        jobs.update_one(
            {"job_id": job_id},
            {
                "$set": {
                    "status": "failed",
                    "failure_reason": "job_processing_failed",
                    "completed_at": datetime.now(timezone.utc),
                },
                "$inc": {"error_summary.job_processing_failed": 1},
            },
        )
        raise RuntimeError(
            f"Fetch job {job_id} failed ({type(exc).__name__})"
        ) from exc


def _failure_snapshot(
    source_id: str,
    canonical_url: str,
    category: str,
    http_status: int | None,
    fetched_at: datetime | None = None,
) -> dict[str, Any]:
    return {
        "snapshot_id": str(uuid4()),
        "source_id": source_id,
        "canonical_url": canonical_url,
        "fetched_at": fetched_at or datetime.now(timezone.utc),
        "http_status": http_status,
        "content_hash": sha256(b"").hexdigest(),
        "cleaned_page_text": "",
        "fetch_status": "failed",
        "error_category": category,
        "parser_version": PARSER_VERSION,
        "cached": False,
    }


__all__ = [
    "FETCH_JOB_COLLECTION",
    "MAX_SOURCES_PER_BATCH",
    "SNAPSHOT_COLLECTION",
    "SOURCE_COLLECTION",
    "collect_batch_sources",
    "create_fetch_job",
    "ensure_source_indexes",
    "run_source_fetch_job",
]
