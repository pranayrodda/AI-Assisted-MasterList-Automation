"""Tests for scheduled discovery job, URL dedup, overlap guard, and XLSX versions."""

from __future__ import annotations

import threading
import xml.etree.ElementTree as _stdlib_etree
from copy import deepcopy
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest

from backend.app.catalog_proposals import (
    ACTION_APPROVE,
    STATUS_APPROVED,
    generate_proposals_for_run,
    list_catalog_proposals,
    record_catalog_proposal_decision,
)
from backend.app.config import Settings
from backend.app.masterlist_upload_store import UPLOAD_ENTRIES_COLLECTION
from backend.app.masterlist_versions import (
    MasterListVersionError,
    generate_draft_xlsx,
    get_current_masterlist_view,
    list_published_versions,
    publish_approved_version,
    read_published_version_bytes,
)
from backend.app.scheduled_job import (
    JOB_RUNS_COLLECTION,
    JOB_STATUS_COMPLETED,
    JOB_STATUS_COMPLETED_WITH_ERRORS,
    JobAlreadyRunningError,
    deduplicate_urls,
    next_scheduled_run,
    run_discovery_job,
)
from backend.app.source_fetch_service import SNAPSHOT_COLLECTION
from backend.app.source_fetching import FetchedPage, SourceFetchError, ValidatedSource


def _load_wb(raw: bytes):
    namespace_map = dict(getattr(_stdlib_etree, "_namespace_map", {}))
    try:
        from openpyxl import load_workbook
    finally:
        if hasattr(_stdlib_etree, "_namespace_map"):
            _stdlib_etree._namespace_map.clear()
            _stdlib_etree._namespace_map.update(namespace_map)
    return load_workbook(BytesIO(raw))


class _FakeCursor:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = list(rows)

    def sort(self, keys: list[tuple[str, int]]) -> "_FakeCursor":
        for field, direction in reversed(keys):
            reverse = direction < 0
            self._rows.sort(
                key=lambda doc: (
                    doc.get(field) is None,
                    str(doc.get(field, "")).casefold()
                    if isinstance(doc.get(field), str)
                    else (doc.get(field) or 0),
                ),
                reverse=reverse,
            )
        return self

    def skip(self, count: int) -> "_FakeCursor":
        self._rows = self._rows[count:]
        return self

    def limit(self, count: int) -> "_FakeCursor":
        self._rows = self._rows[:count]
        return self

    def __iter__(self):
        return iter(deepcopy(self._rows))


class _FakeUpdateResult:
    def __init__(self, matched_count: int) -> None:
        self.matched_count = matched_count


def _matches(doc: dict[str, Any], query: dict[str, Any]) -> bool:
    for key, expected in query.items():
        actual = doc.get(key)
        if isinstance(expected, dict):
            if "$in" in expected and actual not in expected["$in"]:
                return False
            if "$exists" in expected and (key in doc) != bool(expected["$exists"]):
                return False
        elif actual != expected:
            return False
    return True


def _project(doc: dict[str, Any], projection: dict[str, Any] | None) -> dict[str, Any]:
    out = deepcopy(doc)
    if not projection:
        return out
    if projection.get("_id") == 0:
        out.pop("_id", None)
    include_keys = {k for k, v in projection.items() if v == 1}
    if include_keys:
        out = {k: v for k, v in out.items() if k in include_keys}
    return out


class _FakeCollection:
    def __init__(self) -> None:
        self.docs: list[dict[str, Any]] = []

    def create_index(self, *args: Any, **kwargs: Any) -> None:
        return None

    def insert_one(self, doc: dict[str, Any]) -> None:
        self.docs.append(deepcopy(doc))

    def find_one(
        self,
        query: dict[str, Any],
        projection: dict[str, Any] | None = None,
        sort: list[tuple[str, int]] | None = None,
    ) -> dict[str, Any] | None:
        matches = [d for d in self.docs if _matches(d, query)]
        if not matches:
            return None
        if sort:
            matches = list(_FakeCursor(matches).sort(sort))
        return _project(matches[0], projection)

    def find(
        self,
        query: dict[str, Any] | None = None,
        projection: dict[str, Any] | None = None,
    ) -> _FakeCursor:
        return _FakeCursor(
            [_project(d, projection) for d in self.docs if _matches(d, query or {})]
        )

    def count_documents(self, query: dict[str, Any]) -> int:
        return sum(1 for d in self.docs if _matches(d, query))

    def update_one(self, query: dict[str, Any], update: dict[str, Any], upsert: bool = False) -> _FakeUpdateResult:
        for doc in self.docs:
            if _matches(doc, query):
                for key, value in (update.get("$set") or {}).items():
                    doc[key] = deepcopy(value)
                return _FakeUpdateResult(1)
        if upsert:
            new_doc = dict(query)
            new_doc.update(deepcopy(update.get("$setOnInsert") or {}))
            new_doc.update(deepcopy(update.get("$set") or {}))
            self.docs.append(new_doc)
            return _FakeUpdateResult(1)
        return _FakeUpdateResult(0)


