"""Unit tests for Task 9C catalog proposals, SME review, and versioned export."""

from __future__ import annotations

import xml.etree.ElementTree as _stdlib_etree
from copy import deepcopy
from io import BytesIO
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.catalog_proposals import (
    ACTION_APPROVE,
    ACTION_REJECT,
    ACTION_REQUEST_CHANGES,
    CATALOG_DECISIONS_COLLECTION,
    CATALOG_EXPORTS_COLLECTION,
    CATALOG_PROPOSALS_COLLECTION,
    CatalogProposalError,
    PROPOSAL_LABEL_ADD,
    STATUS_APPROVED,
    STATUS_PENDING,
    STATUS_REJECTED,
    export_approved_catalog_masterlist,
    generate_proposals_for_run,
    list_catalog_proposals,
    record_catalog_proposal_decision,
    render_versioned_export_xlsx,
)
from backend.app.catalog_run_store import (
    CATALOG_FINDINGS_COLLECTION,
    CATALOG_RUNS_COLLECTION,
)
from backend.app.main import app
from backend.app.masterlist_upload_store import UPLOAD_ENTRIES_COLLECTION
from backend.app.source_fetch_service import SNAPSHOT_COLLECTION


def _load_workbook_safe(raw: bytes):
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
        if isinstance(expected, dict) and "$in" in expected:
            if actual not in expected["$in"]:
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
        self.indexes: list[Any] = []

    def create_index(self, keys: Any, **kwargs: Any) -> None:
        self.indexes.append((keys, kwargs))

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

    def update_one(self, query: dict[str, Any], update: dict[str, Any]) -> _FakeUpdateResult:
        for doc in self.docs:
            if _matches(doc, query):
                for key, value in (update.get("$set") or {}).items():
                    doc[key] = deepcopy(value)
                return _FakeUpdateResult(1)
        return _FakeUpdateResult(0)


class _FakeDatabase:
    def __init__(self) -> None:
        self._cols: dict[str, _FakeCollection] = {}

    def __getitem__(self, name: str) -> _FakeCollection:
        return self._cols.setdefault(name, _FakeCollection())


def _seed_db() -> _FakeDatabase:
    db = _FakeDatabase()
    db[CATALOG_RUNS_COLLECTION].insert_one({"run_id": "run-1"})
    db[UPLOAD_ENTRIES_COLLECTION].insert_one(
        {
            "batch_id": "b-1",
            "list_type": "CPU",
            "row_number": 1,
            "product_key": "7642",
            "source_url": "https://www.amd.com/en/products/processors/server/epyc/amd-epyc-7642.html",
            "original_fields": {
                "CPUModel": "7642",
                "Model": "AMD EPYC 7642",
                "CPUManufacturer": "AMD",
                "L3Cache": "192 MB",
                "Source URL": "https://www.amd.com/en/products/processors/server/epyc/amd-epyc-7642.html",
            },
        }
    )
    db[SNAPSHOT_COLLECTION].insert_one(
        {
            "snapshot_id": "snap-1",
            "canonical_url": "https://www.amd.com/en/products/processors/server/epyc/amd-epyc-7642.html",
            "content_hash": "hash-7642",
            "fetch_status": "success",
            "cleaned_page_text": "AMD EPYC 7642\nL3 Cache\n256 MB\n",
        }
    )
    db[SNAPSHOT_COLLECTION].insert_one(
        {
            "snapshot_id": "snap-2",
            "canonical_url": "https://www.amd.com/en/products/processors/server/epyc/amd-epyc-4465p.html",
            "content_hash": "hash-4465p",
            "fetch_status": "success",
            "cleaned_page_text": "Name\nAMD EPYC™ 4465P\n# of CPU Cores\n12\n",
        }
    )
    db[CATALOG_FINDINGS_COLLECTION].insert_one(
        {
            "run_id": "run-1",
            "finding_index": 0,
            "category": "existing_verified",
            "list_type": "CPU",
            "model": "AMD EPYC 7642",
            "field": "core_count",
            "old_value": "48",
            "new_value": "48",
            "source_url": "https://www.amd.com/en/products/processors/server/epyc/amd-epyc-7642.html",
            "snapshot_hash": "hash-7642",
            "evidence_snippet": "# of CPU Cores\n48",
        }
    )
    db[CATALOG_FINDINGS_COLLECTION].insert_one(
        {
            "run_id": "run-1",
            "finding_index": 1,
            "category": "existing_changed",
            "list_type": "CPU",
            "model": "AMD EPYC 7642",
            "field": "l3_cache",
            "old_value": "192 MB",
            "new_value": "256 MB",
            "source_url": "https://www.amd.com/en/products/processors/server/epyc/amd-epyc-7642.html",
            "snapshot_hash": "hash-7642",
            "evidence_snippet": "L3 Cache\n256 MB",
        }
    )
    db[CATALOG_FINDINGS_COLLECTION].insert_one(
        {
            "run_id": "run-1",
            "finding_index": 2,
            "category": "new_product",
            "list_type": "CPU",
            "model": "AMD EPYC 4465P",
            "field": "processor_model",
            "old_value": "",
            "new_value": "AMD EPYC 4465P",
            "source_url": "https://www.amd.com/en/products/processors/server/epyc/amd-epyc-4465p.html",
            "snapshot_hash": "hash-4465p",
            "evidence_snippet": "AMD EPYC™ 4465P",
        }
    )
    return db


