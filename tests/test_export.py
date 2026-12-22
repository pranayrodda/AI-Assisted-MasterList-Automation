from __future__ import annotations

import copy
import hashlib
import io
import json
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.app.export_service import EXPORT_COLLECTION
from backend.app.main import app
from backend.app.masterlist_upload_store import (
    UPLOAD_BATCH_COLLECTION,
    UPLOAD_ENTRIES_COLLECTION,
)
from backend.app.proposal_service import PROPOSAL_COLLECTION
from backend.app.review_service import DECISION_COLLECTION, decide_proposal
from backend.app.source_fetch_service import SNAPSHOT_COLLECTION
from tests.review_fakes import (
    AMD_9654_PAGE,
    FULL_ENTRY_FIELDS,
    PROPOSED_CHANGE_FIELDS,
    SOURCE_URL,
    analyze_via_api,
    memory_client,
    proposals_by_field,
    seed_batch,
    seed_entry,
    seed_full_dataset,
    seed_snapshot,
)


def _load_workbook(content: bytes):
    import xml.etree.ElementTree as element_tree

    namespace_map = dict(getattr(element_tree, "_namespace_map", {}))
    try:
        from openpyxl import load_workbook
    finally:
        if hasattr(element_tree, "_namespace_map"):
            element_tree._namespace_map.clear()
            element_tree._namespace_map.update(namespace_map)
    return load_workbook(io.BytesIO(content))


def _seed_custom_batch(database: Any, batch_id: str = "batch-1", **fields: Any) -> None:
    document = {
        "_id": batch_id,
        "batch_id": batch_id,
        "processing_status": "completed",
        "filename": "cpu.xlsx",
        "list_type": "CPU",
        **fields,
    }
    database[UPLOAD_BATCH_COLLECTION].insert_one(document)


def _insert_proposal(
    database: Any,
    *,
    proposal_id: str | None = None,
    batch_id: str = "batch-1",
    entry_id: str = "entry-1",
    row_number: int = 1,
    field_path: str = "core_count",
    source_field: str | None = "No.ofCores",
    original_value: Any = "64",
    proposed_value: Any = "96",
    evidence: dict[str, Any] | None = None,
    evidence_reference: str | None = None,
    snapshot_id: str = "snapshot-1",
    source_url: str = SOURCE_URL,
    product_key: str = "AMD EPYC 9654",
    list_type: str = "CPU",
    comparison_status: str = "PROPOSED_CHANGE",
) -> dict[str, Any]:
    created = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
    proposal_id = proposal_id or f"prop-{uuid4()}"
    stored_evidence = (
        dict(evidence)
        if evidence is not None
        else {
            "attribute": field_path,
            "verified": True,
            "value": str(proposed_value),
            "display_value": str(proposed_value),
            "supporting_text": f"{field_path}: {proposed_value}",
            "source_url": source_url,
            "snapshot_id": snapshot_id,
            "extraction_method": "label_value",
        }
    )
    document = {
        "proposal_id": proposal_id,
        "batch_id": batch_id,
        "uploaded_entry_id": entry_id,
        "row_number": row_number,
        "product_key": product_key,
        "list_type": list_type,
        "field_path": field_path,
        "source_field": source_field,
        "original_value": original_value,
        "proposed_value": proposed_value,
        "comparison_status": comparison_status,
        "verification_reason": "values_differ",
        "evidence_reference": evidence_reference or f"extraction:{field_path}",
        "evidence": stored_evidence,
        "source_url": source_url,
        "snapshot_id": snapshot_id,
        "parser_version": "amd-cpu-text-v1",
        "extractor": "amd_cpu",
        "review_status": "pending",
        "proposal_version": 1,
        "reviewed_at": None,
        "reviewed_by": None,
        "latest_decision_id": None,
        "created_at": created,
        "updated_at": created,
    }
    database[PROPOSAL_COLLECTION].insert_one(document)
    return document


def _approve(
    database: Any,
    proposal_id: str,
    *,
    request_id: str | None = None,
    reviewer_id: str = "sme_001",
    expected_proposal_version: int = 1,
) -> dict[str, Any]:
    return decide_proposal(
        database,
        proposal_id,
        action="APPROVE",
        reviewer_id=reviewer_id,
        reason="Verified against official AMD source",
        expected_proposal_version=expected_proposal_version,
        request_id=request_id or f"approve-{proposal_id}",
    )


def _export(
    api: TestClient,
    batch_id: str = "batch-1",
    *,
    export_format: str = "xlsx",
    include_audit: bool = True,
    **extra: Any,
):
    body = {"format": export_format, "include_audit": include_audit, **extra}
    return api.post(f"/masterlist/batches/{batch_id}/export", json=body)


