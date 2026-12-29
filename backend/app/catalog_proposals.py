"""Task 9C: Catalog proposal generation, SME review, and versioned export.

Turns Task 9A/9B catalog findings (`existing_changed`, `new_product`) into
evidence-backed pending proposals in ``masterlist_automation_poc.catalog_proposals``
with append-only SME decisions in ``catalog_proposal_decisions`` and versioned
exports in ``catalog_exports``.

Principles enforced:
- Deterministic (no LLM in the decision path).
- Idempotent by ``(run_id, model, field)`` (exact SKU identity preserved:
  9754 != 9754S, 9654 != 9654P).
- Evidence required for every proposal (supporting snippet must appear in the
  stored snapshot text when available; fabricated evidence is rejected).
- ``new_product`` proposals are always labeled ``"Proposal only"`` and require
  explicit SME approval; nothing is auto-published or auto-approved.
- Export applies ONLY ``approved`` proposals to a deep copy of the reference
  list, re-validates every approved proposal against stored snapshots, blocks
  stale or conflicting items, writes a byte-deterministic versioned XLSX with a
  ``Changelog`` sheet, version number, and content hash, and never touches the
  originals.
- Local-only MongoDB; original ``uploaded_entries``, ``snapshots``,
  ``catalog_runs``, and ``catalog_findings`` are never modified.
"""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any
from uuid import uuid4

from pymongo import ASCENDING, DESCENDING
from pymongo.database import Database

from .catalog_comparison import (
    CATEGORY_EXISTING_CHANGED,
    CATEGORY_NEW_PRODUCT,
    load_amd_cpu_reference_entries,
)
from .catalog_discovery import sku_identity_key
from .catalog_report import _normalize_xlsx_bytes
from .catalog_run_store import (
    CATALOG_FINDINGS_COLLECTION,
    CATALOG_RUNS_COLLECTION,
)
from .export_service import _create_workbook, _xlsx_cell_value
from .source_fetch_service import SNAPSHOT_COLLECTION
from .spec_comparison import map_entry_fields
from .spec_extraction.units import clean_display_text, normalize_text


CATALOG_PROPOSALS_COLLECTION = "catalog_proposals"
CATALOG_DECISIONS_COLLECTION = "catalog_proposal_decisions"
CATALOG_EXPORTS_COLLECTION = "catalog_exports"

PROPOSAL_TYPE_UPDATE = "update"
PROPOSAL_TYPE_ADD = "add"

PROPOSAL_LABEL_ADD = "Proposal only"
PROPOSAL_LABEL_UPDATE = "Proposed update"

STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"
STATUS_REJECTED = "rejected"
STATUS_NEEDS_CHANGES = "needs_changes"

ACTION_APPROVE = "APPROVE"
ACTION_REJECT = "REJECT"
ACTION_REQUEST_CHANGES = "REQUEST_CHANGES"
SUPPORTED_ACTIONS = (ACTION_APPROVE, ACTION_REJECT, ACTION_REQUEST_CHANGES)
_ACTION_TO_STATUS = {
    ACTION_APPROVE: STATUS_APPROVED,
    ACTION_REJECT: STATUS_REJECTED,
    ACTION_REQUEST_CHANGES: STATUS_NEEDS_CHANGES,
}
_REASON_REQUIRED_ACTIONS = {ACTION_REJECT, ACTION_REQUEST_CHANGES}
_TERMINAL_STATUSES = {STATUS_APPROVED, STATUS_REJECTED}

# Mapping from canonical finding field name to MasterList_v3_CPUModel header.
FINDING_FIELD_TO_REFERENCE_COLUMN: dict[str, str] = {
    "processor_model": "CPUModel",
    "product_name": "Model",
    "core_count": "No.ofCores",
    "thread_count": "Threads",
    "boost_clock": "CPUMaxMHz",
    "base_clock": "BaseClock",
    "l3_cache": "L3Cache",
    "tdp": "TDP",
    "socket": "CPUSocket",
}

EXPORT_VERSION_FORMAT = "catalog-export-v1"
CHANGELOG_HEADERS: tuple[str, ...] = (
    "action",
    "proposal_id",
    "run_id",
    "sku",
    "model",
    "column",
    "old_value",
    "new_value",
    "evidence_snippet",
    "source_url",
    "snapshot_hash",
    "approver",
    "approval_timestamp",
    "decision_id",
)


