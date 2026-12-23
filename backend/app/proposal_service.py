"""Specification extraction persistence and evidence-backed proposal storage."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from pymongo import ASCENDING
from pymongo.database import Database

from .config import Settings
from .masterlist_upload_store import UPLOAD_ENTRIES_COLLECTION
from .source_fetch_service import SNAPSHOT_COLLECTION
from .source_fetching import SourceFetchError, validate_source_url
from .spec_comparison import build_entry_comparisons
from .spec_extraction import (
    SnapshotDocument,
    SpecificationExtractor,
    get_extractor,
    run_extractor,
    supported_list_types,
)
from .spec_extraction.units import extract_sku_tokens


EXTRACTION_COLLECTION = "extractions"
PROPOSAL_COLLECTION = "proposals"
REVIEW_STATUS_PENDING = "pending"


def ensure_proposal_indexes(database: Database) -> None:
    extractions = database[EXTRACTION_COLLECTION]
    proposals = database[PROPOSAL_COLLECTION]
    extractions.create_index("extraction_id", unique=True)
    extractions.create_index(
        [
            ("batch_id", ASCENDING),
            ("snapshot_id", ASCENDING),
            ("parser_version", ASCENDING),
        ],
        unique=True,
    )
    proposals.create_index("proposal_id", unique=True)
    proposals.create_index(
        [
            ("batch_id", ASCENDING),
            ("snapshot_id", ASCENDING),
            ("uploaded_entry_id", ASCENDING),
            ("field_path", ASCENDING),
        ],
        unique=True,
    )
    proposals.create_index("batch_id")
    proposals.create_index(
        [("batch_id", ASCENDING), ("review_status", ASCENDING)]
    )
    proposals.create_index(
        [("batch_id", ASCENDING), ("comparison_status", ASCENDING)]
    )


def _page_identity_summary(
    attributes: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    tokens: set[str] = set()
    for attribute in ("processor_model", "product_name"):
        evidence = attributes.get(attribute) or {}
        if evidence.get("verified") and evidence.get("value"):
            tokens.update(extract_sku_tokens(str(evidence["value"])))
    product_name = attributes.get("product_name") or {}
    processor_model = attributes.get("processor_model") or {}
    return {
        "sku_tokens": sorted(tokens),
        "product_name": product_name.get("display_value")
        if product_name.get("verified")
        else None,
        "processor_model": processor_model.get("display_value")
        if processor_model.get("verified")
        else None,
        "conflicting": len(tokens) > 1,
    }


def _extraction_document(
    extraction_id: str,
    batch_id: str,
    snapshot_document: SnapshotDocument,
    snapshot: dict[str, Any],
    extractor: SpecificationExtractor,
    result: Any,
    extracted_at: datetime,
) -> dict[str, Any]:
    attributes = {
        attribute: evidence.to_dict(attribute)
        for attribute, evidence in result.attributes.items()
    }
    return {
        "extraction_id": extraction_id,
        "batch_id": batch_id,
        "snapshot_id": snapshot_document.snapshot_id,
        "source_url": snapshot_document.canonical_url
        or snapshot.get("canonical_url"),
        "final_url": snapshot.get("final_url"),
        "snapshot_content_hash": snapshot.get("content_hash"),
        "snapshot_parser_version": snapshot.get("parser_version"),
        "extractor": extractor.name,
        "parser_version": extractor.parser_version,
        "extracted_at": extracted_at,
        "page_identity": _page_identity_summary(attributes),
        "attributes": attributes,
    }


def _get_or_create_extraction(
    database: Database,
    batch_id: str,
    snapshot_document: SnapshotDocument,
    snapshot: dict[str, Any],
    extractor: SpecificationExtractor,
    extracted_at: datetime,
) -> tuple[dict[str, Any], bool]:
    extractions = database[EXTRACTION_COLLECTION]
    query = {
        "batch_id": batch_id,
        "snapshot_id": snapshot_document.snapshot_id,
        "parser_version": extractor.parser_version,
    }
    existing = extractions.find_one(query)
    if existing:
        return existing, False
    result = run_extractor(extractor, snapshot_document, extracted_at)
    document = _extraction_document(
        str(uuid4()),
        batch_id,
        snapshot_document,
        snapshot,
        extractor,
        result,
        extracted_at,
    )
    extractions.insert_one(document)
    return document, True


def _latest_snapshot(database: Database, canonical_url: str) -> dict[str, Any] | None:
    cursor = (
        database[SNAPSHOT_COLLECTION]
        .find(
            {"canonical_url": canonical_url, "fetch_status": "success"},
            {"_id": 0},
        )
        .sort("fetched_at", -1)
        .limit(1)
    )
    return next(iter(cursor), None)


def _insert_proposal(
    database: Database,
    batch_id: str,
    entry: dict[str, Any],
    uploaded_entry_id: str,
    extraction_document: dict[str, Any],
    comparison: dict[str, Any],
    created_at: datetime,
) -> tuple[bool, dict[str, Any]]:
    proposals = database[PROPOSAL_COLLECTION]
    unique_query = {
        "batch_id": batch_id,
        "snapshot_id": extraction_document.get("snapshot_id"),
        "uploaded_entry_id": uploaded_entry_id,
        "field_path": comparison["field_path"],
    }
    existing = proposals.find_one(unique_query)
    if existing:
        return False, existing
    document = {
        "proposal_id": str(uuid4()),
        "batch_id": batch_id,
        "uploaded_entry_id": uploaded_entry_id,
        "row_number": entry.get("row_number"),
        "product_key": entry.get("product_key"),
        "list_type": entry.get("list_type"),
        "field_path": comparison["field_path"],
        "source_field": comparison.get("source_field"),
        "original_value": comparison.get("original_value"),
        "proposed_value": comparison.get("proposed_value"),
        "comparison_status": comparison["comparison_status"],
        "verification_reason": comparison.get("verification_reason"),
        "evidence_reference": comparison.get("evidence_reference"),
        "evidence": comparison.get("evidence"),
        "source_url": extraction_document.get("source_url"),
        "snapshot_id": extraction_document.get("snapshot_id"),
        "parser_version": extraction_document.get("parser_version"),
        "extractor": extraction_document.get("extractor"),
        "review_status": REVIEW_STATUS_PENDING,
        "proposal_version": 1,
        "reviewed_at": None,
        "reviewed_by": None,
        "latest_decision_id": None,
        "created_at": created_at,
        "updated_at": created_at,
    }
    proposals.insert_one(document)
    return True, document


def analyze_batch_proposals(
    database: Database,
    batch_id: str,
    settings: Settings,
    extractor_override: SpecificationExtractor | None = None,
) -> dict[str, Any]:
    ensure_proposal_indexes(database)
    created_at = datetime.now(timezone.utc)
    entries = list(
        database[UPLOAD_ENTRIES_COLLECTION]
        .find({"batch_id": batch_id})
        .sort("row_number", 1)
    )
    summary: dict[str, Any] = {
        "batch_id": batch_id,
        "status": "completed",
        "entries_total": len(entries),
        "entries_analyzed": 0,
        "entries_skipped": 0,
        "skip_reasons": {},
        "snapshots_used": 0,
        "extractions_created": 0,
        "extractions_reused": 0,
        "proposals_created": 0,
        "proposals_existing": 0,
        "proposal_status_summary": {},
    }
    used_snapshots: set[str] = set()
    extraction_cache: dict[str, dict[str, Any]] = {}
    supported_types = set(supported_list_types())

    def skip(reason: str) -> None:
        summary["entries_skipped"] += 1
        summary["skip_reasons"][reason] = summary["skip_reasons"].get(reason, 0) + 1

    for entry in entries:
        if entry.get("list_type") not in supported_types:
            skip("unsupported_list_type")
            continue
        raw_url = entry.get("source_url")
        if not isinstance(raw_url, str) or not raw_url.strip():
            skip("missing_source_url")
            continue
        try:
            validated = validate_source_url(
                raw_url,
                settings.official_source_domains,
            )
        except SourceFetchError as exc:
            skip(exc.category)
            continue
        extractor = extractor_override or get_extractor(
            validated.domain,
            entry.get("list_type"),
        )
        if extractor is None:
            skip("unsupported_source")
            continue
        snapshot = _latest_snapshot(database, validated.canonical_url)
        if snapshot is None:
            skip("no_snapshot")
            continue
        if not str(snapshot.get("cleaned_page_text") or "").strip():
            skip("empty_snapshot")
            continue
        snapshot_document = SnapshotDocument.from_document(snapshot)
        cached = extraction_cache.get(snapshot_document.snapshot_id)
        if cached is not None:
            extraction_document = cached
            extraction_created = False
        else:
            extraction_document, extraction_created = _get_or_create_extraction(
                database,
                batch_id,
                snapshot_document,
                snapshot,
                extractor,
                created_at,
            )
            extraction_cache[snapshot_document.snapshot_id] = extraction_document
        if extraction_created:
            summary["extractions_created"] += 1
        else:
            summary["extractions_reused"] += 1
        used_snapshots.add(str(extraction_document.get("snapshot_id")))
        summary["entries_analyzed"] += 1
        entry_id = (
            str(entry.get("_id"))
            if entry.get("_id") is not None
            else f"{batch_id}:{entry.get('row_number')}"
        )
        comparisons = build_entry_comparisons(entry, extraction_document)
        for comparison in comparisons:
            status = comparison["comparison_status"]
            summary["proposal_status_summary"][status] = (
                summary["proposal_status_summary"].get(status, 0) + 1
            )
            inserted, _ = _insert_proposal(
                database,
                batch_id,
                entry,
                entry_id,
                extraction_document,
                comparison,
                created_at,
            )
            if inserted:
                summary["proposals_created"] += 1
            else:
                summary["proposals_existing"] += 1

    summary["snapshots_used"] = len(used_snapshots)
    from .review_service import sync_review_groups

    group_summary = sync_review_groups(database, batch_id, now=created_at)
    summary["review_groups_total"] = group_summary.get("groups_total", 0)
    summary["review_groups_created"] = group_summary.get("groups_created", 0)
    summary["review_groups_updated"] = group_summary.get("groups_updated", 0)
    return summary


def list_batch_proposals(
    database: Database,
    batch_id: str,
    *,
    limit: int,
    offset: int,
    comparison_status: str | None = None,
    review_status: str | None = None,
) -> dict[str, Any]:
    proposals = database[PROPOSAL_COLLECTION]
    query: dict[str, Any] = {"batch_id": batch_id}
    if comparison_status is not None:
        query["comparison_status"] = comparison_status
    if review_status is not None:
        query["review_status"] = review_status
    total = proposals.count_documents(query)
    items = list(
        proposals.find(query, {"_id": 0})
        .sort("row_number", 1)
        .skip(offset)
        .limit(limit)
    )
    return {
        "batch_id": batch_id,
        "total": total,
        "limit": limit,
        "offset": offset,
        "comparison_status": comparison_status,
        "review_status": review_status,
        "proposals": items,
    }


__all__ = [
    "EXTRACTION_COLLECTION",
    "PROPOSAL_COLLECTION",
    "REVIEW_STATUS_PENDING",
    "analyze_batch_proposals",
    "ensure_proposal_indexes",
    "list_batch_proposals",
]
