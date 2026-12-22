"""SME review workflow, append-only decisions, and derived review groups."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from pymongo import ASCENDING
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError, OperationFailure, PyMongoError

from .masterlist_upload_store import UPLOAD_BATCH_COLLECTION
from .proposal_service import (
    PROPOSAL_COLLECTION,
    REVIEW_STATUS_PENDING,
    ensure_proposal_indexes,
)
from .spec_extraction.units import (
    extract_sku_tokens,
    normalize_text,
    parse_attribute_value,
)


DECISION_COLLECTION = "decisions"
REVIEW_GROUP_COLLECTION = "review_groups"

REVIEW_STATUS_APPROVED = "approved"
REVIEW_STATUS_REJECTED = "rejected"
REVIEW_STATUS_NEEDS_CHANGES = "needs_changes"
REVIEW_STATUS_MIXED = "mixed"

ACTION_APPROVE = "APPROVE"
ACTION_REJECT = "REJECT"
ACTION_REQUEST_CHANGES = "REQUEST_CHANGES"

SUPPORTED_ACTIONS = (ACTION_APPROVE, ACTION_REJECT, ACTION_REQUEST_CHANGES)
_ACTION_TO_STATUS = {
    ACTION_APPROVE: REVIEW_STATUS_APPROVED,
    ACTION_REJECT: REVIEW_STATUS_REJECTED,
    ACTION_REQUEST_CHANGES: REVIEW_STATUS_NEEDS_CHANGES,
}
_REASON_REQUIRED_ACTIONS = {ACTION_REJECT, ACTION_REQUEST_CHANGES}
_TERMINAL_STATUSES = {REVIEW_STATUS_APPROVED, REVIEW_STATUS_REJECTED}
_REVIEW_STATE_KEYS = (
    "review_status",
    "reviewed_at",
    "reviewed_by",
    "latest_decision_id",
    "updated_at",
)
_TRANSACTION_UNSUPPORTED_CODES = {20, 134, 251, 263}
_WRITE_CONFLICT_CODE = 112


class ReviewError(Exception):
    """Structured review workflow error mapped to an HTTP response."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def ensure_review_indexes(database: Database) -> None:
    ensure_proposal_indexes(database)
    decisions = database[DECISION_COLLECTION]
    groups = database[REVIEW_GROUP_COLLECTION]

    decisions.create_index("decision_id", unique=True)
    decisions.create_index(
        [("request_id", ASCENDING), ("proposal_id", ASCENDING)],
        unique=True,
    )
    decisions.create_index(
        [("proposal_id", ASCENDING), ("decision_version", ASCENDING)],
        unique=True,
    )
    decisions.create_index("proposal_id")
    decisions.create_index("batch_id")
    decisions.create_index([("batch_id", ASCENDING), ("action", ASCENDING)])
    decisions.create_index("group_id", sparse=True)
    decisions.create_index("group_decision_id", sparse=True)

    groups.create_index("group_id", unique=True)
    groups.create_index("batch_id")
    groups.create_index([("batch_id", ASCENDING), ("group_status", ASCENDING)])
    groups.create_index("group_status")


def _clean_optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _validate_decision_request(
    *,
    action: str,
    reviewer_id: str,
    reason: str | None,
    request_id: str,
) -> tuple[str, str, str | None]:
    if action not in SUPPORTED_ACTIONS:
        raise ReviewError(422, "Unsupported review action.")
    reviewer = _clean_optional_text(reviewer_id)
    if reviewer is None:
        raise ReviewError(422, "reviewer_id must not be blank.")
    request = _clean_optional_text(request_id)
    if request is None:
        raise ReviewError(422, "request_id must not be blank.")
    cleaned_reason = _clean_optional_text(reason)
    if action in _REASON_REQUIRED_ACTIONS and cleaned_reason is None:
        raise ReviewError(
            422,
            "A reason is required when rejecting or requesting changes.",
        )
    return action, reviewer, cleaned_reason


def _public_proposal(proposal: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in proposal.items() if key != "_id"}


def _normalized_group_value(field_path: str, value: Any) -> str | None:
    if value is None:
        return None
    if field_path:
        parsed = parse_attribute_value(field_path, value)
        if parsed is not None:
            return str(parsed.normalized_value)
    normalized = normalize_text(value)
    return normalized or None


def _sku_tokens_for(proposal: dict[str, Any]) -> list[str]:
    tokens = set(extract_sku_tokens(str(proposal.get("product_key") or "")))
    evidence = proposal.get("evidence")
    if isinstance(evidence, dict):
        for key in ("entry_sku_tokens", "page_sku_tokens"):
            values = evidence.get(key)
            if isinstance(values, (list, tuple, set)):
                tokens.update(
                    str(value).casefold() for value in values if value
                )
    return sorted(tokens)