class CatalogProposalError(Exception):
    """Structured error for catalog proposal/review/export operations."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso_timestamp(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return str(value)


def ensure_catalog_proposal_indexes(database: Database) -> None:
    proposals = database[CATALOG_PROPOSALS_COLLECTION]
    proposals.create_index("proposal_id", unique=True)
    proposals.create_index("proposal_key", unique=True)
    proposals.create_index(
        [("run_id", ASCENDING), ("model", ASCENDING), ("field", ASCENDING)],
        unique=True,
    )
    proposals.create_index([("run_id", ASCENDING), ("review_status", ASCENDING)])
    proposals.create_index([("run_id", ASCENDING), ("proposal_type", ASCENDING)])

    decisions = database[CATALOG_DECISIONS_COLLECTION]
    decisions.create_index("decision_id", unique=True)
    decisions.create_index("proposal_id")
    decisions.create_index(
        [("request_id", ASCENDING), ("proposal_id", ASCENDING)],
        unique=True,
    )
    decisions.create_index(
        [("proposal_id", ASCENDING), ("decision_version", ASCENDING)],
        unique=True,
    )

    exports = database[CATALOG_EXPORTS_COLLECTION]
    exports.create_index("export_id", unique=True)
    exports.create_index("version", unique=True)
    exports.create_index([("created_at", DESCENDING)])


def _proposal_key(
    *,
    run_id: str,
    model: str,
    field: str,
) -> str:
    """Idempotent identity key strictly scoped to (run_id, model, field)."""
    payload = json.dumps(
        {
            "run_id": run_id,
            "model": clean_display_text(model).casefold(),
            "field": field.strip().casefold(),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return "cprop-" + hashlib.sha256(payload).hexdigest()[:16]


def _verify_snippet_in_snapshot(
    database: Database,
    *,
    source_url: str,
    snapshot_hash: str,
    snippet: str,
) -> tuple[bool, str | None, str | None]:
    """Verify that the supporting snippet appears verbatim in the stored snapshot."""
    if not snippet or not snippet.strip():
        return False, None, "missing_evidence_snippet"
    query: dict[str, Any] = {"fetch_status": "success"}
    if snapshot_hash:
        query["content_hash"] = snapshot_hash
    if source_url:
        query["canonical_url"] = source_url
    snapshot = database[SNAPSHOT_COLLECTION].find_one(
        query,
        {"snapshot_id": 1, "cleaned_page_text": 1},
    )
    if snapshot is None and snapshot_hash:
        snapshot = database[SNAPSHOT_COLLECTION].find_one(
            {"content_hash": snapshot_hash, "fetch_status": "success"},
            {"snapshot_id": 1, "cleaned_page_text": 1},
        )
    if snapshot is None:
        return False, None, "snapshot_not_found"
    page_text = str(snapshot.get("cleaned_page_text") or "")
    normalized_snippet = normalize_text(snippet)
    if snippet not in page_text and normalized_snippet not in normalize_text(page_text):
        return False, str(snapshot.get("snapshot_id") or ""), "evidence_not_in_snapshot"
    return True, str(snapshot.get("snapshot_id") or ""), None


def _build_proposal_from_finding(
    database: Database,
    finding: dict[str, Any],
    *,
    run_id: str,
    verify_evidence: bool = True,
) -> tuple[dict[str, Any] | None, str | None]:
    category = str(finding.get("category") or "")
    if category == CATEGORY_EXISTING_CHANGED:
        proposal_type = PROPOSAL_TYPE_UPDATE
        proposal_label = PROPOSAL_LABEL_UPDATE
    elif category == CATEGORY_NEW_PRODUCT:
        proposal_type = PROPOSAL_TYPE_ADD
        proposal_label = PROPOSAL_LABEL_ADD
    else:
        return None, None

    model = clean_display_text(finding.get("model") or "")
    model_key, key_reason = sku_identity_key(model)
    if model_key is None:
        return None, f"unverifiable_sku:{key_reason}"

    source_url = str(finding.get("source_url") or "")
    snapshot_hash = str(finding.get("snapshot_hash") or "")
    snippet = str(finding.get("evidence_snippet") or "")
    field = str(finding.get("field") or "")
    old_value = finding.get("old_value")
    new_value = finding.get("new_value")

    if not snippet.strip():
        return None, "missing_evidence_snippet"

    snapshot_id: str | None = None
    if verify_evidence:
        ok, snapshot_id, error = _verify_snippet_in_snapshot(
            database,
            source_url=source_url,
            snapshot_hash=snapshot_hash,
            snippet=snippet,
        )
        if not ok:
            return None, error

    proposal_value = (
        clean_display_text(new_value) if proposal_type == PROPOSAL_TYPE_ADD else new_value
    )
    if proposal_type == PROPOSAL_TYPE_UPDATE and (
        new_value is None or str(new_value).strip() == ""
    ):
        return None, "missing_proposed_value"

    key = _proposal_key(run_id=run_id, model=model, field=field)
    document: dict[str, Any] = {
        "proposal_id": key,
        "proposal_key": key,
        "run_id": run_id,
        "proposal_type": proposal_type,
        "proposal_label": proposal_label,
        "requires_sme_approval": True,
        "category": category,
        "list_type": str(finding.get("list_type") or "CPU"),
        "sku": model_key.upper(),
        "model": model,
        "field": field,
        "reference_column": FINDING_FIELD_TO_REFERENCE_COLUMN.get(field, field),
        "old_value": "" if old_value is None else old_value,
        "proposed_value": proposal_value,
        "source_url": source_url,
        "snapshot_hash": snapshot_hash,
        "snapshot_id": snapshot_id,
        "evidence_snippet": snippet,
        "evidence_verified": verify_evidence,
        "reason": str(finding.get("reason") or ""),
        "candidate_suggestions": list(finding.get("candidate_suggestions") or []),
        "review_status": STATUS_PENDING,
        "proposal_version": 1,
        "reviewed_at": None,
        "reviewed_by": None,
        "latest_decision_id": None,
    }
    return document, None


def generate_proposals_for_run(
    database: Database,
    run_id: str,
    *,
    dry_run: bool = False,
    verify_evidence: bool = True,
) -> dict[str, Any]:
    """Generate pending proposals from a persisted catalog run's findings.

    Idempotent by ``(run_id, model, field)``. When ``dry_run=True`` no writes occur.
    """
    run = database[CATALOG_RUNS_COLLECTION].find_one(
        {"run_id": run_id},
        {"run_id": 1},
    )
    if run is None:
        raise CatalogProposalError(404, f"Catalog run {run_id!r} was not found.")

    findings = list(
        database[CATALOG_FINDINGS_COLLECTION]
        .find(
            {
                "run_id": run_id,
                "category": {"$in": [CATEGORY_EXISTING_CHANGED, CATEGORY_NEW_PRODUCT]},
            }
        )
        .sort([("finding_index", ASCENDING)])
    )

    if not dry_run:
        ensure_catalog_proposal_indexes(database)

    now = _utc_now()
    proposals_col = database[CATALOG_PROPOSALS_COLLECTION]
    candidates: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    created = 0
    existing = 0

    for finding in findings:
        proposal, skip_reason = _build_proposal_from_finding(
            database,
            finding,
            run_id=run_id,
            verify_evidence=verify_evidence,
        )
        if proposal is None:
            if skip_reason:
                skipped.append(
                    {
                        "model": str(finding.get("model") or ""),
                        "field": str(finding.get("field") or ""),
                        "reason": skip_reason,
                    }
                )
            continue
        pkey = proposal["proposal_key"]
        if pkey in seen_keys:
            existing += 1
            continue
        seen_keys.add(pkey)
        candidates.append(proposal)
        already = (
            proposals_col.find_one(
                {"proposal_key": pkey},
                {"proposal_id": 1},
            )
            is not None
        )
        if already:
            existing += 1
            continue
        if not dry_run:
            to_insert = dict(proposal)
            to_insert["created_at"] = now
            to_insert["updated_at"] = now
            proposals_col.insert_one(to_insert)
        created += 1

    update_count = sum(
        1 for item in candidates if item["proposal_type"] == PROPOSAL_TYPE_UPDATE
    )
    add_count = sum(
        1 for item in candidates if item["proposal_type"] == PROPOSAL_TYPE_ADD
    )
    return {
        "run_id": run_id,
        "dry_run": dry_run,
        "total_candidates": len(candidates),
        "update_count": update_count,
        "add_count": add_count,
        "created": created,
        "existing": existing,
        "skipped": skipped,
        "proposals": [
            {key: value for key, value in item.items() if key != "_id"}
            for item in candidates
        ],
    }


def list_catalog_proposals(
    database: Database,
    *,
    run_id: str | None = None,
    review_status: str | None = None,
    proposal_type: str | None = None,
    list_type: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    query: dict[str, Any] = {}
    if run_id:
        query["run_id"] = run_id
    if review_status:
        query["review_status"] = review_status
    if proposal_type:
        query["proposal_type"] = proposal_type
    if list_type:
        query["list_type"] = list_type
    collection = database[CATALOG_PROPOSALS_COLLECTION]
    total = collection.count_documents(query)
    rows = []
    for doc in (
        collection.find(query, {"_id": 0})
        .sort([("proposal_type", DESCENDING), ("sku", ASCENDING), ("field", ASCENDING)])
        .skip(max(offset, 0))
        .limit(max(1, min(limit, 500)))
    ):
        rows.append(dict(doc))
    return rows, total


def record_catalog_proposal_decision(
    database: Database,
    *,
    proposal_id: str,
    action: str,
    reviewer_id: str,
    request_id: str,
    expected_version: int,
    reason: str | None = None,
) -> dict[str, Any]:
    """Record an append-only SME decision on a catalog proposal."""
    if action not in SUPPORTED_ACTIONS:
        raise CatalogProposalError(422, "Unsupported review action.")
    reviewer = (reviewer_id or "").strip()
    if not reviewer:
        raise CatalogProposalError(422, "reviewer_id must not be blank.")
    req_id = (request_id or "").strip()
    if not req_id:
        raise CatalogProposalError(422, "request_id must not be blank.")
    cleaned_reason = (reason or "").strip() or None
    if action in _REASON_REQUIRED_ACTIONS and cleaned_reason is None:
        raise CatalogProposalError(
            422,
            "A reason is required when rejecting or requesting changes.",
        )

    ensure_catalog_proposal_indexes(database)
    decisions = database[CATALOG_DECISIONS_COLLECTION]
    proposals = database[CATALOG_PROPOSALS_COLLECTION]

    prior_req = decisions.find_one(
        {"request_id": req_id, "proposal_id": proposal_id},
        {"_id": 0},
    )
    if prior_req is not None:
        current = proposals.find_one({"proposal_id": proposal_id}, {"_id": 0})
        return {"decision": dict(prior_req), "proposal": dict(current or {}), "idempotent": True}

    proposal = proposals.find_one({"proposal_id": proposal_id})
    if proposal is None:
        raise CatalogProposalError(404, f"Catalog proposal {proposal_id!r} was not found.")
    current_version = int(proposal.get("proposal_version") or 1)
    if current_version != expected_version:
        raise CatalogProposalError(
            409,
            f"Proposal version conflict: expected {expected_version}, current {current_version}.",
        )
    if proposal.get("review_status") in _TERMINAL_STATUSES:
        raise CatalogProposalError(
            409,
            f"Proposal is already in terminal status {proposal.get('review_status')!r}.",
        )

    now = _utc_now()
    next_version = current_version + 1
    new_status = _ACTION_TO_STATUS[action]
    decision_id = f"cdec-{uuid4()}"
    decision_doc = {
        "decision_id": decision_id,
        "proposal_id": proposal_id,
        "run_id": proposal.get("run_id"),
        "action": action,
        "previous_status": proposal.get("review_status"),
        "new_status": new_status,
        "decision_version": next_version,
        "reviewer_id": reviewer,
        "reason": cleaned_reason,
        "request_id": req_id,
        "decided_at": now,
    }
    update_result = proposals.update_one(
        {"proposal_id": proposal_id, "proposal_version": current_version},
        {
            "$set": {
                "review_status": new_status,
                "proposal_version": next_version,
                "reviewed_at": now,
                "reviewed_by": reviewer,
                "latest_decision_id": decision_id,
                "updated_at": now,
            }
        },
    )
    if update_result.matched_count == 0:
        raise CatalogProposalError(409, "Proposal was updated concurrently.")
    decisions.insert_one(dict(decision_doc))
    updated = proposals.find_one({"proposal_id": proposal_id}, {"_id": 0})
    return {
        "decision": decision_doc,
        "proposal": dict(updated or {}),
        "idempotent": False,
    }


def _next_export_version(database: Database) -> int:
    latest = database[CATALOG_EXPORTS_COLLECTION].find_one(
        {},
        {"version": 1},
        sort=[("version", DESCENDING)],
    )
    return int(latest["version"]) + 1 if latest and isinstance(latest.get("version"), int) else 1


def generate_aws_proposals_for_run(
    database: Database,
    run_id: str,
    findings: list[dict[str, Any]],
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Generate pending SME proposals from AWS EC2 instanceType findings.

    Idempotent by ``(run_id, model, field)``. Never auto-approves.
    """
    if not dry_run:
        ensure_catalog_proposal_indexes(database)
    now = _utc_now()
    proposals_col = database[CATALOG_PROPOSALS_COLLECTION]
    candidates: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    created = 0
    existing = 0

    for finding in findings:
        category = str(finding.get("category") or "")
        if category == CATEGORY_EXISTING_CHANGED:
            proposal_type = PROPOSAL_TYPE_UPDATE
            proposal_label = PROPOSAL_LABEL_UPDATE
        elif category == CATEGORY_NEW_PRODUCT:
            proposal_type = PROPOSAL_TYPE_ADD
            proposal_label = PROPOSAL_LABEL_ADD
        else:
            continue
        model = str(finding.get("model") or "").strip()
        field = str(finding.get("field") or "").strip()
        snippet = str(finding.get("evidence_snippet") or "").strip()
        if not model or not field or not snippet:
            continue
        pkey = _proposal_key(run_id=run_id, model=model, field=field)
        if pkey in seen_keys:
            existing += 1
            continue
        seen_keys.add(pkey)
        proposal = {
            "proposal_id": pkey,
            "proposal_key": pkey,
            "run_id": run_id,
            "proposal_type": proposal_type,
            "proposal_label": proposal_label,
            "requires_sme_approval": True,
            "category": category,
            "list_type": str(finding.get("list_type") or "Cloud instance"),
            "sku": model,
            "model": model,
            "field": field,
            "reference_column": field,
            "old_value": "" if finding.get("old_value") is None else str(finding.get("old_value")),
            "proposed_value": "" if finding.get("new_value") is None else str(finding.get("new_value")),
            "source_url": str(finding.get("source_url") or ""),
            "snapshot_hash": str(finding.get("snapshot_hash") or ""),
            "snapshot_id": None,
            "evidence_snippet": snippet,
            "evidence_verified": True,
            "reason": str(finding.get("reason") or ""),
            "candidate_suggestions": [],
            "review_status": STATUS_PENDING,
            "proposal_version": 1,
            "reviewed_at": None,
            "reviewed_by": None,
            "latest_decision_id": None,
        }
        candidates.append(proposal)
        if proposals_col.find_one({"proposal_key": pkey}, {"proposal_id": 1}) is not None:
            existing += 1
            continue
        if not dry_run:
            to_insert = dict(proposal)
            to_insert["created_at"] = now
            to_insert["updated_at"] = now
            proposals_col.insert_one(to_insert)
        created += 1

    update_count = sum(1 for item in candidates if item["proposal_type"] == PROPOSAL_TYPE_UPDATE)
    add_count = sum(1 for item in candidates if item["proposal_type"] == PROPOSAL_TYPE_ADD)
    return {
        "run_id": run_id,
        "dry_run": dry_run,
        "total_candidates": len(candidates),
        "update_count": update_count,
        "add_count": add_count,
        "created": created,
        "existing": existing,
        "skipped": [],
        "proposals": candidates,
    }