def test_dry_run_generates_zero_writes_and_labels_proposal_only() -> None:
    db = _seed_db()
    result = generate_proposals_for_run(db, "run-1", dry_run=True)
    assert result["total_candidates"] == 2
    assert result["update_count"] == 1
    assert result["add_count"] == 1
    assert result["created"] == 2
    assert db[CATALOG_PROPOSALS_COLLECTION].count_documents({}) == 0
    assert all(p["review_status"] == STATUS_PENDING for p in result["proposals"])
    assert all(p["requires_sme_approval"] is True for p in result["proposals"])
    add_prop = next(p for p in result["proposals"] if p["proposal_type"] == "add")
    assert add_prop["proposal_label"] == PROPOSAL_LABEL_ADD


def test_idempotent_by_run_model_field_and_rejects_fabricated_evidence() -> None:
    db = _seed_db()
    # Duplicate (run_id, model, field) with different value text must dedupe.
    db[CATALOG_FINDINGS_COLLECTION].insert_one(
        {
            "run_id": "run-1",
            "finding_index": 3,
            "category": "existing_changed",
            "list_type": "CPU",
            "model": "AMD EPYC 7642",
            "field": "l3_cache",
            "old_value": "192 MB",
            "new_value": "256 MB",
            "source_url": "https://www.amd.com/en/products/processors/server/epyc/amd-epyc-7642.html",
            "snapshot_hash": "hash-7642",
            "evidence_snippet": "L3 Cache\n256 MB",
        }
    )
    db[CATALOG_FINDINGS_COLLECTION].insert_one(
        {
            "run_id": "run-1",
            "finding_index": 4,
            "category": "existing_changed",
            "list_type": "CPU",
            "model": "AMD EPYC 7642",
            "field": "tdp",
            "old_value": "225W",
            "new_value": "999W",
            "source_url": "https://www.amd.com/en/products/processors/server/epyc/amd-epyc-7642.html",
            "snapshot_hash": "hash-7642",
            "evidence_snippet": "Default TDP\n999W",
        }
    )
    first = generate_proposals_for_run(db, "run-1")
    assert first["created"] == 2
    assert first["existing"] == 1
    assert len(first["skipped"]) == 1
    assert first["skipped"][0]["reason"] == "evidence_not_in_snapshot"

    second = generate_proposals_for_run(db, "run-1")
    assert second["created"] == 0
    assert second["existing"] == 3
    assert db[CATALOG_PROPOSALS_COLLECTION].count_documents({}) == 2