class _FakeDatabase:
    def __init__(self) -> None:
        self._cols: dict[str, _FakeCollection] = {}

    def __getitem__(self, name: str) -> _FakeCollection:
        return self._cols.setdefault(name, _FakeCollection())


_CATALOG_URL = "https://www.amd.com/en/products/processors/server/epyc/7002-series.html"
_PRODUCT_7642 = "https://www.amd.com/en/products/processors/server/epyc/7002-series/amd-epyc-7642.html"
_PRODUCT_NEW = "https://www.amd.com/en/products/processors/server/epyc/7002-series/amd-epyc-7999p.html"


class _FakeFetcher:
    def __init__(self, fail_urls: set[str] | None = None) -> None:
        self.fail_urls = fail_urls or set()
        self.calls: list[str] = []

    def fetch_page(self, url: str) -> FetchedPage:
        self.calls.append(url)
        if url in self.fail_urls:
            raise SourceFetchError("http_403", 403)
        if url == _CATALOG_URL:
            html = (
                f'<a href="{_PRODUCT_7642}">AMD EPYC 7642</a>'
                f'<a href="{_PRODUCT_NEW}">AMD EPYC 7999P</a>'
            )
            text = "AMD EPYC 7002 Series Catalog"
        elif url == _PRODUCT_7642:
            html = "<html><body><h1>AMD EPYC 7642</h1></body></html>"
            text = "Name\nAMD EPYC 7642\n# of CPU Cores\n48\n# of Threads\n96\nL3 Cache\n256 MB\n"
        else:
            html = "<html><body><h1>AMD EPYC 7999P</h1></body></html>"
            text = "Name\nAMD EPYC 7999P\n# of CPU Cores\n64\n# of Threads\n128\nL3 Cache\n256 MB\n"
        source = ValidatedSource(canonical_url=url, domain="amd.com", hostname="www.amd.com")
        return FetchedPage(
            source=source,
            final_url=url,
            http_status=200,
            raw_html=html,
            cleaned_text=text,
        )


def _seed_reference(db: _FakeDatabase) -> None:
    db[UPLOAD_ENTRIES_COLLECTION].insert_one(
        {
            "batch_id": "b-1",
            "list_type": "CPU",
            "row_number": 1,
            "product_key": "7642",
            "source_url": _PRODUCT_7642,
            "original_fields": {
                "CPUModel": "7642",
                "Model": "AMD EPYC 7642",
                "CPUManufacturer": "AMD",
                "No.ofCores": "48",
                "L3Cache": "192 MB",
                "Family": "Rome",
                "Source URL": _PRODUCT_7642,
            },
        }
    )
    # Absent from latest catalog fetch: MUST NOT be deleted!
    db[UPLOAD_ENTRIES_COLLECTION].insert_one(
        {
            "batch_id": "b-1",
            "list_type": "CPU",
            "row_number": 2,
            "product_key": "7551",
            "source_url": "https://www.amd.com/en/products/processors/server/epyc/7001-series/amd-epyc-7551.html",
            "original_fields": {
                "CPUModel": "7551",
                "Model": "AMD EPYC 7551",
                "CPUManufacturer": "AMD",
                "No.ofCores": "32",
                "Source URL": "https://www.amd.com/en/products/processors/server/epyc/7001-series/amd-epyc-7551.html",
            },
        }
    )


def test_deduplicate_urls_and_next_scheduled_run() -> None:
    unique, dups = deduplicate_urls(
        [
            "https://www.amd.com/en/epyc/7002-series.html",
            "https://www.amd.com/en/epyc/7002-series.html?foo=1#bar",
            "https://www.amd.com/en/epyc/7003-series.html/",
        ]
    )
    assert len(unique) == 2
    assert dups == 1

    before = datetime(2026, 12, 28, 1, 30, tzinfo=timezone.utc)
    nxt_same_day = next_scheduled_run(hour=2, minute=0, tz_name="UTC", now=before)
    assert nxt_same_day.day == 28 and nxt_same_day.hour == 2

    after = datetime(2026, 12, 28, 2, 15, tzinfo=timezone.utc)
    nxt_next_day = next_scheduled_run(hour=2, minute=0, tz_name="UTC", now=after)
    assert nxt_next_day.day == 29 and nxt_next_day.hour == 2


def test_scheduled_job_overlap_guard() -> None:
    db = _FakeDatabase()
    settings = Settings(masterlist_artifact_dir=str(Path(".") / "tmp_unused"))
    busy_lock = threading.Lock()
    busy_lock.acquire()
    try:
        with pytest.raises(JobAlreadyRunningError):
            run_discovery_job(db, settings, lock=busy_lock)
    finally:
        busy_lock.release()