def _token_list(evidence: dict[str, Any], key: str) -> list[str]:
    values = evidence.get(key)
    if not isinstance(values, (list, tuple, set)):
        return []
    return sorted(str(value).casefold() for value in values if value)


def _group_key(proposal: dict[str, Any]) -> dict[str, Any]:
    field_path = str(proposal.get("field_path") or "")
    evidence = proposal.get("evidence")
    if not isinstance(evidence, dict):
        evidence = {}
    evidence_context = {
        "source_url": proposal.get("source_url"),
        "snapshot_id": proposal.get("snapshot_id"),
        "parser_version": proposal.get("parser_version"),
        "evidence_reference": proposal.get("evidence_reference"),
        "verification_reason": proposal.get("verification_reason")
        or evidence.get("verification_reason"),
        "evidence_verified": bool(evidence.get("verified")),
        "evidence_reason": evidence.get("reason"),
        "extraction_method": evidence.get("extraction_method"),
        "supporting_text": evidence.get("supporting_text"),
        "page_sku_tokens": _token_list(evidence, "page_sku_tokens"),
        "entry_sku_tokens": _token_list(evidence, "entry_sku_tokens"),
    }
    product_key = normalize_text(str(proposal.get("product_key") or ""))
    return {
        "batch_id": proposal.get("batch_id"),
        "list_type": proposal.get("list_type"),
        "field_path": field_path,
        "normalized_original_value": _normalized_group_value(
            field_path,
            proposal.get("original_value"),
        ),
        "proposed_value": _normalized_group_value(
            field_path,
            proposal.get("proposed_value"),
        ),
        "comparison_status": proposal.get("comparison_status"),
        "product_key": product_key or None,
        "sku_tokens": _sku_tokens_for(proposal),
        "evidence_context": evidence_context,
    }


