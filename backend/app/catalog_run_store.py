"""Persisted catalog discovery runs and read-only run queries (Task 9B).

Runs are written once by the headless catalog report command and only read by
the API. Persistence is idempotent by ``run_id``: re-running identical content
never duplicates runs or findings, and never mutates uploaded entries,
snapshots, proposals, or exports.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pymongo import ASCENDING, DESCENDING
from pymongo.database import Database


CATALOG_RUNS_COLLECTION = "catalog_runs"
CATALOG_FINDINGS_COLLECTION = "catalog_findings"

_MAX_PAGE_SIZE = 200
_HIDDEN_RUN_FIELDS = {"_id", "report_xlsx", "report_stored"}


class CatalogRunError(Exception):
    """Read-only catalog run failure with an HTTP status hint."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def ensure_catalog_run_indexes(database: Database) -> None:
    runs = database[CATALOG_RUNS_COLLECTION]
    runs.create_index("run_id", unique=True)
    runs.create_index([("started_at", DESCENDING), ("run_id", DESCENDING)])
    findings = database[CATALOG_FINDINGS_COLLECTION]
    findings.create_index("run_id")
    findings.create_index(
        [("run_id", ASCENDING), ("finding_index", ASCENDING)],
        unique=True,
    )
    findings.create_index([("run_id", ASCENDING), ("category", ASCENDING)])


def persist_catalog_run(
    database: Database,
    *,
    run_id: str,
    started_at: datetime,
    finished_at: datetime,
    metrics: dict[str, Any],
    config: dict[str, Any],
    report_sha256: str,
    report_path: str,
    findings: list[dict[str, Any]],
    recall_gaps: list[dict[str, Any]],
    report_xlsx: bytes | None = None,
) -> dict[str, Any]:
    """Store one run and its findings; idempotent by ``run_id``."""
    if not run_id:
        raise ValueError("run_id is required")
    runs = database[CATALOG_RUNS_COLLECTION]
    if runs.find_one({"run_id": run_id}, {"run_id": 1}) is not None:
        return {"run_id": run_id, "inserted": False}
    run_document: dict[str, Any] = {
        "run_id": run_id,
        "started_at": started_at,
        "finished_at": finished_at,
        "metrics": dict(metrics),
        "config": dict(config),
        "report_sha256": report_sha256,
        "report_path": report_path,
        "report_stored": report_xlsx is not None,
        "recall_gaps": [dict(row) for row in recall_gaps],
        "created_at": datetime.now(timezone.utc),
    }
    if report_xlsx is not None:
        run_document["report_xlsx"] = report_xlsx
    runs.insert_one(run_document)
    findings_collection = database[CATALOG_FINDINGS_COLLECTION]
    for index, row in enumerate(findings):
        document = dict(row)
        document["run_id"] = run_id
        document["finding_index"] = index
        findings_collection.insert_one(document)
    return {"run_id": run_id, "inserted": True}


def _public_run(document: dict[str, Any]) -> dict[str, Any]:
    result = {
        key: value
        for key, value in document.items()
        if key not in _HIDDEN_RUN_FIELDS
    }
    if "report_xlsx" in document:
        result["report_available"] = document.get("report_xlsx") is not None
    else:
        result["report_available"] = bool(document.get("report_stored"))
    metrics = result.get("metrics")
    if not isinstance(metrics, dict):
        result["metrics"] = {}
    gaps = result.get("recall_gaps")
    if not isinstance(gaps, list):
        result["recall_gaps"] = []
    return result


def list_catalog_runs(
    database: Database,
    *,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    """List runs newest first (started_at, then run_id descending)."""
    runs = database[CATALOG_RUNS_COLLECTION]
    total = runs.count_documents({})
    cursor = (
        runs.find({}, {"report_xlsx": 0})
        .sort([("started_at", DESCENDING), ("run_id", DESCENDING)])
        .skip(max(offset, 0))
        .limit(max(1, min(limit, _MAX_PAGE_SIZE)))
    )
    return [_public_run(dict(document)) for document in cursor], total


def get_catalog_run(
    database: Database,
    run_id: str,
) -> dict[str, Any] | None:
    document = database[CATALOG_RUNS_COLLECTION].find_one(
        {"run_id": run_id},
    )
    if document is None:
        return None
    return _public_run(document)


def latest_catalog_run(database: Database) -> dict[str, Any] | None:
    runs, _total = list_catalog_runs(database, limit=1, offset=0)
    return runs[0] if runs else None


def list_catalog_findings(
    database: Database,
    run_id: str,
    *,
    category: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[dict[str, Any]], int]:
    query: dict[str, Any] = {"run_id": run_id}
    if category:
        query["category"] = category
    findings = database[CATALOG_FINDINGS_COLLECTION]
    total = findings.count_documents(query)
    offset = (max(page, 1) - 1) * max(1, min(page_size, _MAX_PAGE_SIZE))
    cursor = (
        findings.find(query)
        .sort([("finding_index", ASCENDING)])
        .skip(offset)
        .limit(max(1, min(page_size, _MAX_PAGE_SIZE)))
    )
    rows = []
    for document in cursor:
        row = dict(document)
        row.pop("_id", None)
        row.pop("finding_index", None)
        rows.append(row)
    return rows, total


def list_catalog_recall_gaps(
    database: Database,
    run_id: str,
) -> list[dict[str, Any]]:
    document = database[CATALOG_RUNS_COLLECTION].find_one(
        {"run_id": run_id},
        {"recall_gaps": 1},
    )
    if document is None:
        raise CatalogRunError(404, "Catalog run was not found.")
    gaps = document.get("recall_gaps")
    return [dict(row) for row in gaps] if isinstance(gaps, list) else []


def read_catalog_report_download(
    database: Database,
    run_id: str,
) -> tuple[bytes, str]:
    """Return the stored XLSX bytes and its SHA-256 for a run."""
    document = database[CATALOG_RUNS_COLLECTION].find_one({"run_id": run_id})
    if document is None:
        raise CatalogRunError(404, "Catalog run was not found.")
    report_xlsx = document.get("report_xlsx")
    if not isinstance(report_xlsx, (bytes, bytearray)):
        raise CatalogRunError(
            404,
            "No XLSX report is stored for this run.",
        )
    return bytes(report_xlsx), str(document.get("report_sha256") or "")


__all__ = [
    "CATALOG_FINDINGS_COLLECTION",
    "CATALOG_RUNS_COLLECTION",
    "CatalogRunError",
    "ensure_catalog_run_indexes",
    "get_catalog_run",
    "latest_catalog_run",
    "list_catalog_findings",
    "list_catalog_recall_gaps",
    "list_catalog_runs",
    "persist_catalog_run",
    "read_catalog_report_download",
]