def test_job_execution_failure_handling_draft_and_approved_only_publish(tmp_path: Path) -> None:
    db = _FakeDatabase()
    _seed_reference(db)
    artifact_dir = tmp_path / "artifacts"
    settings = Settings(
        masterlist_artifact_dir=str(artifact_dir),
        scheduler_enabled=False,
    )
    fetcher = _FakeFetcher()

    job = run_discovery_job(
        db,
        settings,
        trigger="scheduled",
        refresh=True,
        fetcher=fetcher,
        catalog_urls=[_CATALOG_URL, _CATALOG_URL + "?dup=1"],
    )
    assert job["status"] == JOB_STATUS_COMPLETED
    assert job["urls_total"] == 2
    assert job["urls_deduplicated"] == 1
    assert job["urls_skipped_duplicate"] == 1
    assert job["products_discovered"] == 2
    assert job["changed_proposals"] == 1
    assert job["new_proposals"] == 1
    assert job["draft_filename"] is not None
    assert (artifact_dir / "drafts" / job["draft_filename"]).exists()
    assert list_published_versions(artifact_dir) == []  # Never auto-published!

    # Publish without explicit confirm=True must fail
    with pytest.raises(MasterListVersionError) as exc:
        publish_approved_version(db, artifact_dir, reviewer_id="sme-1", confirm=False)
    assert exc.value.status_code == 422

    # Approve ONLY the update (7642 L3Cache -> 256 MB); leave 7999P pending
    proposals, total = list_catalog_proposals(db, run_id=job["run_id"])
    assert total == 2
    upd = next(p for p in proposals if p["proposal_type"] == "update")
    record_catalog_proposal_decision(
        db,
        proposal_id=upd["proposal_id"],
        action=ACTION_APPROVE,
        reviewer_id="sme-alice",
        request_id="req-pub-1",
        expected_version=1,
    )

    v1 = publish_approved_version(
        db,
        artifact_dir,
        reviewer_id="sme-alice",
        confirm=True,
        run_id=job["run_id"],
    )
    assert v1["version"] == 1
    assert v1["applied_count"] == 1
    assert v1["pending_ignored"] == 1
    assert v1["record_count"] == 2  # 7551 retained, 7999P NOT added

    v1_bytes, _meta = read_published_version_bytes(artifact_dir, 1)
    wb = _load_wb(v1_bytes)
    assert "Version Info" in wb.sheetnames
    assert "MasterList" in wb.sheetnames
    assert "Changelog" in wb.sheetnames
    rows = list(wb["MasterList"].iter_rows(values_only=True))
    headers = list(rows[0])
    sku_idx = headers.index("CPUModel")
    l3_idx = headers.index("L3Cache")
    fam_idx = headers.index("Family")
    by_sku = {r[sku_idx]: r for r in rows[1:]}
    assert by_sku["7642"][l3_idx] == "256 MB"
    assert by_sku["7642"][fam_idx] == "Rome"  # Preserved missing-on-page value!
    assert "7551" in by_sku  # Absent product NOT deleted!
    assert "7999P" not in by_sku  # Unapproved add excluded!

    # Now approve 7999P and publish v2; v1 artifact remains intact and unchanged!
    add_prop = next(p for p in proposals if p["proposal_type"] == "add")
    record_catalog_proposal_decision(
        db,
        proposal_id=add_prop["proposal_id"],
        action=ACTION_APPROVE,
        reviewer_id="sme-alice",
        request_id="req-pub-2",
        expected_version=1,
    )
    v2 = publish_approved_version(
        db,
        artifact_dir,
        reviewer_id="sme-alice",
        confirm=True,
        run_id=job["run_id"],
    )
    assert v2["version"] == 2
    assert v2["record_count"] == 3
    v1_bytes_after, _ = read_published_version_bytes(artifact_dir, 1)
    assert v1_bytes_after == v1_bytes  # Immutable v1 preserved!
    view = get_current_masterlist_view(db, artifact_dir)
    assert view["version"] == 2
    assert len(view["previous_versions"]) == 1

    # Source failure recorded cleanly without infinite retry
    fail_fetcher = _FakeFetcher(fail_urls={_PRODUCT_NEW})
    job2 = run_discovery_job(
        db,
        settings,
        trigger="manual",
        refresh=True,
        fetcher=fail_fetcher,
        catalog_urls=[_CATALOG_URL],
    )
    assert job2["status"] == JOB_STATUS_COMPLETED_WITH_ERRORS
    assert job2["sources_failed"] == 1
    assert len(job2["errors"]) == 1
    assert fail_fetcher.calls.count(_PRODUCT_NEW) == 1  # No infinite retry!