def test_valid_xlsx_export_applies_only_approved_and_preserves_originals(
    memory_client,
    tmp_path,
) -> None:
    database = memory_client["masterlist_automation_poc"]
    seed_full_dataset(database, fields=PROPOSED_CHANGE_FIELDS)
    assert analyze_via_api().status_code == 200
    proposals = proposals_by_field(database)
    core = proposals["core_count"]
    assert _approve(database, core["proposal_id"])["review_status"] == "approved"
    with TestClient(app) as api:
        rejected = api.post(
            f"/masterlist/proposals/{proposals['tdp']['proposal_id']}/decision",
            json={
                "action": "REJECT",
                "reviewer_id": "sme_001",
                "reason": "Value conflicts with the source page",
                "expected_proposal_version": 1,
                "request_id": "reject-tdp",
            },
        )
        requested = api.post(
            f"/masterlist/proposals/{proposals['base_clock']['proposal_id']}/decision",
            json={
                "action": "REQUEST_CHANGES",
                "reviewer_id": "sme_001",
                "reason": "Please attach updated evidence",
                "expected_proposal_version": 1,
                "request_id": "changes-base-clock",
            },
        )
        assert rejected.status_code == 200
        assert requested.status_code == 200

        entries_before = copy.deepcopy(
            database[UPLOAD_ENTRIES_COLLECTION].documents
        )
        snapshots_before = copy.deepcopy(database[SNAPSHOT_COLLECTION].documents)
        proposals_before = copy.deepcopy(database[PROPOSAL_COLLECTION].documents)
        decisions_before = copy.deepcopy(database[DECISION_COLLECTION].documents)

        response = _export(api, export_format="xlsx", include_audit=True)
        assert response.status_code == 200
        payload = response.json()
        assert payload["export_id"]
        assert payload["status"] == "ready"
        assert payload["format"] == "xlsx"
        assert payload["record_count"] == 1
        assert payload["correction_count"] == 1
        assert payload["include_audit"] is True
        assert payload["audit_reference"] == "worksheet:Audit"
        assert payload["idempotent"] is False
        assert payload["approved_decision_ids"] == [
            payload["approved_decision_ids"][0]
        ]
        assert payload["download_url"] == (
            f"/masterlist/exports/{payload['export_id']}/download"
        )
        assert len(payload["content_hash"]) == 64
        assert len(payload["decision_set_hash"]) == 64

        download = api.get(payload["download_url"])
        assert download.status_code == 200
        assert (
            download.headers["content-type"]
            == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        assert download.headers["content-disposition"].startswith(
            'attachment; filename="masterlist_'
        )
        assert (
            hashlib.sha256(download.content).hexdigest()
            == payload["content_hash"]
        )

    stored_export = next(
        item
        for item in database[EXPORT_COLLECTION].documents
        if item["export_id"] == payload["export_id"]
    )
    assert stored_export["status"] == "ready"
    assert stored_export["content_hash"] == payload["content_hash"]
    assert stored_export["decision_set_hash"] == payload["decision_set_hash"]
    assert stored_export["approved_decision_ids"] == payload[
        "approved_decision_ids"
    ]
    assert stored_export["correction_count"] == 1
    assert stored_export["record_count"] == 1
    assert (tmp_path / "exports" / f"{payload['export_id']}.xlsx").is_file()

    workbook = _load_workbook(download.content)
    assert workbook.sheetnames == ["MasterList", "Audit"]
    worksheet = workbook["MasterList"]
    headers = [cell.value for cell in worksheet[1]]
    assert headers == list(PROPOSED_CHANGE_FIELDS.keys())
    row_values = dict(
        zip(headers, [cell.value for cell in worksheet[2]])
    )
    assert row_values["No.ofCores"] == "96"
    assert row_values["Default TDP"] == "280W"
    assert row_values["Base Clock"] == "2.4 GHz"
    assert row_values["CPUModel"] == "AMD EPYC 9654"
    audit_sheet = workbook["Audit"]
    audit_values = [
        cell.value
        for row in audit_sheet.iter_rows()
        for cell in row
        if cell.value is not None
    ]
    assert "Export Audit Summary" in audit_values
    assert "Applied Corrections" in audit_values
    assert payload["export_id"] in audit_values
    assert core["proposal_id"] in audit_values
    assert "96" in audit_values
    assert "sme_001" in audit_values

    assert database[UPLOAD_ENTRIES_COLLECTION].documents == entries_before
    assert database[SNAPSHOT_COLLECTION].documents == snapshots_before
    assert database[PROPOSAL_COLLECTION].documents == proposals_before
    assert database[DECISION_COLLECTION].documents == decisions_before
    assert set(memory_client.database_names) == {"masterlist_automation_poc"}


def test_valid_json_export_applies_nested_update_and_audit(
    memory_client,
) -> None:
    database = memory_client["masterlist_automation_poc"]
    _seed_custom_batch(
        database,
        batch_id="batch-json",
        column_names=[
            "CPUModel",
            "Family",
            "Model",
            "CPUManufacturer",
            "specs",
            "features",
        ],
        sheet_name="CPU",
    )
    nested_fields = {
        "CPUModel": "AMD EPYC 9654",
        "Family": "Genoa",
        "Model": "EPYC 9004",
        "CPUManufacturer": "AMD",
        "specs": {"cores": "64", "cache": {"l3": "256MB"}},
        "features": [{"name": "avx-512"}, {"name": "smt"}],
    }
    seed_entry(
        database,
        "batch-json",
        1,
        fields=nested_fields,
        entry_id="entry-nested",
    )
    _insert_proposal(
        database,
        batch_id="batch-json",
        entry_id="entry-nested",
        field_path="core_count",
        source_field="specs.cores",
        original_value="64",
        proposed_value="96",
        evidence_reference="extraction:core_count",
    )
    proposal = database[PROPOSAL_COLLECTION].documents[0]
    _approve(database, proposal["proposal_id"], request_id="approve-nested")

    with TestClient(app) as api:
        response = _export(
            api,
            "batch-json",
            export_format="json",
            include_audit=True,
        )
        assert response.status_code == 200
        payload = response.json()
        assert payload["format"] == "json"
        assert payload["record_count"] == 1
        assert payload["correction_count"] == 1
        assert payload["audit_reference"] == "json:audit"
        download = api.get(payload["download_url"])
        assert download.status_code == 200
        assert download.headers["content-type"].startswith("application/json")
        assert (
            hashlib.sha256(download.content).hexdigest()
            == payload["content_hash"]
        )

    exported = json.loads(download.content.decode("utf-8"))
    assert exported["export_id"] == payload["export_id"]
    assert exported["batch_id"] == "batch-json"
    assert exported["list_type"] == "CPU"
    assert exported["record_count"] == 1
    record = exported["records"][0]
    assert record["specs"]["cores"] == "96"
    assert record["specs"]["cache"]["l3"] == "256MB"
    assert record["features"] == [{"name": "avx-512"}, {"name": "smt"}]
    assert record["CPUModel"] == "AMD EPYC 9654"
    audit = exported["audit"]
    assert audit["summary"] == {
        "total_records": 1,
        "approved_corrections_applied": 1,
        "unchanged_records": 0,
        "pending_proposals_ignored": 0,
        "rejected_proposals_ignored": 0,
        "needs_changes_proposals_ignored": 0,
        "export_timestamp": audit["summary"]["export_timestamp"],
    }
    correction = audit["corrections"][0]
    assert correction["export_id"] == payload["export_id"]
    assert correction["batch_id"] == "batch-json"
    assert correction["proposal_id"] == proposal["proposal_id"]
    assert correction["uploaded_entry_id"] == "entry-nested"
    assert correction["field_path"] == "core_count"
    assert correction["source_field"] == "specs.cores"
    assert correction["target_path"] == "specs.cores"
    assert correction["original_value"] == "64"
    assert correction["approved_value"] == "96"
    assert correction["reviewer_id"] == "sme_001"
    assert correction["approval_timestamp"] is not None
    assert correction["decision_id"] == payload["approved_decision_ids"][0]
    assert correction["proposal_version"] == 1
    assert correction["source_url"] == SOURCE_URL
    assert correction["snapshot_id"] == "snapshot-1"
    assert correction["evidence_reference"] == "extraction:core_count"

    stored_entry = next(
        item
        for item in database[UPLOAD_ENTRIES_COLLECTION].documents
        if item["_id"] == "entry-nested"
    )
    assert stored_entry["original_fields"]["specs"]["cores"] == "64"
    assert stored_entry["original_fields"]["specs"]["cache"]["l3"] == "256MB"


def test_pending_rejected_and_needs_changes_are_ignored_and_multiple_fields_apply(
    memory_client,
) -> None:
    database = memory_client["masterlist_automation_poc"]
    seed_full_dataset(database, fields=PROPOSED_CHANGE_FIELDS)
    assert analyze_via_api().status_code == 200
    proposals = proposals_by_field(database)
    _approve(database, proposals["core_count"]["proposal_id"])
    _approve(database, proposals["tdp"]["proposal_id"])
    with TestClient(app) as api:
        assert api.post(
            f"/masterlist/proposals/{proposals['base_clock']['proposal_id']}/decision",
            json={
                "action": "REJECT",
                "reviewer_id": "sme_001",
                "reason": "Not authoritative",
                "expected_proposal_version": 1,
                "request_id": "reject-base",
            },
        ).status_code == 200
        assert api.post(
            f"/masterlist/proposals/{proposals['thread_count']['proposal_id']}/decision",
            json={
                "action": "REQUEST_CHANGES",
                "reviewer_id": "sme_001",
                "reason": "Needs revised evidence",
                "expected_proposal_version": 1,
                "request_id": "changes-threads",
            },
        ).status_code == 200
        status_counts = {"pending": 0, "rejected": 0, "needs_changes": 0}
        for item in database[PROPOSAL_COLLECTION].documents:
            status = item.get("review_status", "pending")
            if status in status_counts:
                status_counts[status] += 1
        response = _export(api, export_format="json", include_audit=True)
        assert response.status_code == 200
        payload = response.json()
        assert payload["correction_count"] == 2
        download = api.get(payload["download_url"])
        exported = json.loads(download.content.decode("utf-8"))
        record = exported["records"][0]
        assert record["No.ofCores"] == "96"
        assert record["Default TDP"] == proposals["tdp"]["proposed_value"]
        assert record["Base Clock"] == "2.4 GHz"
        assert record["Threads"] == "192"
        summary = exported["audit"]["summary"]
        assert summary["approved_corrections_applied"] == 2
        assert summary["unchanged_records"] == 0
        assert summary["pending_proposals_ignored"] == status_counts["pending"]
        assert summary["rejected_proposals_ignored"] == 1
        assert summary["needs_changes_proposals_ignored"] == 1
        assert len(exported["audit"]["corrections"]) == 2
        assert {item["field_path"] for item in exported["audit"]["corrections"]} == {
            "core_count",
            "tdp",
        }


def test_export_without_approved_proposals_preserves_all_records(
    memory_client,
) -> None:
    database = memory_client["masterlist_automation_poc"]
    _seed_custom_batch(database, batch_id="batch-none")
    seed_entry(database, "batch-none", 1, entry_id="entry-none")
    _insert_proposal(
        database,
        batch_id="batch-none",
        entry_id="entry-none",
        proposal_id="prop-pending-only",
    )
    with TestClient(app) as api:
        response = _export(
            api,
            "batch-none",
            export_format="json",
            include_audit=True,
        )
        assert response.status_code == 200
        payload = response.json()
        assert payload["record_count"] == 1
        assert payload["correction_count"] == 0
        assert payload["approved_decision_ids"] == []
        exported = json.loads(
            api.get(payload["download_url"]).content.decode("utf-8")
        )
        assert exported["records"] == [FULL_ENTRY_FIELDS]
        assert exported["audit"]["summary"]["unchanged_records"] == 1
        assert exported["audit"]["summary"]["pending_proposals_ignored"] == 1
        assert exported["audit"]["corrections"] == []


def test_conflicting_approved_values_block_export(memory_client, tmp_path) -> None:
    database = memory_client["masterlist_automation_poc"]
    _seed_custom_batch(database)
    seed_entry(
        database,
        "batch-1",
        1,
        fields={"CPUModel": "AMD EPYC 9654", "No.ofCores": "64"},
        entry_id="entry-1",
    )
    _insert_proposal(
        database,
        proposal_id="prop-a",
        entry_id="entry-1",
        proposed_value="96",
    )
    _insert_proposal(
        database,
        proposal_id="prop-b",
        entry_id="entry-1",
        proposed_value="128",
    )
    _approve(database, "prop-a")
    _approve(database, "prop-b")
    with TestClient(app) as api:
        response = _export(api, export_format="xlsx")
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["conflict_count"] >= 1
    codes = {item["code"] for item in detail["conflicts"]}
    assert "conflicting_approved_values" in codes
    assert database[EXPORT_COLLECTION].documents == []
    export_dir = tmp_path / "exports"
    assert not export_dir.exists() or not list(export_dir.iterdir())


def test_duplicate_approved_reference_blocks_export(memory_client) -> None:
    database = memory_client["masterlist_automation_poc"]
    _seed_custom_batch(database)
    seed_entry(
        database,
        "batch-1",
        1,
        fields={"CPUModel": "AMD EPYC 9654", "No.ofCores": "64"},
        entry_id="entry-1",
    )
    _insert_proposal(database, proposal_id="prop-a", entry_id="entry-1")
    _insert_proposal(database, proposal_id="prop-b", entry_id="entry-1")
    _approve(database, "prop-a")
    _approve(database, "prop-b")
    with TestClient(app) as api:
        response = _export(api, export_format="json")
    assert response.status_code == 409
    codes = {item["code"] for item in response.json()["detail"]["conflicts"]}
    assert "duplicate_approval_reference" in codes
    assert database[EXPORT_COLLECTION].documents == []


def test_missing_entry_and_original_value_mismatch_block_export(
    memory_client,
) -> None:
    database = memory_client["masterlist_automation_poc"]
    _seed_custom_batch(database)
    seed_entry(
        database,
        "batch-1",
        1,
        fields={"CPUModel": "AMD EPYC 9654", "No.ofCores": "64"},
        entry_id="entry-1",
    )
    _insert_proposal(
        database,
        proposal_id="prop-missing-entry",
        entry_id="entry-missing",
        proposed_value="96",
    )
    _insert_proposal(
        database,
        proposal_id="prop-mismatch",
        entry_id="entry-1",
        original_value="32",
        proposed_value="96",
    )
    _approve(database, "prop-missing-entry")
    _approve(database, "prop-mismatch")
    with TestClient(app) as api:
        response = _export(api, export_format="json")
    assert response.status_code == 409
    codes = {item["code"] for item in response.json()["detail"]["conflicts"]}
    assert "missing_entry" in codes
    assert "original_value_mismatch" in codes
    assert database[EXPORT_COLLECTION].documents == []


def test_missing_invalid_decision_and_version_mismatch_block_export(
    memory_client,
) -> None:
    database = memory_client["masterlist_automation_poc"]
    _seed_custom_batch(database)
    seed_entry(
        database,
        "batch-1",
        1,
        fields={"CPUModel": "AMD EPYC 9654", "No.ofCores": "64"},
        entry_id="entry-1",
    )
    seed_entry(
        database,
        "batch-1",
        2,
        fields={"CPUModel": "AMD EPYC 9354", "No.ofCores": "32"},
        entry_id="entry-2",
    )
    seed_entry(
        database,
        "batch-1",
        3,
        fields={"CPUModel": "AMD EPYC 9454", "No.ofCores": "48"},
        entry_id="entry-3",
    )
    created = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
    database[PROPOSAL_COLLECTION].insert_one(
        {
            "proposal_id": "prop-missing-decision",
            "batch_id": "batch-1",
            "uploaded_entry_id": "entry-1",
            "row_number": 1,
            "field_path": "core_count",
            "source_field": "No.ofCores",
            "original_value": "64",
            "proposed_value": "96",
            "evidence_reference": "extraction:core_count",
            "snapshot_id": "snapshot-1",
            "source_url": SOURCE_URL,
            "evidence": {"verified": True, "value": "96"},
            "review_status": "approved",
            "proposal_version": 1,
            "latest_decision_id": "missing-decision",
            "created_at": created,
            "updated_at": created,
        }
    )
    database[PROPOSAL_COLLECTION].insert_one(
        {
            "proposal_id": "prop-invalid-decision",
            "batch_id": "batch-1",
            "uploaded_entry_id": "entry-2",
            "row_number": 2,
            "field_path": "core_count",
            "source_field": "No.ofCores",
            "original_value": "32",
            "proposed_value": "64",
            "evidence_reference": "extraction:core_count",
            "snapshot_id": "snapshot-1",
            "source_url": SOURCE_URL,
            "evidence": {"verified": True, "value": "64"},
            "review_status": "approved",
            "proposal_version": 1,
            "latest_decision_id": "decision-invalid",
            "created_at": created,
            "updated_at": created,
        }
    )
    database[DECISION_COLLECTION].insert_one(
        {
            "decision_id": "decision-invalid",
            "proposal_id": "prop-invalid-decision",
            "proposal_version": 1,
            "batch_id": "batch-1",
            "action": "REJECT",
            "reviewer_id": "sme_001",
            "reason": "Rejected",
            "decided_at": created,
            "previous_status": "pending",
            "new_status": "rejected",
            "evidence_reference": "extraction:core_count",
            "snapshot_id": "snapshot-1",
            "request_id": "req-invalid",
            "decision_version": 1,
        }
    )
    _insert_proposal(
        database,
        proposal_id="prop-version",
        entry_id="entry-3",
        row_number=3,
        original_value="48",
        proposed_value="96",
    )
    _approve(database, "prop-version")
    version_proposal = next(
        item
        for item in database[PROPOSAL_COLLECTION].documents
        if item["proposal_id"] == "prop-version"
    )
    version_proposal["proposal_version"] = 2

    with TestClient(app) as api:
        response = _export(api, export_format="json")
    assert response.status_code == 409
    conflicts = response.json()["detail"]["conflicts"]
    codes = {item["code"] for item in conflicts}
    assert "missing_decision" in codes
    assert "invalid_decision" in codes
    assert "decision_version_mismatch" in codes


def test_unsupported_and_ambiguous_nested_paths_block_export(
    memory_client,
) -> None:
    database = memory_client["masterlist_automation_poc"]
    _seed_custom_batch(database)
    seed_entry(
        database,
        "batch-1",
        1,
        fields={"CPUModel": "AMD EPYC 9654", "No.ofCores": "64"},
        entry_id="entry-1",
    )
    seed_entry(
        database,
        "batch-1",
        2,
        fields={"CPUModel": "AMD EPYC 9654", "specs": [{"cores": "64"}]},
        entry_id="entry-2",
    )
    seed_entry(
        database,
        "batch-1",
        3,
        fields={"CPUModel": "AMD EPYC 9654", "specs": {"cores": "64"}},
        entry_id="entry-3",
    )
    _insert_proposal(
        database,
        proposal_id="prop-missing-path",
        entry_id="entry-1",
        source_field="missing_field",
    )
    _insert_proposal(
        database,
        proposal_id="prop-array-path",
        entry_id="entry-2",
        source_field="specs.0.cores",
    )
    _insert_proposal(
        database,
        proposal_id="prop-bracket-path",
        entry_id="entry-3",
        source_field="specs[0].cores",
    )
    for proposal_id in (
        "prop-missing-path",
        "prop-array-path",
        "prop-bracket-path",
    ):
        _approve(database, proposal_id)
    with TestClient(app) as api:
        response = _export(api, export_format="json")
    assert response.status_code == 409
    codes = {item["code"] for item in response.json()["detail"]["conflicts"]}
    assert "unsupported_field_path" in codes
    assert "ambiguous_nested_update" in codes
    assert database[EXPORT_COLLECTION].documents == []


def test_overlapping_parent_and_nested_updates_block_export(
    memory_client,
) -> None:
    database = memory_client["masterlist_automation_poc"]
    _seed_custom_batch(database)
    original_specs = {"cores": "64", "cache": "256MB"}
    proposed_specs = {"cores": "96", "cache": "384MB"}
    seed_entry(
        database,
        "batch-1",
        1,
        fields={"CPUModel": "AMD EPYC 9654", "specs": original_specs},
        entry_id="entry-1",
    )
    _insert_proposal(
        database,
        proposal_id="prop-parent",
        entry_id="entry-1",
        field_path="specs",
        source_field="specs",
        original_value=original_specs,
        proposed_value=proposed_specs,
        evidence={
            "verified": True,
            "value": proposed_specs,
            "display_value": proposed_specs,
            "supporting_text": "specs updated",
        },
    )
    _insert_proposal(
        database,
        proposal_id="prop-child",
        entry_id="entry-1",
        field_path="core_count",
        source_field="specs.cores",
        original_value="64",
        proposed_value="96",
    )
    _approve(database, "prop-parent")
    _approve(database, "prop-child")
    with TestClient(app) as api:
        response = _export(api, export_format="json")
    assert response.status_code == 409
    codes = {item["code"] for item in response.json()["detail"]["conflicts"]}
    assert "ambiguous_nested_update" in codes


def test_multiple_xlsx_sheets_preserved_from_metadata_and_missing_metadata_reported(
    memory_client,
) -> None:
    database = memory_client["masterlist_automation_poc"]
    columns = ["CPUModel", "No.ofCores", "Extra"]
    _seed_custom_batch(
        database,
        batch_id="batch-multi",
        column_names=columns,
        sheets=[
            {
                "name": "First CPU Sheet",
                "columns": columns,
                "row_numbers": [1],
            },
            {
                "name": "Second CPU Sheet",
                "columns": columns,
                "row_numbers": [2],
            },
        ],
    )
    seed_entry(
        database,
        "batch-multi",
        1,
        fields={"CPUModel": "AMD EPYC 9654", "No.ofCores": "64", "Extra": "one"},
        entry_id="entry-1",
    )
    seed_entry(
        database,
        "batch-multi",
        2,
        fields={"CPUModel": "AMD EPYC 9354", "No.ofCores": "32", "Extra": "two"},
        entry_id="entry-2",
    )
    _insert_proposal(
        database,
        batch_id="batch-multi",
        entry_id="entry-2",
        row_number=2,
        field_path="core_count",
        source_field="No.ofCores",
        original_value="32",
        proposed_value="64",
    )
    proposal = next(
        item
        for item in database[PROPOSAL_COLLECTION].documents
        if item["batch_id"] == "batch-multi"
    )
    _approve(database, proposal["proposal_id"])

    with TestClient(app) as api:
        response = _export(
            api,
            "batch-multi",
            export_format="xlsx",
            include_audit=False,
        )
        assert response.status_code == 200
        payload = response.json()
        assert payload["audit_reference"] is None
        download = api.get(payload["download_url"])
        workbook = _load_workbook(download.content)
        assert workbook.sheetnames == ["First CPU Sheet", "Second CPU Sheet"]
        first_headers = [cell.value for cell in workbook["First CPU Sheet"][1]]
        first_row = dict(
            zip(
                first_headers,
                [cell.value for cell in workbook["First CPU Sheet"][2]],
            )
        )
        second_headers = [cell.value for cell in workbook["Second CPU Sheet"][1]]
        second_row = dict(
            zip(
                second_headers,
                [cell.value for cell in workbook["Second CPU Sheet"][2]],
            )
        )
        assert first_row == {
            "CPUModel": "AMD EPYC 9654",
            "No.ofCores": "64",
            "Extra": "one",
        }
        assert second_row == {
            "CPUModel": "AMD EPYC 9354",
            "No.ofCores": "64",
            "Extra": "two",
        }

        batch_document = database[UPLOAD_BATCH_COLLECTION].find_one(
            {"batch_id": "batch-multi"}
        )
        batch_document["sheets"] = [
            {
                "name": "First CPU Sheet",
                "columns": columns,
                "row_numbers": [1],
            }
        ]
        database[UPLOAD_BATCH_COLLECTION].update_one(
            {"batch_id": "batch-multi"},
            {"$set": {"sheets": batch_document["sheets"]}},
        )
        blocked = _export(
            api,
            "batch-multi",
            export_format="xlsx",
            include_audit=True,
        )
        assert blocked.status_code == 409
        codes = {item["code"] for item in blocked.json()["detail"]["conflicts"]}
        assert "incomplete_sheet_metadata" in codes


def test_export_history_idempotency_and_decision_set_identity(
    memory_client,
) -> None:
    database = memory_client["masterlist_automation_poc"]
    seed_full_dataset(database, fields=PROPOSED_CHANGE_FIELDS)
    assert analyze_via_api().status_code == 200
    proposals = proposals_by_field(database)
    _approve(database, proposals["core_count"]["proposal_id"])
    with TestClient(app) as api:
        first = _export(
            api,
            export_format="xlsx",
            include_audit=True,
            request_id="export-request-1",
        )
        assert first.status_code == 200
        first_payload = first.json()
        assert first_payload["idempotent"] is False
        retry = _export(
            api,
            export_format="xlsx",
            include_audit=True,
            request_id="export-request-1",
        )
        assert retry.status_code == 200
        assert retry.json()["idempotent"] is True
        assert retry.json()["export_id"] == first_payload["export_id"]
        same_decision_set = _export(
            api,
            export_format="xlsx",
            include_audit=True,
        )
        assert same_decision_set.status_code == 200
        assert same_decision_set.json()["idempotent"] is True
        assert (
            same_decision_set.json()["export_id"] == first_payload["export_id"]
        )
        conflicting_request = _export(
            api,
            export_format="json",
            include_audit=True,
            request_id="export-request-1",
        )
        assert conflicting_request.status_code == 409
        assert len(database[EXPORT_COLLECTION].documents) == 1

        first_download_before = api.get(first_payload["download_url"]).content
        first_metadata_before = copy.deepcopy(
            database[EXPORT_COLLECTION].documents[0]
        )
        _approve(database, proposals["tdp"]["proposal_id"])
        second = _export(api, export_format="xlsx", include_audit=True)
        assert second.status_code == 200
        second_payload = second.json()
        assert second_payload["idempotent"] is False
        assert second_payload["export_id"] != first_payload["export_id"]
        assert second_payload["correction_count"] == 2
        assert len(second_payload["approved_decision_ids"]) == 2
        assert (
            second_payload["decision_set_hash"]
            != first_payload["decision_set_hash"]
        )
        assert len(database[EXPORT_COLLECTION].documents) == 2
        first_metadata_after = next(
            item
            for item in database[EXPORT_COLLECTION].documents
            if item["export_id"] == first_payload["export_id"]
        )
        assert first_metadata_after == first_metadata_before
        first_download_after = api.get(first_payload["download_url"]).content
        assert first_download_after == first_download_before
        assert (
            hashlib.sha256(first_download_after).hexdigest()
            == first_payload["content_hash"]
        )
        second_download = api.get(second_payload["download_url"])
        assert (
            hashlib.sha256(second_download.content).hexdigest()
            == second_payload["content_hash"]
        )
        workbook = _load_workbook(second_download.content)
        headers = [cell.value for cell in workbook["MasterList"][1]]
        row = dict(
            zip(headers, [cell.value for cell in workbook["MasterList"][2]])
        )
        assert row["No.ofCores"] == "96"
        assert row["Default TDP"] == proposals["tdp"]["proposed_value"]


def test_download_api_errors_and_path_traversal_protection(
    memory_client,
    tmp_path,
) -> None:
    database = memory_client["masterlist_automation_poc"]
    export_dir = tmp_path / "exports"
    export_dir.mkdir(parents=True, exist_ok=True)
    outside_file = tmp_path / "outside.txt"
    outside_file.write_text("secret", encoding="utf-8")
    created = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
    database[EXPORT_COLLECTION].insert_one(
        {
            "export_id": "export-processing",
            "batch_id": "batch-1",
            "format": "xlsx",
            "include_audit": True,
            "status": "processing",
            "record_count": 1,
            "correction_count": 0,
            "content_hash": "0" * 64,
            "decision_set_hash": "0" * 64,
            "approved_decision_ids": [],
            "stored_filename": "export-processing.xlsx",
            "created_at": created,
        }
    )
    database[EXPORT_COLLECTION].insert_one(
        {
            "export_id": "export-traversal",
            "batch_id": "batch/unsafe",
            "format": "xlsx",
            "include_audit": False,
            "status": "ready",
            "record_count": 1,
            "correction_count": 0,
            "content_hash": "0" * 64,
            "decision_set_hash": "0" * 64,
            "approved_decision_ids": [],
            "stored_filename": "../outside.txt",
            "created_at": created,
        }
    )
    database[EXPORT_COLLECTION].insert_one(
        {
            "export_id": "export-ready",
            "batch_id": "batch/unsafe",
            "format": "json",
            "include_audit": False,
            "status": "ready",
            "record_count": 1,
            "correction_count": 0,
            "decision_set_hash": "0" * 64,
            "approved_decision_ids": [],
            "stored_filename": "safe.json",
            "content_hash": hashlib.sha256(b"{}").hexdigest(),
            "created_at": created,
        }
    )
    database[EXPORT_COLLECTION].insert_one(
        {
            "export_id": "export-corrupt",
            "batch_id": "batch-1",
            "format": "json",
            "include_audit": False,
            "status": "ready",
            "record_count": 1,
            "correction_count": 0,
            "content_hash": "0" * 64,
            "decision_set_hash": "0" * 64,
            "approved_decision_ids": [],
            "stored_filename": "safe.json",
            "created_at": created,
        }
    )
    (export_dir / "safe.json").write_text("{}", encoding="utf-8")

    with TestClient(app) as api:
        assert api.get("/masterlist/exports/missing/download").status_code == 404
        assert (
            api.get("/masterlist/exports/export-processing/download").status_code
            == 409
        )
        traversal = api.get("/masterlist/exports/export-traversal/download")
        assert traversal.status_code == 409
        assert b"secret" not in traversal.content
        assert api.get("/masterlist/exports/export-corrupt/download").status_code == 409
        ready = api.get("/masterlist/exports/export-ready/download")
        assert ready.status_code == 200
        assert ready.json() == {}
        assert "batch_unsafe" in ready.headers["content-disposition"]
        assert "/" not in ready.headers["content-disposition"].split("filename=")[
            1
        ]


def test_export_request_validation_and_batch_eligibility(
    memory_client,
) -> None:
    database = memory_client["masterlist_automation_poc"]
    seed_batch(database, "batch-processing", status="processing")
    seed_batch(database, "batch-failed", status="failed")
    seed_batch(database, "batch-rejected", status="rejected")
    with TestClient(app) as api:
        unknown = _export(api, "missing-batch", export_format="json")
        assert unknown.status_code == 404
        for batch_id in ("batch-processing", "batch-failed", "batch-rejected"):
            response = _export(api, batch_id, export_format="json")
            assert response.status_code == 409
        unsupported = _export(api, "batch-processing", export_format="csv")
        assert unsupported.status_code == 422
        blank_key = api.post(
            "/masterlist/batches/batch-processing/export",
            json={"format": "json", "include_audit": True},
            headers={"Idempotency-Key": "   "},
        )
        assert blank_key.status_code in {422}

    _seed_custom_batch(database, batch_id="batch-complete")
    seed_entry(database, "batch-complete", 1, entry_id="entry-complete")
    with TestClient(app) as api:
        missing_key_different_body = api.post(
            "/masterlist/batches/batch-complete/export",
            json={
                "format": "json",
                "include_audit": True,
                "request_id": "body-id",
            },
            headers={"Idempotency-Key": "header-id"},
        )
        assert missing_key_different_body.status_code == 422
        header_only = api.post(
            "/masterlist/batches/batch-complete/export",
            json={"format": "json", "include_audit": True},
            headers={"Idempotency-Key": "header-only-id"},
        )
        assert header_only.status_code == 200
        assert header_only.json()["format"] == "json"


def test_excel_formula_injection_is_prevented(memory_client) -> None:
    database = memory_client["masterlist_automation_poc"]
    _seed_custom_batch(database)
    seed_entry(
        database,
        "batch-1",
        1,
        fields={
            "CPUModel": "AMD EPYC 9654",
            "No.ofCores": "64",
            "VendorNote": "=HYPERLINK(\"http://evil.example\",\"click\")",
            "PlusNote": "+cmd|' /C calc'!A0",
        },
        entry_id="entry-1",
    )
    _insert_proposal(
        database,
        proposal_id="prop-formula",
        entry_id="entry-1",
        original_value="64",
        proposed_value="=SUM(1+1)",
        evidence={
            "verified": True,
            "value": "=SUM(1+1)",
            "display_value": "=SUM(1+1)",
            "supporting_text": "cores =SUM(1+1)",
        },
    )
    _approve(database, "prop-formula")
    with TestClient(app) as api:
        response = _export(api, export_format="xlsx", include_audit=True)
        assert response.status_code == 200
        download = api.get(response.json()["download_url"])
    workbook = _load_workbook(download.content)
    worksheet = workbook["CPU"]
    headers = [cell.value for cell in worksheet[1]]
    cells = dict(zip(headers, [cell for cell in worksheet[2]]))
    assert cells["No.ofCores"].data_type == "s"
    assert cells["No.ofCores"].value == "'=SUM(1+1)"
    assert cells["VendorNote"].data_type == "s"
    assert cells["VendorNote"].value.startswith("'=")
    assert cells["PlusNote"].data_type == "s"
    assert cells["PlusNote"].value.startswith("'+")
    audit_sheet = workbook["Audit"]
    for row in audit_sheet.iter_rows():
        for cell in row:
            if isinstance(cell.value, str) and "SUM(1+1)" in cell.value:
                assert cell.data_type == "s"
                assert cell.value.startswith("'")


def test_export_output_directory_failure_returns_503(
    memory_client,
    tmp_path,
    monkeypatch,
) -> None:
    database = memory_client["masterlist_automation_poc"]
    _seed_custom_batch(database)
    seed_entry(database, "batch-1", 1, entry_id="entry-1")
    marker = tmp_path / "not_a_directory"
    marker.write_text("file", encoding="utf-8")
    from backend.app.config import Settings

    from tests.review_fakes import ALLOWED

    monkeypatch.setattr(
        "backend.app.main.get_settings",
        lambda: Settings(
            mongodb_uri="mongodb://127.0.0.1:27017",
            official_source_domains=ALLOWED,
            export_directory=str(marker / "exports"),
        ),
    )
    with TestClient(app) as api:
        response = _export(api, export_format="json")
    assert response.status_code == 503
    assert database[EXPORT_COLLECTION].documents == []