def _validate_approved_proposal_for_export(
    database: Database,
    proposal: dict[str, Any],
) -> tuple[bool, str | None, dict[str, Any] | None]:
    """Re-validate an approved proposal's decision and stored evidence."""
    decision_id = proposal.get("latest_decision_id")
    if not decision_id:
        return False, "missing_decision_record", None
    decision = database[CATALOG_DECISIONS_COLLECTION].find_one(
        {"decision_id": decision_id, "proposal_id": proposal.get("proposal_id")},
        {"_id": 0},
    )
    if decision is None or decision.get("action") != ACTION_APPROVE:
        return False, "invalid_or_missing_approve_decision", None
    if int(decision.get("decision_version") or 0) != int(proposal.get("proposal_version") or -1):
        return False, "decision_version_mismatch", decision
    if str(proposal.get("list_type") or "") == "Cloud instance":
        finding = database[CATALOG_FINDINGS_COLLECTION].find_one(
            {
                "run_id": proposal.get("run_id"),
                "model": proposal.get("model"),
                "field": proposal.get("field"),
                "snapshot_hash": proposal.get("snapshot_hash"),
            },
            {"_id": 0, "evidence_snippet": 1},
        )
        if finding is None or not str(finding.get("evidence_snippet") or "").strip():
            return False, "stale_finding_evidence:finding_not_found", decision
        return True, None, decision
    ok, _snap_id, snap_err = _verify_snippet_in_snapshot(
        database,
        source_url=str(proposal.get("source_url") or ""),
        snapshot_hash=str(proposal.get("snapshot_hash") or ""),
        snippet=str(proposal.get("evidence_snippet") or ""),
    )
    if not ok:
        return False, f"stale_snapshot_evidence:{snap_err}", decision
    return True, None, decision