def _group_fingerprint(key: dict[str, Any]) -> str:
    canonical = json.dumps(
        key,
        sort_keys=True,
        default=str,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _group_id_for(fingerprint: str) -> str:
    return f"rg-{fingerprint[:32]}"


def _evidence_summary(proposal: dict[str, Any]) -> dict[str, Any]:
    evidence = proposal.get("evidence")
    if not isinstance(evidence, dict):
        evidence = {}
    return {
        "attribute": evidence.get("attribute", proposal.get("field_path")),
        "verified": evidence.get("verified"),
        "source_url": proposal.get("source_url"),
        "snapshot_id": proposal.get("snapshot_id"),
        "parser_version": proposal.get("parser_version"),
        "evidence_reference": proposal.get("evidence_reference"),
        "verification_reason": proposal.get("verification_reason")
        or evidence.get("verification_reason"),
        "supporting_text": evidence.get("supporting_text"),
        "extraction_method": evidence.get("extraction_method"),
        "extraction_timestamp": evidence.get("extraction_timestamp"),
        "page_sku_tokens": _token_list(evidence, "page_sku_tokens"),
        "entry_sku_tokens": _token_list(evidence, "entry_sku_tokens"),
        "sku_tokens": _sku_tokens_for(proposal),
    }


def _public_group(group: dict[str, Any]) -> dict[str, Any]:
    result = {
        key: value
        for key, value in group.items()
        if key not in {"_id", "group_fingerprint", "group_key"}
    }
    result["review_status"] = group.get("group_status")
    result["affected_proposal_count"] = group.get("affected_record_count")
    return result


def _derived_group_status(statuses: set[str]) -> str:
    if len(statuses) == 1:
        return next(iter(statuses))
    if REVIEW_STATUS_PENDING in statuses:
        return REVIEW_STATUS_PENDING
    return REVIEW_STATUS_MIXED


def sync_review_groups(
    database: Database,
    batch_id: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Derive review groups for a batch and persist them idempotently."""
    timestamp = now or _utc_now()
    ensure_review_indexes(database)
    proposals_collection = database[PROPOSAL_COLLECTION]
    groups_collection = database[REVIEW_GROUP_COLLECTION]
    proposals = list(
        proposals_collection.find({"batch_id": batch_id}, {"_id": 0})
    )

    grouped: dict[str, dict[str, Any]] = {}
    for proposal in proposals:
        key = _group_key(proposal)
        fingerprint = _group_fingerprint(key)
        group_id = _group_id_for(fingerprint)
        bucket = grouped.setdefault(
            group_id,
            {
                "fingerprint": fingerprint,
                "key": key,
                "proposals": [],
            },
        )
        bucket["proposals"].append(proposal)

    created = 0
    updated = 0
    for group_id, bucket in grouped.items():
        members = sorted(
            bucket["proposals"],
            key=lambda item: (
                item.get("row_number") if item.get("row_number") is not None else 0,
                str(item.get("uploaded_entry_id") or ""),
                str(item.get("proposal_id") or ""),
            ),
        )
        proposal_ids = sorted(str(item["proposal_id"]) for item in members)
        statuses = {
            str(item.get("review_status") or REVIEW_STATUS_PENDING)
            for item in members
        }
        group_status = _derived_group_status(statuses)
        first = members[0]
        key = bucket["key"]
        affected_records = {
            str(item.get("uploaded_entry_id"))
            for item in members
            if item.get("uploaded_entry_id") is not None
        }
        proposal_versions = {
            str(item["proposal_id"]): int(item.get("proposal_version") or 1)
            for item in members
        }
        document = {
            "group_id": group_id,
            "batch_id": batch_id,
            "list_type": first.get("list_type"),
            "field_path": first.get("field_path"),
            "original_value": first.get("original_value"),
            "proposed_value": first.get("proposed_value"),
            "normalized_original_value": key["normalized_original_value"],
            "proposed_value_normalized": key["proposed_value"],
            "comparison_status": first.get("comparison_status"),
            "product_key": first.get("product_key"),
            "sku_tokens": key["sku_tokens"],
            "group_fingerprint": bucket["fingerprint"],
            "evidence_summary": _evidence_summary(first),
            "proposal_ids": proposal_ids,
            "proposal_versions": proposal_versions,
            "affected_record_count": len(affected_records),
            "group_status": group_status,
            "updated_at": timestamp,
        }
        existing = groups_collection.find_one({"group_id": group_id})
        if existing is None:
            groups_collection.insert_one(
                {**document, "created_at": timestamp}
            )
            created += 1
        else:
            groups_collection.update_one(
                {"group_id": group_id},
                {"$set": document},
            )
            updated += 1

    current_ids = set(grouped)
    stale_groups = list(groups_collection.find({"batch_id": batch_id}))
    delete_one = getattr(groups_collection, "delete_one", None)
    if delete_one is not None:
        for stale in stale_groups:
            if str(stale.get("group_id")) not in current_ids:
                delete_one({"_id": stale.get("_id")})

    return {
        "batch_id": batch_id,
        "groups_total": len(grouped),
        "groups_created": created,
        "groups_updated": updated,
    }


def list_review_groups(
    database: Database,
    *,
    batch_id: str | None = None,
    status: str | None = None,
    limit: int,
    offset: int,
) -> dict[str, Any]:
    ensure_review_indexes(database)
    if batch_id is not None:
        batch = database[UPLOAD_BATCH_COLLECTION].find_one(
            {"batch_id": batch_id}
        )
        if not batch:
            raise ReviewError(404, "MasterList batch was not found.")
        sync_review_groups(database, batch_id)

    query: dict[str, Any] = {}
    if batch_id is not None:
        query["batch_id"] = batch_id
    normalized_status = None
    if status is not None:
        normalized_status = status.strip().casefold()
        query["group_status"] = normalized_status

    groups_collection = database[REVIEW_GROUP_COLLECTION]
    total = groups_collection.count_documents(query)
    rows = list(
        groups_collection.find(query, {"_id": 0})
        .sort("group_id", 1)
        .skip(offset)
        .limit(limit)
    )
    return {
        "batch_id": batch_id,
        "status": normalized_status,
        "total": total,
        "limit": limit,
        "offset": offset,
        "groups": [_public_group(row) for row in rows],
    }


def _capture_review_state(
    document: dict[str, Any],
) -> tuple[dict[str, Any], list[str]]:
    present = {
        key: document[key] for key in _REVIEW_STATE_KEYS if key in document
    }
    absent = [key for key in _REVIEW_STATE_KEYS if key not in document]
    return present, absent


def _restore_document_state(
    collection: Any,
    query: dict[str, Any],
    present: dict[str, Any],
    absent: list[str],
) -> bool:
    update: dict[str, Any] = {}
    if present:
        update["$set"] = dict(present)
    if absent:
        update["$unset"] = {key: "" for key in absent}
    if not update:
        return True
    result = collection.update_one(query, update)
    if result is None:
        return False
    matched = getattr(result, "matched_count", None)
    modified = getattr(result, "modified_count", None)
    if matched is not None and matched == 0:
        return False
    if modified is not None and modified == 0:
        return False
    return True


def _decision_for_request(
    database: Database,
    request_id: str,
) -> list[dict[str, Any]]:
    return list(
        database[DECISION_COLLECTION].find(
            {"request_id": request_id},
            {"_id": 0},
        )
    )


def decide_proposal(
    database: Database,
    proposal_id: str,
    *,
    action: str,
    reviewer_id: str,
    reason: str | None,
    expected_proposal_version: int,
    request_id: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    ensure_review_indexes(database)
    action, reviewer, cleaned_reason = _validate_decision_request(
        action=action,
        reviewer_id=reviewer_id,
        reason=reason,
        request_id=request_id,
    )
    if not isinstance(expected_proposal_version, int) or expected_proposal_version < 1:
        raise ReviewError(422, "expected_proposal_version must be a positive integer.")

    proposals = database[PROPOSAL_COLLECTION]
    decisions = database[DECISION_COLLECTION]
    proposal = proposals.find_one({"proposal_id": proposal_id})
    if not proposal:
        raise ReviewError(404, "Proposal was not found.")

    existing_request = _decision_for_request(database, request_id)
    if existing_request:
        if len(existing_request) == 1:
            existing = existing_request[0]
            if (
                existing.get("proposal_id") == proposal_id
                and existing.get("action") == action
                and existing.get("reviewer_id") == reviewer
                and existing.get("proposal_version") == expected_proposal_version
                and existing.get("reason") == cleaned_reason
            ):
                current = proposals.find_one({"proposal_id": proposal_id}) or proposal
                return {
                    **_public_proposal(current),
                    "decision": existing,
                    "idempotent": True,
                }
        raise ReviewError(
            409,
            "request_id was already used for a different decision request.",
        )

    proposal_version = int(proposal.get("proposal_version") or 1)
    current_status = str(
        proposal.get("review_status") or REVIEW_STATUS_PENDING
    )
    if proposal_version != expected_proposal_version:
        raise ReviewError(
            409,
            "Proposal version conflict; reload the proposal and retry.",
        )
    if current_status in _TERMINAL_STATUSES:
        raise ReviewError(
            409,
            "Proposal already has a terminal decision for this version.",
        )
    if current_status != REVIEW_STATUS_PENDING:
        raise ReviewError(
            409,
            "Proposal cannot be decided from its current status; a revised proposal is required first.",
        )

    new_status = _ACTION_TO_STATUS[action]
    decided_at = now or _utc_now()
    decision_id = str(uuid4())
    decision_version = decisions.count_documents({"proposal_id": proposal_id}) + 1
    decision_document = {
        "decision_id": decision_id,
        "proposal_id": proposal_id,
        "proposal_version": proposal_version,
        "batch_id": proposal.get("batch_id"),
        "action": action,
        "reviewer_id": reviewer,
        "reason": cleaned_reason,
        "decided_at": decided_at,
        "previous_status": current_status,
        "new_status": new_status,
        "evidence_reference": proposal.get("evidence_reference"),
        "snapshot_id": proposal.get("snapshot_id"),
        "request_id": request_id,
        "decision_version": decision_version,
    }
    previous_state = _capture_review_state(proposal)
    new_fields = {
        "review_status": new_status,
        "reviewed_at": decided_at,
        "reviewed_by": reviewer,
        "latest_decision_id": decision_id,
        "updated_at": decided_at,
    }
    try:
        result = proposals.update_one(
            {
                "proposal_id": proposal_id,
                "proposal_version": expected_proposal_version,
                "review_status": current_status,
            },
            {"$set": new_fields},
        )
    except PyMongoError as exc:
        raise ReviewError(
            503,
            "Proposal decision could not be applied to storage.",
        ) from exc

    matched = getattr(result, "matched_count", 0) if result is not None else 0
    modified = getattr(result, "modified_count", 0) if result is not None else 0
    if matched == 0 or modified == 0:
        raise ReviewError(
            409,
            "Proposal version or review status conflict; reload the proposal and retry.",
        )

    try:
        decisions.insert_one(decision_document)
    except DuplicateKeyError as exc:
        rollback_ok = _restore_document_state(
            proposals,
            {"proposal_id": proposal_id, "latest_decision_id": decision_id},
            *previous_state,
        )
        if rollback_ok:
            raise ReviewError(
                409,
                "A conflicting decision request was recorded; retry the request.",
            ) from exc
        raise ReviewError(
            503,
            "Decision recording conflicted and automatic rollback failed; manual reconciliation is required.",
        ) from exc
    except PyMongoError as exc:
        rollback_ok = _restore_document_state(
            proposals,
            {"proposal_id": proposal_id, "latest_decision_id": decision_id},
            *previous_state,
        )
        if rollback_ok:
            raise ReviewError(
                503,
                "Decision history could not be recorded; proposal status was restored.",
            ) from exc
        raise ReviewError(
            503,
            "Decision history could not be recorded and automatic rollback failed; manual reconciliation is required.",
        ) from exc

    updated = proposals.find_one({"proposal_id": proposal_id})
    try:
        sync_review_groups(
            database,
            str(proposal.get("batch_id") or ""),
            now=decided_at,
        )
    except PyMongoError:
        updated = updated or proposal

    return {
        **_public_proposal(updated or proposal),
        "decision": decision_document,
        "idempotent": False,
    }


def _transaction_supported_error(exc: OperationFailure) -> bool:
    code = getattr(exc, "code", None)
    if code in _TRANSACTION_UNSUPPORTED_CODES:
        return True
    message = str(exc).casefold()
    return (
        "transaction numbers are only allowed on a replica set member or mongos"
        in message
        or "transaction support is not enabled" in message
        or "does not support transactions" in message
    )


def _try_group_transaction(
    database: Database,
    plans: list[dict[str, Any]],
    group_update: dict[str, Any],
) -> bool:
    client = getattr(database, "client", None)
    if client is None or not hasattr(client, "start_session"):
        return False
    try:
        session = client.start_session()
    except (PyMongoError, AttributeError, NotImplementedError):
        return False

    proposals_collection = database[PROPOSAL_COLLECTION]
    decisions_collection = database[DECISION_COLLECTION]
    groups_collection = database[REVIEW_GROUP_COLLECTION]
    try:
        with session:
            with session.start_transaction():
                for plan in plans:
                    result = proposals_collection.update_one(
                        plan["query"],
                        plan["update"],
                        session=session,
                    )
                    matched = (
                        getattr(result, "matched_count", 0)
                        if result is not None
                        else 0
                    )
                    modified = (
                        getattr(result, "modified_count", 0)
                        if result is not None
                        else 0
                    )
                    if matched == 0 or modified == 0:
                        raise ReviewError(
                            409,
                            "Group decision conflict: a proposal was modified concurrently.",
                        )
                groups_collection.update_one(
                    {"group_id": group_update["group_id"]},
                    {"$set": group_update["set"]},
                    session=session,
                )
                for plan in plans:
                    decisions_collection.insert_one(
                        plan["decision"],
                        session=session,
                    )
        return True
    except ReviewError:
        raise
    except OperationFailure as exc:
        if _transaction_supported_error(exc):
            return False
        if getattr(exc, "code", None) == _WRITE_CONFLICT_CODE:
            raise ReviewError(
                409,
                "Group decision conflict with another concurrent update; retry.",
            ) from exc
        raise ReviewError(
            503,
            "Group decision transaction failed and was not applied.",
        ) from exc
    except PyMongoError as exc:
        raise ReviewError(
            503,
            "Group decision transaction failed and was not applied.",
        ) from exc


def _apply_group_fallback(
    database: Database,
    plans: list[dict[str, Any]],
    group_update: dict[str, Any],
) -> None:
    proposals_collection = database[PROPOSAL_COLLECTION]
    decisions_collection = database[DECISION_COLLECTION]
    groups_collection = database[REVIEW_GROUP_COLLECTION]
    applied: list[dict[str, Any]] = []
    inserted_decisions: list[dict[str, Any]] = []
    group_restored_state: tuple[dict[str, Any], list[str]] | None = None
    group_updated = False

    def rollback() -> bool:
        ok = True
        delete_one = getattr(decisions_collection, "delete_one", None)
        if delete_one is not None:
            for decision in reversed(inserted_decisions):
                result = delete_one(
                    {"decision_id": decision.get("decision_id")}
                )
                if (
                    result is None
                    or getattr(result, "deleted_count", 0) != 1
                ):
                    ok = False
        for plan in reversed(applied):
            restored = _restore_document_state(
                proposals_collection,
                {
                    "proposal_id": plan["proposal_id"],
                    "latest_decision_id": plan["decision"]["decision_id"],
                },
                *plan["previous_state"],
            )
            if not restored:
                ok = False
        if group_updated and group_restored_state is not None:
            restored_group = _restore_document_state(
                groups_collection,
                {
                    "group_id": group_update["group_id"],
                    "latest_group_decision_id": group_update["set"][
                        "latest_group_decision_id"
                    ],
                },
                *group_restored_state,
            )
            if not restored_group:
                ok = False
        return ok

    try:
        for plan in plans:
            result = proposals_collection.update_one(
                plan["query"],
                plan["update"],
            )
            matched = (
                getattr(result, "matched_count", 0) if result is not None else 0
            )
            modified = (
                getattr(result, "modified_count", 0) if result is not None else 0
            )
            if matched == 0 or modified == 0:
                raise ReviewError(
                    409,
                    "Group decision conflict: a proposal was modified concurrently; no group decision was applied.",
                )
            applied.append(plan)

        existing_group = groups_collection.find_one(
            {"group_id": group_update["group_id"]}
        )
        if existing_group is not None:
            group_restored_state = _capture_review_state_for_group(existing_group)
        groups_collection.update_one(
            {"group_id": group_update["group_id"]},
            {"$set": group_update["set"]},
        )
        group_updated = True

        for plan in plans:
            decisions_collection.insert_one(plan["decision"])
            inserted_decisions.append(plan["decision"])
    except ReviewError:
        if not rollback():
            raise ReviewError(
                503,
                "Group decision failed and automatic rollback was incomplete; manual reconciliation is required.",
            )
        raise
    except DuplicateKeyError as exc:
        rollback_ok = rollback()
        if not rollback_ok:
            raise ReviewError(
                503,
                "Group decision conflicted and automatic rollback was incomplete; manual reconciliation is required.",
            ) from exc
        raise ReviewError(
            409,
            "Group decision conflicted with an existing decision request; retry the request.",
        ) from exc
    except PyMongoError as exc:
        rollback_ok = rollback()
        if not rollback_ok:
            raise ReviewError(
                503,
                "Group decision failed and automatic rollback was incomplete; manual reconciliation is required.",
            ) from exc
        raise ReviewError(
            503,
            "Group decision could not be applied; any partial changes were rolled back.",
        ) from exc


def _capture_review_state_for_group(
    group: dict[str, Any],
) -> tuple[dict[str, Any], list[str]]:
    keys = (
        "group_status",
        "latest_group_decision_id",
        "reviewed_at",
        "reviewed_by",
        "updated_at",
    )
    present = {key: group[key] for key in keys if key in group}
    absent = [key for key in keys if key not in group]
    return present, absent


def _group_decision_view(
    database: Database,
    group: dict[str, Any],
    decision_documents: list[dict[str, Any]],
    *,
    idempotent: bool,
) -> dict[str, Any]:
    current = database[REVIEW_GROUP_COLLECTION].find_one(
        {"group_id": group.get("group_id")}
    ) or group
    ordered = sorted(
        decision_documents,
        key=lambda item: str(item.get("proposal_id") or ""),
    )
    return {
        **_public_group(current),
        "decisions": ordered,
        "idempotent": idempotent,
    }


def decide_review_group(
    database: Database,
    group_id: str,
    *,
    action: str,
    reviewer_id: str,
    reason: str | None,
    request_id: str,
    expected_proposal_version: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    ensure_review_indexes(database)
    action, reviewer, cleaned_reason = _validate_decision_request(
        action=action,
        reviewer_id=reviewer_id,
        reason=reason,
        request_id=request_id,
    )
    if expected_proposal_version is not None and (
        not isinstance(expected_proposal_version, int)
        or expected_proposal_version < 1
    ):
        raise ReviewError(422, "expected_proposal_version must be a positive integer.")

    group = database[REVIEW_GROUP_COLLECTION].find_one({"group_id": group_id})
    if not group:
        raise ReviewError(404, "Review group was not found.")

    existing_request = _decision_for_request(database, request_id)
    if existing_request:
        group_decisions = [
            item
            for item in existing_request
            if item.get("group_id") == group_id
        ]
        if group_decisions and len(group_decisions) == len(existing_request):
            group_decision_ids = {
                item.get("group_decision_id") for item in group_decisions
            }
            first = group_decisions[0]
            if (
                len(group_decision_ids) == 1
                and first.get("action") == action
                and first.get("reviewer_id") == reviewer
                and first.get("reason") == cleaned_reason
                and {
                    str(item.get("proposal_id")) for item in group_decisions
                }
                == {str(item) for item in (group.get("proposal_ids") or [])}
            ):
                return _group_decision_view(
                    database,
                    group,
                    group_decisions,
                    idempotent=True,
                )
        raise ReviewError(
            409,
            "request_id was already used for a different decision request.",
        )

    proposals_collection = database[PROPOSAL_COLLECTION]
    proposals: list[dict[str, Any]] = []
    for proposal_id in group.get("proposal_ids") or []:
        proposal = proposals_collection.find_one(
            {"proposal_id": str(proposal_id)}
        )
        if not proposal:
            raise ReviewError(
                409,
                "Review group contains a proposal that no longer exists.",
            )
        proposals.append(proposal)
    if not proposals:
        raise ReviewError(409, "Review group has no proposals to decide.")

    group_fingerprint = group.get("group_fingerprint")
    fingerprint = _group_fingerprint(_group_key(proposals[0]))
    for proposal in proposals[1:]:
        if _group_fingerprint(_group_key(proposal)) != fingerprint:
            raise ReviewError(
                409,
                "Review group contains incompatible proposals; mixed-SKU or mixed-source decisions are not allowed.",
            )
    if group_fingerprint and group_fingerprint != fingerprint:
        raise ReviewError(
            409,
            "Review group is out of date; refresh review groups and retry.",
        )

    batch_proposals = list(
        proposals_collection.find(
            {"batch_id": group.get("batch_id")},
            {"_id": 0},
        )
    )
    expected_members = sorted(
        str(item["proposal_id"])
        for item in batch_proposals
        if _group_fingerprint(_group_key(item)) == fingerprint
    )
    actual_members = sorted(
        str(item) for item in (group.get("proposal_ids") or [])
    )
    if actual_members != expected_members:
        raise ReviewError(
            409,
            "Review group membership is out of date; refresh review groups and retry.",
        )

    for proposal in proposals:
        status = str(proposal.get("review_status") or REVIEW_STATUS_PENDING)
        if status != REVIEW_STATUS_PENDING:
            raise ReviewError(
                409,
                "Group decision requires every proposal in the group to be pending; partial group decisions are not allowed.",
            )
    proposal_versions = {
        str(item["proposal_id"]): int(item.get("proposal_version") or 1)
        for item in proposals
    }
    if expected_proposal_version is not None:
        if any(
            version != expected_proposal_version
            for version in proposal_versions.values()
        ):
            raise ReviewError(
                409,
                "Proposal version conflict; refresh the review group and retry.",
            )
    else:
        stored_versions = group.get("proposal_versions") or {}
        for proposal_id, version in proposal_versions.items():
            if (
                proposal_id in stored_versions
                and int(stored_versions[proposal_id]) != version
            ):
                raise ReviewError(
                    409,
                    "Proposal version conflict; refresh the review group and retry.",
                )

    new_status = _ACTION_TO_STATUS[action]
    decided_at = now or _utc_now()
    group_decision_id = str(uuid4())
    decisions_collection = database[DECISION_COLLECTION]
    plans: list[dict[str, Any]] = []
    for proposal in sorted(
        proposals,
        key=lambda item: str(item.get("proposal_id") or ""),
    ):
        proposal_id = str(proposal["proposal_id"])
        proposal_version = int(proposal.get("proposal_version") or 1)
        previous_status = str(
            proposal.get("review_status") or REVIEW_STATUS_PENDING
        )
        decision_id = str(uuid4())
        decision_version = (
            decisions_collection.count_documents(
                {"proposal_id": proposal_id}
            )
            + 1
        )
        decision_document = {
            "decision_id": decision_id,
            "proposal_id": proposal_id,
            "proposal_version": proposal_version,
            "batch_id": proposal.get("batch_id"),
            "action": action,
            "reviewer_id": reviewer,
            "reason": cleaned_reason,
            "decided_at": decided_at,
            "previous_status": previous_status,
            "new_status": new_status,
            "evidence_reference": proposal.get("evidence_reference"),
            "snapshot_id": proposal.get("snapshot_id"),
            "request_id": request_id,
            "decision_version": decision_version,
            "group_id": group_id,
            "group_decision_id": group_decision_id,
            "scope": "group",
        }
        plans.append(
            {
                "proposal_id": proposal_id,
                "query": {
                    "proposal_id": proposal_id,
                    "proposal_version": proposal_version,
                    "review_status": previous_status,
                },
                "update": {
                    "$set": {
                        "review_status": new_status,
                        "reviewed_at": decided_at,
                        "reviewed_by": reviewer,
                        "latest_decision_id": decision_id,
                        "updated_at": decided_at,
                    }
                },
                "previous_state": _capture_review_state(proposal),
                "decision": decision_document,
            }
        )

    group_update = {
        "group_id": group_id,
        "set": {
            "group_status": new_status,
            "latest_group_decision_id": group_decision_id,
            "reviewed_at": decided_at,
            "reviewed_by": reviewer,
            "updated_at": decided_at,
        },
    }
    applied = _try_group_transaction(database, plans, group_update)
    if not applied:
        _apply_group_fallback(database, plans, group_update)

    decision_documents = [plan["decision"] for plan in plans]
    return _group_decision_view(
        database,
        group,
        decision_documents,
        idempotent=False,
    )


def get_proposal_history(
    database: Database,
    proposal_id: str,
) -> dict[str, Any]:
    ensure_review_indexes(database)
    proposal = database[PROPOSAL_COLLECTION].find_one(
        {"proposal_id": proposal_id}
    )
    if not proposal:
        raise ReviewError(404, "Proposal was not found.")
    decisions = list(
        database[DECISION_COLLECTION].find(
            {"proposal_id": proposal_id},
            {"_id": 0},
        )
    )
    decisions.sort(
        key=lambda item: (
            item.get("decided_at") or datetime.min.replace(tzinfo=timezone.utc),
            int(item.get("decision_version") or 0),
            str(item.get("decision_id") or ""),
        )
    )
    return {
        "proposal_id": proposal_id,
        "proposal_version": int(proposal.get("proposal_version") or 1),
        "review_status": proposal.get("review_status") or REVIEW_STATUS_PENDING,
        "total": len(decisions),
        "decisions": decisions,
    }


def list_batch_decisions(
    database: Database,
    batch_id: str,
    *,
    limit: int,
    offset: int,
    action: str | None = None,
) -> dict[str, Any]:
    ensure_review_indexes(database)
    batch = database[UPLOAD_BATCH_COLLECTION].find_one({"batch_id": batch_id})
    if not batch:
        raise ReviewError(404, "MasterList batch was not found.")
    normalized_action = None
    if action is not None:
        normalized_action = action.strip().upper()
        if normalized_action not in SUPPORTED_ACTIONS:
            raise ReviewError(422, "Unsupported decision action filter.")
    query: dict[str, Any] = {"batch_id": batch_id}
    if normalized_action is not None:
        query["action"] = normalized_action
    decisions_collection = database[DECISION_COLLECTION]
    total = decisions_collection.count_documents(query)
    rows = list(
        decisions_collection.find(query, {"_id": 0})
        .sort("decided_at", 1)
        .skip(offset)
        .limit(limit)
    )
    rows.sort(
        key=lambda item: (
            item.get("decided_at") or datetime.min.replace(tzinfo=timezone.utc),
            str(item.get("proposal_id") or ""),
            int(item.get("decision_version") or 0),
        )
    )
    return {
        "batch_id": batch_id,
        "action": normalized_action,
        "total": total,
        "limit": limit,
        "offset": offset,
        "decisions": rows,
    }


def reopen_proposal_with_revision(
    database: Database,
    proposal_id: str,
    *,
    expected_proposal_version: int,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Transition NEEDS_CHANGES -> PENDING when a revised proposal version is submitted."""
    ensure_review_indexes(database)
    proposals = database[PROPOSAL_COLLECTION]
    proposal = proposals.find_one({"proposal_id": proposal_id})
    if not proposal:
        raise ReviewError(404, "Proposal was not found.")
    proposal_version = int(proposal.get("proposal_version") or 1)
    status = str(proposal.get("review_status") or REVIEW_STATUS_PENDING)
    if proposal_version != expected_proposal_version:
        raise ReviewError(
            409,
            "Proposal version conflict; reload the proposal and retry.",
        )
    if status != REVIEW_STATUS_NEEDS_CHANGES:
        raise ReviewError(
            409,
            "Only a proposal in needs_changes status can be reopened for a revised version.",
        )
    timestamp = now or _utc_now()
    new_version = proposal_version + 1
    result = proposals.update_one(
        {
            "proposal_id": proposal_id,
            "proposal_version": proposal_version,
            "review_status": REVIEW_STATUS_NEEDS_CHANGES,
        },
        {
            "$set": {
                "review_status": REVIEW_STATUS_PENDING,
                "proposal_version": new_version,
                "reviewed_at": None,
                "reviewed_by": None,
                "updated_at": timestamp,
            }
        },
    )
    matched = getattr(result, "matched_count", 0) if result is not None else 0
    modified = getattr(result, "modified_count", 0) if result is not None else 0
    if matched == 0 or modified == 0:
        raise ReviewError(
            409,
            "Proposal version or review status conflict; reload the proposal and retry.",
        )
    updated = proposals.find_one({"proposal_id": proposal_id}) or proposal
    return _public_proposal(updated)


__all__ = [
    "ACTION_APPROVE",
    "ACTION_REJECT",
    "ACTION_REQUEST_CHANGES",
    "DECISION_COLLECTION",
    "REVIEW_GROUP_COLLECTION",
    "REVIEW_STATUS_APPROVED",
    "REVIEW_STATUS_NEEDS_CHANGES",
    "REVIEW_STATUS_PENDING",
    "REVIEW_STATUS_REJECTED",
    "SUPPORTED_ACTIONS",
    "ReviewError",
    "decide_proposal",
    "decide_review_group",
    "ensure_review_indexes",
    "get_proposal_history",
    "list_batch_decisions",
    "list_review_groups",
    "reopen_proposal_with_revision",
    "sync_review_groups",
]