def test_review_workflow_versioned_deterministic_xlsx_and_stale_block() -> None:
    db = _seed_db()
    generate_proposals_for_run(db, "run-1")
    proposals, total = list_catalog_proposals(db, run_id="run-1")
    assert total == 2
    update_prop = next(p for p in proposals if p["proposal_type"] == "update")
    add_prop = next(p for p in proposals if p["proposal_type"] == "add")

    with pytest.raises(CatalogProposalError) as exc_info:
        record_catalog_proposal_decision(
            db,
            proposal_id=add_prop["proposal_id"],
            action=ACTION_REJECT,
            reviewer_id="sme-1",
            request_id="req-bad",
            expected_version=1,
            reason=None,
        )
    assert exc_info.value.status_code == 422

    dec1 = record_catalog_proposal_decision(
        db,
        proposal_id=update_prop["proposal_id"],
        action=ACTION_APPROVE,
        reviewer_id="sme-1",
        request_id="req-1",
        expected_version=1,
    )
    assert dec1["proposal"]["review_status"] == STATUS_APPROVED
    assert dec1["proposal"]["proposal_version"] == 2

    dec1_retry = record_catalog_proposal_decision(
        db,
        proposal_id=update_prop["proposal_id"],
        action=ACTION_APPROVE,
        reviewer_id="sme-1",
        request_id="req-1",
        expected_version=1,
    )
    assert dec1_retry["idempotent"] is True

    with pytest.raises(CatalogProposalError) as conflict:
        record_catalog_proposal_decision(
            db,
            proposal_id=update_prop["proposal_id"],
            action=ACTION_REQUEST_CHANGES,
            reviewer_id="sme-2",
            request_id="req-2",
            expected_version=1,
            reason="double check",
        )
    assert conflict.value.status_code == 409

    dec2 = record_catalog_proposal_decision(
        db,
        proposal_id=add_prop["proposal_id"],
        action=ACTION_REJECT,
        reviewer_id="sme-1",
        request_id="req-3",
        expected_version=1,
        reason="not yet in scope",
    )
    assert dec2["proposal"]["review_status"] == STATUS_REJECTED
    assert db[CATALOG_DECISIONS_COLLECTION].count_documents({}) == 2

    exported = export_approved_catalog_masterlist(db, run_id="run-1")
    assert exported["version"] == 1
    assert exported["applied_count"] == 1
    assert exported["conflict_count"] == 0
    assert exported["rejected_ignored"] == 1
    assert exported["records"][0]["L3Cache"] == "256 MB"
    original_entry = db[UPLOAD_ENTRIES_COLLECTION].find_one({"product_key": "7642"})
    assert original_entry["original_fields"]["L3Cache"] == "192 MB"
    assert db[CATALOG_EXPORTS_COLLECTION].count_documents({}) == 1

    # Byte-deterministic XLSX with Changelog sheet
    xlsx_a = render_versioned_export_xlsx(exported)
    xlsx_b = render_versioned_export_xlsx(exported)
    assert xlsx_a == xlsx_b
    wb = _load_workbook_safe(xlsx_a)
    assert "Export Info" in wb.sheetnames
    assert "MasterList" in wb.sheetnames
    assert "Changelog" in wb.sheetnames
    assert "Blocked Conflicts" in wb.sheetnames
    cl_rows = list(wb["Changelog"].iter_rows(values_only=True))
    assert len(cl_rows) == 2
    assert "approver" in cl_rows[0]
    assert "evidence_snippet" in cl_rows[0]

    # Stale snapshot re-validation blocks export
    db[SNAPSHOT_COLLECTION].docs[0]["cleaned_page_text"] = "AMD EPYC 7642\nL3 Cache\n192 MB\n"
    stale_export = export_approved_catalog_masterlist(db, run_id="run-1", dry_run=True)
    assert stale_export["applied_count"] == 0
    assert stale_export["conflict_count"] == 1
    assert stale_export["conflicts"][0]["reason"].startswith("stale_snapshot_evidence:")


def test_read_only_catalog_proposals_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    db = _seed_db()
    generate_proposals_for_run(db, "run-1")
    monkeypatch.setattr("backend.app.main._local_upload_database", lambda: db)
    client = TestClient(app)
    response = client.get("/masterlist/catalog/proposals?run_id=run-1")
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 2
    assert all(p["review_status"] == STATUS_PENDING for p in payload["proposals"])