def export_approved_catalog_masterlist(
    database: Database,
    *,
    run_id: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Build a versioned CPU list copy with ONLY SME-approved proposals applied.

    Re-validates every approved proposal against its stored snapshot and
    decision record, blocks stale or conflicting items, and never modifies
    original ``uploaded_entries``.
    """
    reference_entries = load_amd_cpu_reference_entries(database)
    records: list[dict[str, Any]] = []
    by_sku: dict[str, list[dict[str, Any]]] = {}
    for entry in reference_entries:
        original = copy.deepcopy(entry.get("original_fields") or {})
        records.append(original)
        sku_text = str(original.get("CPUModel") or entry.get("product_key") or "").strip()
        key, _reason = sku_identity_key(sku_text)
        if key is not None:
            by_sku.setdefault(key, []).append(original)

    query: dict[str, Any] = {}
    if run_id:
        query["run_id"] = run_id
    all_proposals = list(
        database[CATALOG_PROPOSALS_COLLECTION]
        .find(query, {"_id": 0})
        .sort([("proposal_type", DESCENDING), ("sku", ASCENDING), ("field", ASCENDING)])
    )

    approved = [p for p in all_proposals if p.get("review_status") == STATUS_APPROVED]
    ignored_pending = sum(1 for p in all_proposals if p.get("review_status") == STATUS_PENDING)
    ignored_rejected = sum(1 for p in all_proposals if p.get("review_status") == STATUS_REJECTED)
    ignored_changes = sum(
        1 for p in all_proposals if p.get("review_status") == STATUS_NEEDS_CHANGES
    )

    # Detect conflicting approved proposals targeting the same (sku, field).
    approved_by_target: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for proposal in approved:
        sku = str(proposal.get("sku") or "")
        key, _ = sku_identity_key(sku)
        if key is None:
            continue
        target_key = (key, str(proposal.get("field") or "").casefold())
        approved_by_target.setdefault(target_key, []).append(proposal)
    conflicting_targets = {
        tk
        for tk, items in approved_by_target.items()
        if len({normalize_text(i.get("proposed_value")) for i in items}) > 1
    }

    applied: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    for proposal in approved:
        sku = str(proposal.get("sku") or "")
        key, key_reason = sku_identity_key(sku)
        if key is None:
            conflicts.append({"proposal_id": proposal["proposal_id"], "reason": f"invalid_sku:{key_reason}"})
            continue
        target_key = (key, str(proposal.get("field") or "").casefold())
        if target_key in conflicting_targets:
            conflicts.append({"proposal_id": proposal["proposal_id"], "reason": "conflicting_approved_proposals"})
            continue

        valid, invalid_reason, decision = _validate_approved_proposal_for_export(database, proposal)
        if not valid:
            conflicts.append({"proposal_id": proposal["proposal_id"], "reason": invalid_reason})
            continue
        approval_ts = _iso_timestamp((decision or {}).get("decided_at") or proposal.get("reviewed_at"))
        approver = str((decision or {}).get("reviewer_id") or proposal.get("reviewed_by") or "")

        if proposal.get("proposal_type") == PROPOSAL_TYPE_UPDATE:
            targets = by_sku.get(key, [])
            if not targets:
                conflicts.append({"proposal_id": proposal["proposal_id"], "reason": "reference_sku_not_found"})
                continue
            target_col = str(proposal.get("reference_column") or proposal.get("field") or "")
            for target in targets:
                mapped = map_entry_fields(target)
                field_key = str(proposal.get("field") or "")
                col_name = mapped[field_key][0] if field_key in mapped else target_col
                current_val = target.get(col_name)
                expected_old = proposal.get("old_value")
                if normalize_text(current_val) != normalize_text(expected_old):
                    conflicts.append(
                        {
                            "proposal_id": proposal["proposal_id"],
                            "reason": "original_value_mismatch",
                            "column": col_name,
                            "current_value": current_val,
                            "expected_old_value": expected_old,
                        }
                    )
                    continue
                target[col_name] = proposal.get("proposed_value")
                applied.append(
                    {
                        "action": PROPOSAL_TYPE_UPDATE,
                        "proposal_id": proposal["proposal_id"],
                        "run_id": str(proposal.get("run_id") or ""),
                        "proposal_type": PROPOSAL_TYPE_UPDATE,
                        "sku": sku,
                        "model": clean_display_text(proposal.get("model") or ""),
                        "column": col_name,
                        "old_value": current_val,
                        "new_value": proposal.get("proposed_value"),
                        "evidence_snippet": str(proposal.get("evidence_snippet") or ""),
                        "decision_id": str(proposal.get("latest_decision_id") or ""),
                        "reviewer_id": approver,
                        "approver": approver,
                        "approval_timestamp": approval_ts,
                        "source_url": str(proposal.get("source_url") or ""),
                        "snapshot_hash": str(proposal.get("snapshot_hash") or ""),
                    }
                )
        elif proposal.get("proposal_type") == PROPOSAL_TYPE_ADD:
            if key in by_sku:
                conflicts.append({"proposal_id": proposal["proposal_id"], "reason": "sku_already_exists"})
                continue
            new_row = {
                "CPUModel": sku,
                "Model": clean_display_text(proposal.get("model") or ""),
                "CPUManufacturer": "AMD",
                "Source URL": str(proposal.get("source_url") or ""),
            }
            records.append(new_row)
            by_sku.setdefault(key, []).append(new_row)
            applied.append(
                {
                    "action": PROPOSAL_TYPE_ADD,
                    "proposal_id": proposal["proposal_id"],
                    "run_id": str(proposal.get("run_id") or ""),
                    "proposal_type": PROPOSAL_TYPE_ADD,
                    "sku": sku,
                    "model": new_row["Model"],
                    "column": "CPUModel",
                    "old_value": "",
                    "new_value": new_row["Model"],
                    "evidence_snippet": str(proposal.get("evidence_snippet") or ""),
                    "decision_id": str(proposal.get("latest_decision_id") or ""),
                    "reviewer_id": approver,
                    "approver": approver,
                    "approval_timestamp": approval_ts,
                    "source_url": str(proposal.get("source_url") or ""),
                    "snapshot_hash": str(proposal.get("snapshot_hash") or ""),
                }
            )

    records.sort(
        key=lambda r: (
            str(r.get("CPUModel") or "").casefold(),
            str(r.get("CPUModel") or ""),
            str(r.get("Source URL") or ""),
        )
    )
    applied.sort(
        key=lambda a: (
            str(a.get("action") or ""),
            str(a.get("sku") or "").casefold(),
            str(a.get("column") or ""),
            str(a.get("proposal_id") or ""),
        )
    )

    version = _next_export_version(database)
    content_bytes = json.dumps(
        {
            "format": EXPORT_VERSION_FORMAT,
            "version": version,
            "records": records,
            "applied": applied,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")
    content_hash = hashlib.sha256(content_bytes).hexdigest()

    export_id = f"cexp-v{version}-{content_hash[:12]}"
    result = {
        "export_id": export_id,
        "format_version": EXPORT_VERSION_FORMAT,
        "version": version,
        "run_id": run_id,
        "dry_run": dry_run,
        "record_count": len(records),
        "applied_count": len(applied),
        "conflict_count": len(conflicts),
        "pending_ignored": ignored_pending,
        "rejected_ignored": ignored_rejected,
        "needs_changes_ignored": ignored_changes,
        "content_hash": content_hash,
        "applied": applied,
        "conflicts": conflicts,
        "records": records,
    }
    if not dry_run:
        ensure_catalog_proposal_indexes(database)
        doc = {k: v for k, v in result.items() if k != "records"}
        doc["created_at"] = _utc_now()
        database[CATALOG_EXPORTS_COLLECTION].insert_one(doc)
    return result


def render_versioned_export_xlsx(exported: dict[str, Any]) -> bytes:
    """Render byte-deterministic versioned MasterList XLSX with Changelog sheet."""
    workbook = _create_workbook()

    info = workbook.active
    info.title = "Export Info"
    info.append(["key", "value"])
    for key in (
        "export_id",
        "format_version",
        "version",
        "run_id",
        "content_hash",
        "record_count",
        "applied_count",
        "conflict_count",
        "pending_ignored",
        "rejected_ignored",
        "needs_changes_ignored",
    ):
        info.append([key, _xlsx_cell_value(exported.get(key, ""))])

    records = exported.get("records") or []
    headers: list[str] = []
    seen_headers: set[str] = set()
    for row in records:
        if isinstance(row, dict):
            for key in row:
                if key not in seen_headers:
                    seen_headers.add(key)
                    headers.append(key)
    data_sheet = workbook.create_sheet("MasterList")
    data_sheet.append(headers)
    for row in records:
        data_sheet.append([_xlsx_cell_value(row.get(col, "")) for col in headers])

    changelog = workbook.create_sheet("Changelog")
    changelog.append(list(CHANGELOG_HEADERS))
    for item in exported.get("applied") or []:
        changelog.append([_xlsx_cell_value(item.get(col, "")) for col in CHANGELOG_HEADERS])

    conflicts_sheet = workbook.create_sheet("Blocked Conflicts")
    conflicts_sheet.append(["proposal_id", "reason", "column", "current_value", "expected_old_value"])
    for item in exported.get("conflicts") or []:
        conflicts_sheet.append(
            [
                _xlsx_cell_value(item.get("proposal_id", "")),
                _xlsx_cell_value(item.get("reason", "")),
                _xlsx_cell_value(item.get("column", "")),
                _xlsx_cell_value(item.get("current_value", "")),
                _xlsx_cell_value(item.get("expected_old_value", "")),
            ]
        )

    buffer = BytesIO()
    workbook.save(buffer)
    return _normalize_xlsx_bytes(buffer.getvalue())


def write_versioned_export_xlsx(
    output_path: str | Path,
    exported: dict[str, Any],
) -> tuple[str, str]:
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    raw = render_versioned_export_xlsx(exported)
    target.write_bytes(raw)
    return str(target), hashlib.sha256(raw).hexdigest()


__all__ = [
    "ACTION_APPROVE",
    "ACTION_REJECT",
    "ACTION_REQUEST_CHANGES",
    "CATALOG_DECISIONS_COLLECTION",
    "CATALOG_EXPORTS_COLLECTION",
    "CATALOG_PROPOSALS_COLLECTION",
    "CHANGELOG_HEADERS",
    "CatalogProposalError",
    "EXPORT_VERSION_FORMAT",
    "FINDING_FIELD_TO_REFERENCE_COLUMN",
    "PROPOSAL_LABEL_ADD",
    "PROPOSAL_LABEL_UPDATE",
    "PROPOSAL_TYPE_ADD",
    "PROPOSAL_TYPE_UPDATE",
    "STATUS_APPROVED",
    "STATUS_NEEDS_CHANGES",
    "STATUS_PENDING",
    "STATUS_REJECTED",
    "ensure_catalog_proposal_indexes",
    "export_approved_catalog_masterlist",
    "generate_proposals_for_run",
    "list_catalog_proposals",
    "record_catalog_proposal_decision",
    "render_versioned_export_xlsx",
    "write_versioned_export_xlsx",
]
