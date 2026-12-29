"""Single configurable daily scheduled discovery job (no overlap, no auto-publish).

Reuses the existing official source registry, AMD EPYC catalog discovery,
fetcher (with robots.txt, rate limits, honest CATALOG_USER_AGENT, and bounded
retries), comparison, run persistence, proposal generation, CPU list builder,
and draft MasterList XLSX generation.

Never writes to production databases, never auto-publishes, never retries
failed URLs indefinitely, and never triggers live fetches during tests.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any, Callable
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pymongo import DESCENDING
from pymongo.database import Database

from .aws_ec2_adapter import (
    AwsEc2Adapter,
    CATEGORY_INSTANCE_TYPE,
    default_aws_ec2_csv_url,
)
from .catalog_comparison import (
    compare_catalog_products,
    load_amd_cpu_reference_entries,
)
from .catalog_discovery import (
    collect_product_evidence,
    discover_catalogs,
    make_fetcher,
    parse_catalog_urls,
)
from .catalog_proposals import (
    generate_aws_proposals_for_run,
    generate_proposals_for_run,
)
from .catalog_report import write_catalog_report
from .catalog_run_store import ensure_catalog_run_indexes, persist_catalog_run
from .config import Settings
from .cpu_list_builder import build_and_evaluate_cpu_list
from .masterlist_versions import generate_draft_xlsx
from .source_fetching import OfficialSourceFetcher
from .source_registry import ensure_source_registry_indexes, seed_source_registry


logger = logging.getLogger(__name__)

JOB_RUNS_COLLECTION = "scheduled_job_runs"
JOB_STATUS_RUNNING = "running"
JOB_STATUS_COMPLETED = "completed"
JOB_STATUS_COMPLETED_WITH_ERRORS = "completed_with_errors"
JOB_STATUS_FAILED = "failed"
JOB_STATUS_SKIPPED = "skipped"

_RUN_LOCK = threading.Lock()


class JobAlreadyRunningError(Exception):
    """Raised when a manual or scheduled trigger overlaps an active run."""


def ensure_job_indexes(database: Database) -> None:
    col = database[JOB_RUNS_COLLECTION]
    col.create_index("job_id", unique=True)
    col.create_index([("started_at", DESCENDING)])


def resolve_timezone(name: str | None) -> tuple[tzinfo, str]:
    cleaned = (name or "").strip()
    if cleaned.upper() in {"UTC", "Z", "GMT"}:
        return timezone.utc, "UTC"
    if cleaned:
        try:
            return ZoneInfo(cleaned), cleaned
        except (ZoneInfoNotFoundError, ValueError):
            logger.warning("Unknown timezone %r; falling back to system local timezone.", cleaned)
    local_tz = datetime.now().astimezone().tzinfo or timezone.utc
    return local_tz, str(local_tz)


def next_scheduled_run(
    *,
    hour: int = 2,
    minute: int = 0,
    tz_name: str = "",
    now: datetime | None = None,
) -> datetime:
    """Compute the next daily run timestamp in the configured timezone."""
    tz, _label = resolve_timezone(tz_name)
    current = (now or datetime.now(tz)).astimezone(tz)
    candidate = current.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= current:
        candidate += timedelta(days=1)
    return candidate


def deduplicate_urls(urls: list[str]) -> tuple[list[str], int]:
    """Canonicalize and deduplicate URLs preserving first-seen order."""
    unique: list[str] = []
    seen: set[str] = set()
    duplicates = 0
    for raw in urls:
        cleaned = (raw or "").strip().split("#", 1)[0].split("?", 1)[0].rstrip("/")
        if not cleaned:
            continue
        key = cleaned.casefold()
        if key in seen:
            duplicates += 1
            continue
        seen.add(key)
        unique.append(cleaned)
    return unique, duplicates


def is_job_running() -> bool:
    return _RUN_LOCK.locked()


TARGET_AMD_CPU = "amd_cpu"
TARGET_AWS_INSTANCE_TYPE = "aws_instancetype"
SUPPORTED_TARGETS = (TARGET_AMD_CPU, TARGET_AWS_INSTANCE_TYPE)


def run_discovery_job(
    database: Database,
    settings: Settings,
    *,
    trigger: str = "manual",
    target: str = TARGET_AMD_CPU,
    refresh: bool = False,
    fetcher: OfficialSourceFetcher | None = None,
    aws_adapter: AwsEc2Adapter | None = None,
    max_instances: int | None = None,
    catalog_urls: list[str] | None = None,
    report_path: str | None = None,
    lock: threading.Lock | None = None,
) -> dict[str, Any]:
    """Execute one bounded, non-overlapping source-driven discovery job.

    Supports ``target="amd_cpu"`` and ``target="aws_instancetype"``.
    Raises ``JobAlreadyRunningError`` if another run currently holds the lock.
    """
    if target not in SUPPORTED_TARGETS:
        raise ValueError(f"Unsupported discovery target: {target!r}")
    active_lock = lock or _RUN_LOCK
    if not active_lock.acquire(blocking=False):
        raise JobAlreadyRunningError("A discovery job is already running.")

    started_at = datetime.now(timezone.utc)
    job_id = f"job-{started_at.strftime('%Y%m%dT%H%M%SZ')}-{uuid4().hex[:8]}"
    ensure_job_indexes(database)

    if target == TARGET_AWS_INSTANCE_TYPE:
        aws_url = settings.aws_ec2_pricing_url or default_aws_ec2_csv_url(settings.aws_ec2_pricing_region)
        raw_urls = [aws_url]
    else:
        raw_urls = (
            list(catalog_urls)
            if catalog_urls is not None
            else parse_catalog_urls(settings.amd_epyc_catalog_urls)
        )
    unique_urls, duplicate_count = deduplicate_urls(raw_urls)

    job_doc: dict[str, Any] = {
        "job_id": job_id,
        "target": target,
        "category": CATEGORY_INSTANCE_TYPE if target == TARGET_AWS_INSTANCE_TYPE else "CPU",
        "trigger": trigger,
        "status": JOB_STATUS_RUNNING,
        "started_at": started_at,
        "finished_at": None,
        "refresh": bool(refresh),
        "user_agent": settings.catalog_user_agent,
        "urls_total": len(raw_urls),
        "urls_deduplicated": len(unique_urls),
        "urls_skipped_duplicate": duplicate_count,
        "sources_successful": 0,
        "sources_failed": 0,
        "sources_skipped": duplicate_count,
        "products_discovered": 0,
        "new_proposals": 0,
        "changed_proposals": 0,
        "unchanged_count": 0,
        "run_id": None,
        "draft_filename": None,
        "draft_sha256": None,
        "errors": [],
    }
    database[JOB_RUNS_COLLECTION].insert_one(dict(job_doc))

    try:
        if target == TARGET_AWS_INSTANCE_TYPE:
            adapter = aws_adapter or AwsEc2Adapter(settings)
            aws_result = adapter.run(
                database,
                source_url=unique_urls[0] if unique_urls else None,
                max_instances=max_instances,
            )
            ensure_catalog_run_indexes(database)
            persist_catalog_run(
                database,
                run_id=aws_result.run_id,
                started_at=started_at,
                finished_at=datetime.now(timezone.utc),
                metrics=aws_result.metrics,
                config={
                    "target": target,
                    "source_url": aws_result.source_url,
                    "max_instances": max_instances or settings.aws_ec2_max_instances,
                    "rows_scanned": aws_result.rows_scanned,
                    "user_agent": settings.catalog_user_agent,
                    "trigger": trigger,
                },
                report_sha256="",
                report_path="",
                findings=aws_result.findings,
                recall_gaps=aws_result.recall_gaps,
                report_xlsx=None,
            )
            proposal_summary = generate_aws_proposals_for_run(
                database,
                aws_result.run_id,
                aws_result.findings,
                dry_run=False,
            )
            draft_meta = generate_draft_xlsx(
                database,
                settings.masterlist_artifact_dir,
                job_id=job_id,
                run_id=aws_result.run_id,
                findings=aws_result.findings,
                built_rows=aws_result.instances,
                category=CATEGORY_INSTANCE_TYPE,
            )
            finished_at = datetime.now(timezone.utc)
            updates = {
                "status": JOB_STATUS_COMPLETED,
                "finished_at": finished_at,
                "sources_successful": 1,
                "sources_failed": 0,
                "sources_skipped": duplicate_count,
                "products_discovered": len(aws_result.instances),
                "new_proposals": int(proposal_summary.get("add_count") or 0),
                "changed_proposals": int(proposal_summary.get("update_count") or 0),
                "unchanged_count": int(aws_result.metrics.get("existing_verified") or 0),
                "run_id": aws_result.run_id,
                "draft_filename": draft_meta.get("filename"),
                "draft_sha256": draft_meta.get("sha256"),
                "errors": [],
            }
            database[JOB_RUNS_COLLECTION].update_one({"job_id": job_id}, {"$set": updates})
            job_doc.update(updates)
            return job_doc

        ensure_source_registry_indexes(database)
        seed_source_registry(database, settings)
        active_fetcher = fetcher or make_fetcher(settings)

        discovery = discover_catalogs(
            database,
            settings,
            unique_urls,
            fetcher=active_fetcher,
            refresh=refresh,
        )
        evidence = collect_product_evidence(
            database,
            settings,
            discovery.products,
            fetcher=active_fetcher,
            refresh=refresh,
        )
        reference_entries = load_amd_cpu_reference_entries(database)
        comparison = compare_catalog_products(
            evidence,
            reference_entries,
            catalog_failures=discovery.failures,
        )

        # Persist catalog run + findings (idempotent by run_id).
        report_bytes: bytes | None = None
        report_sha256 = ""
        target_report = report_path or str(
            f"{settings.masterlist_artifact_dir}/reports/catalog_change_report_{comparison.run_id}.xlsx"
        )
        written_path, report_sha256 = write_catalog_report(
            target_report,
            comparison.findings,
            dict(comparison.metrics),
            comparison.recall_gaps,
        )
        from pathlib import Path

        report_bytes = Path(written_path).read_bytes()
        ensure_catalog_run_indexes(database)
        persist_catalog_run(
            database,
            run_id=comparison.run_id,
            started_at=started_at,
            finished_at=datetime.now(timezone.utc),
            metrics=comparison.metrics,
            config={
                "catalog_urls": unique_urls,
                "refresh": bool(refresh),
                "user_agent": settings.catalog_user_agent,
                "trigger": trigger,
            },
            report_sha256=report_sha256,
            report_path=str(written_path),
            findings=comparison.findings,
            recall_gaps=comparison.recall_gaps,
            report_xlsx=report_bytes,
        )

        # Generate pending proposals (never auto-approved!).
        proposal_summary = generate_proposals_for_run(
            database,
            comparison.run_id,
            dry_run=False,
        )

        # Build CPU list rows from stored snapshots (no extra network calls).
        evaluation = build_and_evaluate_cpu_list(
            database,
            catalog_urls=unique_urls or None,
            user_agent=settings.catalog_user_agent,
        )

        # Generate draft MasterList XLSX artifact (never auto-published!).
        draft_meta = generate_draft_xlsx(
            database,
            settings.masterlist_artifact_dir,
            job_id=job_id,
            run_id=comparison.run_id,
            findings=comparison.findings,
            built_rows=evaluation.get("built_rows"),
        )

        failed_products = [e for e in evidence if e.error_reason]
        successful_sources = (len(unique_urls) - len(discovery.failures)) + (
            len(evidence) - len(failed_products)
        )
        failed_sources = len(discovery.failures) + len(failed_products)
        errors = [
            {"url": str(f.get("catalog_url") or ""), "error": str(f.get("error_category") or "")}
            for f in discovery.failures
        ] + [
            {"url": str(e.source_url or e.product.url), "error": str(e.error_reason or "")}
            for e in failed_products
        ]

        final_status = (
            JOB_STATUS_COMPLETED_WITH_ERRORS
            if errors
            else JOB_STATUS_COMPLETED
        )
        finished_at = datetime.now(timezone.utc)
        updates = {
            "status": final_status,
            "finished_at": finished_at,
            "sources_successful": max(successful_sources, 0),
            "sources_failed": failed_sources,
            "sources_skipped": duplicate_count,
            "products_discovered": len(discovery.products),
            "new_proposals": int(proposal_summary.get("add_count") or 0),
            "changed_proposals": int(proposal_summary.get("update_count") or 0),
            "unchanged_count": int(comparison.metrics.get("existing_verified") or 0),
            "run_id": comparison.run_id,
            "draft_filename": draft_meta.get("filename"),
            "draft_sha256": draft_meta.get("sha256"),
            "errors": errors,
        }
        database[JOB_RUNS_COLLECTION].update_one(
            {"job_id": job_id},
            {"$set": updates},
        )
        job_doc.update(updates)
        return job_doc
    except Exception as exc:  # noqa: BLE001 - record failure cleanly without crashing server
        finished_at = datetime.now(timezone.utc)
        err_entry = {"url": "", "error": f"{type(exc).__name__}: {exc}"}
        database[JOB_RUNS_COLLECTION].update_one(
            {"job_id": job_id},
            {
                "$set": {
                    "status": JOB_STATUS_FAILED,
                    "finished_at": finished_at,
                    "errors": [err_entry],
                }
            },
        )
        job_doc["status"] = JOB_STATUS_FAILED
        job_doc["finished_at"] = finished_at
        job_doc["errors"] = [err_entry]
        return job_doc
    finally:
        active_lock.release()


def list_job_runs(database: Database, *, limit: int = 50, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
    col = database[JOB_RUNS_COLLECTION]
    total = col.count_documents({})
    rows = [
        {k: v for k, v in doc.items() if k != "_id"}
        for doc in col.find({})
        .sort([("started_at", DESCENDING)])
        .skip(max(offset, 0))
        .limit(max(1, min(limit, 200)))
    ]
    return rows, total


def get_job_run(database: Database, job_id: str) -> dict[str, Any] | None:
    doc = database[JOB_RUNS_COLLECTION].find_one({"job_id": job_id})
    if doc is None:
        return None
    doc.pop("_id", None)
    return doc


def scheduler_status(settings: Settings) -> dict[str, Any]:
    _tz, tz_label = resolve_timezone(settings.scheduler_timezone)
    next_run = next_scheduled_run(
        hour=settings.scheduler_hour,
        minute=settings.scheduler_minute,
        tz_name=settings.scheduler_timezone,
    )
    return {
        "enabled": bool(settings.scheduler_enabled),
        "hour": settings.scheduler_hour,
        "minute": settings.scheduler_minute,
        "schedule": f"{settings.scheduler_hour:02d}:{settings.scheduler_minute:02d}",
        "timezone": tz_label,
        "next_run_at": next_run.isoformat(),
        "running": is_job_running(),
    }


class DailyDiscoveryScheduler:
    """Single daemon-thread daily scheduler with graceful shutdown."""

    def __init__(
        self,
        settings: Settings,
        job_runner: Callable[[], Any],
    ) -> None:
        self._settings = settings
        self._job_runner = job_runner
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if not self._settings.scheduler_enabled or self._thread is not None:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._loop,
            name="masterlist-daily-discovery",
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            target = next_scheduled_run(
                hour=self._settings.scheduler_hour,
                minute=self._settings.scheduler_minute,
                tz_name=self._settings.scheduler_timezone,
            )
            now = datetime.now(target.tzinfo)
            delay = max((target - now).total_seconds(), 1.0)
            if self._stop_event.wait(timeout=delay):
                break
            try:
                self._job_runner()
            except JobAlreadyRunningError:
                logger.info("Scheduled discovery skipped: previous run still active.")
            except Exception as exc:  # noqa: BLE001 - keep scheduler alive
                logger.error("Scheduled discovery failed (%s)", type(exc).__name__)


__all__ = [
    "DailyDiscoveryScheduler",
    "JOB_RUNS_COLLECTION",
    "JOB_STATUS_COMPLETED",
    "JOB_STATUS_COMPLETED_WITH_ERRORS",
    "JOB_STATUS_FAILED",
    "JOB_STATUS_RUNNING",
    "JOB_STATUS_SKIPPED",
    "JobAlreadyRunningError",
    "deduplicate_urls",
    "ensure_job_indexes",
    "get_job_run",
    "is_job_running",
    "list_job_runs",
    "next_scheduled_run",
    "resolve_timezone",
    "run_discovery_job",
    "scheduler_status",
]
