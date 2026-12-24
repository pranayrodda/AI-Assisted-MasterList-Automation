"""Deterministic comparison of discovered AMD catalog products with reference rows."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from hashlib import sha256
from typing import Any

from pymongo.database import Database

from .catalog_discovery import (
    LIST_TYPE_CPU,
    ProductEvidence,
    sku_identity_key,
)
from .masterlist_upload_store import UPLOAD_ENTRIES_COLLECTION
from .source_registry import extract_hostname
from .spec_comparison import (
    STATUS_FORMAT_DIFFERENCE,
    STATUS_PROPOSED_CHANGE,
    STATUS_VERIFIED,
    build_entry_comparisons,
    evaluate_identity,
    map_entry_fields,
)
from .spec_extraction.units import normalize_text


CATEGORY_EXISTING_VERIFIED = "existing_verified"
CATEGORY_EXISTING_CHANGED = "existing_changed"
CATEGORY_NEW_PRODUCT = "new_product"
CATEGORY_UNVERIFIABLE = "unverifiable"
CATEGORY_ORDER = (
    CATEGORY_EXISTING_VERIFIED,
    CATEGORY_EXISTING_CHANGED,
    CATEGORY_NEW_PRODUCT,
    CATEGORY_UNVERIFIABLE,
)
REPORT_VERSION = "catalog-change-report-v1"

RECALL_GAP_NOT_IN_CONFIGURED_CATALOGS = "not_in_configured_catalogs"
RECALL_GAP_POSSIBLE_NAMING_MISMATCH = "possible_naming_mismatch"
RECALL_GAP_CATALOG_FETCH_FAILED = "catalog_fetch_failed"
RECALL_GAP_REASONS = (
    RECALL_GAP_NOT_IN_CONFIGURED_CATALOGS,
    RECALL_GAP_POSSIBLE_NAMING_MISMATCH,
    RECALL_GAP_CATALOG_FETCH_FAILED,
)

_AMD_DOMAIN = "amd.com"
_FUZZY_CANDIDATE_LIMIT = 3
_FUZZY_MIN_SIMILARITY = 0.5
# Suggestion-only threshold for recall-gap naming mismatches. A candidate at
# or above this score is reported as a hint; it never decides identity.
_GAP_MISMATCH_MIN_SIMILARITY = 0.8


@dataclass(frozen=True)
class ComparisonResult:
    findings: list[dict[str, Any]]
    metrics: dict[str, Any]
    run_id: str
    recall_gaps: list[dict[str, Any]] = field(default_factory=list)


def is_amd_source_url(value: Any) -> bool:
    hostname = extract_hostname(value)
    if hostname is None:
        return False
    return hostname == _AMD_DOMAIN or hostname.endswith(f".{_AMD_DOMAIN}")


def _reference_sort_key(entry: dict[str, Any]) -> tuple[Any, ...]:
    product_key = entry.get("product_key")
    product_key_text = product_key if isinstance(product_key, str) else ""
    source_url = entry.get("source_url")
    source_url_text = source_url if isinstance(source_url, str) else ""
    row_number = entry.get("row_number")
    return (
        product_key_text.casefold(),
        product_key_text,
        str(entry.get("batch_id") or ""),
        row_number if isinstance(row_number, int) else 0,
        source_url_text.casefold(),
        source_url_text,
    )


def load_amd_cpu_reference_entries(database: Database) -> list[dict[str, Any]]:
    """Load CPU reference entries whose source URL is on amd.com."""
    entries: list[dict[str, Any]] = []
    for document in database[UPLOAD_ENTRIES_COLLECTION].find(
        {"list_type": LIST_TYPE_CPU}
    ):
        if not is_amd_source_url(document.get("source_url")):
            continue
        entries.append(dict(document))
    entries.sort(key=_reference_sort_key)
    return entries


def _entry_identity_text(entry: dict[str, Any]) -> str | None:
    product_key = entry.get("product_key")
    if isinstance(product_key, str) and product_key.strip():
        return product_key.strip()
    mapping = map_entry_fields(entry.get("original_fields"))
    mapped = mapping.get("processor_model")
    if mapped is not None:
        value = mapped[1]
        if value is not None and str(value).strip():
            return str(value).strip()
    return None


def _fuzzy_candidates(
    model: str,
    identity_texts: list[str],
    *,
    limit: int = _FUZZY_CANDIDATE_LIMIT,
) -> list[str]:
    """Suggest similar reference models only; never used to decide a match."""
    normalized = normalize_text(model)
    if not normalized:
        return []
    scored: list[tuple[float, str]] = []
    seen: set[str] = set()
    for candidate in identity_texts:
        key = candidate.casefold()
        if key in seen:
            continue
        seen.add(key)
        score = SequenceMatcher(
            None,
            normalized,
            normalize_text(candidate),
        ).ratio()
        if score >= _FUZZY_MIN_SIMILARITY:
            scored.append((score, candidate))
    scored.sort(
        key=lambda item: (
            -round(item[0], 6),
            item[1].casefold(),
            item[1],
        )
    )
    return [
        f"{candidate} ({score:.2f})"
        for score, candidate in scored[:limit]
    ]


def _model_similarity(left: str, right: str) -> float:
    """Similarity for suggestions only; never used to decide identity."""
    left_key, _reason = sku_identity_key(left)
    right_key, _reason = sku_identity_key(right)
    if left_key is not None and right_key is not None:
        return SequenceMatcher(None, left_key, right_key).ratio()
    return SequenceMatcher(
        None,
        normalize_text(left),
        normalize_text(right),
    ).ratio()


def _closest_discovered_candidate(
    model: str,
    product_models: list[str],
) -> tuple[str | None, float]:
    """Closest discovered model as a suggestion string; never decisive."""
    best: tuple[float, str] | None = None
    for candidate in product_models:
        score = _model_similarity(model, candidate)
        if best is None or (
            -round(score, 6),
            candidate.casefold(),
            candidate,
        ) < (-round(best[0], 6), best[1].casefold(), best[1]):
            best = (score, candidate)
    if best is None:
        return None, 0.0
    return f"{best[1]} ({best[0]:.2f})", best[0]


def _recall_gap_row(
    *,
    entry: dict[str, Any],
    reason: str,
    candidate_suggestion: str | None = None,
) -> dict[str, Any]:
    row_number = entry.get("row_number")
    return {
        "list_type": LIST_TYPE_CPU,
        "model": _entry_identity_text(entry) or "",
        "source_url": str(entry.get("source_url") or ""),
        "batch_id": str(entry.get("batch_id") or ""),
        "row_number": row_number if isinstance(row_number, int) else 0,
        "reason": reason,
        "candidate_suggestion": candidate_suggestion or "",
        "run_id": "",
    }


def _finding(
    *,
    category: str,
    model: str,
    field: str,
    old_value: Any,
    new_value: Any,
    source_url: str,
    evidence_snippet: str,
    snapshot_hash: str,
    reason: str,
    candidate_suggestions: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "category": category,
        "list_type": LIST_TYPE_CPU,
        "model": model,
        "field": field,
        "old_value": "" if old_value is None else old_value,
        "new_value": "" if new_value is None else new_value,
        "source_url": source_url or "",
        "evidence_snippet": evidence_snippet or "",
        "snapshot_hash": snapshot_hash or "",
        "run_id": "",
        "reason": reason or "",
        "candidate_suggestions": list(candidate_suggestions or []),
    }


def _reference_fingerprint(entries: list[dict[str, Any]]) -> str:
    payload = []
    for entry in entries:
        mapping = map_entry_fields(entry.get("original_fields"))
        payload.append(
            {
                "identity": _entry_identity_text(entry) or "",
                "batch_id": str(entry.get("batch_id") or ""),
                "row_number": entry.get("row_number"),
                "source_url": str(entry.get("source_url") or ""),
                "fields": {
                    attribute: mapped[1]
                    for attribute, mapped in sorted(mapping.items())
                },
            }
        )
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")
    return sha256(encoded).hexdigest()


def _sort_value(value: Any) -> str:
    return "" if value is None else str(value)


def compare_catalog_products(
    products: list[ProductEvidence],
    reference_entries: list[dict[str, Any]],
    *,
    catalog_failures: list[dict[str, Any]] | None = None,
) -> ComparisonResult:
    """Compare discovered products with AMD CPU reference entries."""
    ordered_products = sorted(
        products,
        key=lambda evidence: (
            evidence.product.model.casefold(),
            evidence.product.model,
            evidence.product.url,
            evidence.snapshot_hash or "",
            evidence.error_reason or "",
        ),
    )
    reference_records: list[tuple[int, str, str | None]] = []
    references_by_key: dict[str, list[dict[str, Any]]] = {}
    reference_identity_texts: list[str] = []
    for index, entry in enumerate(reference_entries):
        identity_text = _entry_identity_text(entry) or ""
        reference_identity_texts.append(identity_text)
        key, _reason = sku_identity_key(identity_text)
        reference_records.append((index, identity_text, key))
        if key is not None:
            references_by_key.setdefault(key, []).append(entry)

    findings: list[dict[str, Any]] = []
    matched_reference_indexes: set[int] = set()
    fetch_failed_models_by_index: dict[int, set[str]] = {}
    matched_products_count = 0
    unverifiable_products = 0
    for evidence in ordered_products:
        product = evidence.product
        model = product.model
        model_key, model_key_reason = sku_identity_key(model)
        if model_key is not None:
            for index, _identity, reference_key in reference_records:
                if reference_key != model_key:
                    continue
                if evidence.error_reason:
                    fetch_failed_models_by_index.setdefault(index, set()).add(
                        model
                    )
                else:
                    matched_reference_indexes.add(index)
        snapshot_hash = evidence.snapshot_hash or ""
        source_url = evidence.source_url or product.url
        if evidence.error_reason:
            unverifiable_products += 1
            findings.append(
                _finding(
                    category=CATEGORY_UNVERIFIABLE,
                    model=model,
                    field="processor_model",
                    old_value="",
                    new_value=model,
                    source_url=source_url,
                    evidence_snippet="",
                    snapshot_hash=snapshot_hash,
                    reason=evidence.error_reason,
                )
            )
            continue
        if model_key is None:
            unverifiable_products += 1
            findings.append(
                _finding(
                    category=CATEGORY_UNVERIFIABLE,
                    model=model,
                    field="processor_model",
                    old_value="",
                    new_value=model,
                    source_url=source_url,
                    evidence_snippet="",
                    snapshot_hash=snapshot_hash,
                    reason=f"catalog_model_identity:{model_key_reason}",
                )
            )
            continue
        extraction_document = evidence.extraction_document or {}
        identity = evaluate_identity(model, extraction_document)
        if identity["status"] != "verified":
            unverifiable_products += 1
            identity_evidence = identity.get("evidence") or {}
            findings.append(
                _finding(
                    category=CATEGORY_UNVERIFIABLE,
                    model=model,
                    field="processor_model",
                    old_value="",
                    new_value=model,
                    source_url=source_url,
                    evidence_snippet=str(
                        identity_evidence.get("supporting_text") or ""
                    ),
                    snapshot_hash=snapshot_hash,
                    reason=(
                        f"page_identity_{identity['status']}:"
                        f"{identity['reason']}"
                    ),
                )
            )
            continue
        matched_entries = references_by_key.get(model_key, [])
        if not matched_entries:
            identity_evidence = identity.get("evidence") or {}
            findings.append(
                _finding(
                    category=CATEGORY_NEW_PRODUCT,
                    model=model,
                    field="processor_model",
                    old_value="",
                    new_value=model,
                    source_url=source_url,
                    evidence_snippet=str(
                        identity_evidence.get("supporting_text") or ""
                    ),
                    snapshot_hash=snapshot_hash,
                    reason="no_exact_identity_match_in_reference_list",
                    candidate_suggestions=_fuzzy_candidates(
                        model,
                        reference_identity_texts,
                    ),
                )
            )
            continue
        matched_products_count += 1
        product_finding_count = 0
        for entry in matched_entries:
            comparisons = build_entry_comparisons(
                entry,
                extraction_document,
            )
            for comparison in comparisons:
                status = comparison.get("comparison_status")
                comparison_evidence = comparison.get("evidence") or {}
                evidence_snippet = str(
                    comparison_evidence.get("supporting_text") or ""
                )
                field_name = str(comparison.get("field_path") or "")
                old_value = comparison.get("original_value")
                if status in {STATUS_VERIFIED, STATUS_FORMAT_DIFFERENCE}:
                    reason = comparison.get("verification_reason") or (
                        "values_match"
                        if status == STATUS_VERIFIED
                        else "formatting_equivalent"
                    )
                    findings.append(
                        _finding(
                            category=CATEGORY_EXISTING_VERIFIED,
                            model=model,
                            field=field_name,
                            old_value=old_value,
                            new_value=comparison.get("proposed_value"),
                            source_url=source_url,
                            evidence_snippet=evidence_snippet,
                            snapshot_hash=snapshot_hash,
                            reason=reason,
                        )
                    )
                    product_finding_count += 1
                elif status == STATUS_PROPOSED_CHANGE:
                    findings.append(
                        _finding(
                            category=CATEGORY_EXISTING_CHANGED,
                            model=model,
                            field=field_name,
                            old_value=old_value,
                            new_value=comparison.get("proposed_value"),
                            source_url=source_url,
                            evidence_snippet=evidence_snippet,
                            snapshot_hash=snapshot_hash,
                            reason=comparison.get("verification_reason")
                            or "values_differ",
                        )
                    )
                    product_finding_count += 1
                else:
                    findings.append(
                        _finding(
                            category=CATEGORY_UNVERIFIABLE,
                            model=model,
                            field=field_name,
                            old_value=old_value,
                            new_value=comparison.get("proposed_value") or "",
                            source_url=source_url,
                            evidence_snippet=evidence_snippet,
                            snapshot_hash=snapshot_hash,
                            reason=str(
                                comparison.get("verification_reason")
                                or status
                            ),
                        )
                    )
                    product_finding_count += 1
        if product_finding_count == 0:
            findings.append(
                _finding(
                    category=CATEGORY_UNVERIFIABLE,
                    model=model,
                    field="processor_model",
                    old_value="",
                    new_value=model,
                    source_url=source_url,
                    evidence_snippet="",
                    snapshot_hash=snapshot_hash,
                    reason="no_mapped_reference_fields",
                )
            )

    category_rank = {
        category: index for index, category in enumerate(CATEGORY_ORDER)
    }
    findings.sort(
        key=lambda row: (
            category_rank.get(row["category"], len(CATEGORY_ORDER)),
            str(row["model"]).casefold(),
            str(row["model"]),
            str(row["field"]),
            _sort_value(row["old_value"]),
            _sort_value(row["new_value"]),
            str(row["source_url"]),
            str(row["reason"]),
            str(row["evidence_snippet"]),
        )
    )
    reference_fingerprint = _reference_fingerprint(reference_entries)
    run_payload = {
        "report_version": REPORT_VERSION,
        "products": [
            {
                "url": evidence.product.url,
                "model": evidence.product.model,
                "snapshot_hash": evidence.snapshot_hash or "",
                "error_reason": evidence.error_reason or "",
            }
            for evidence in ordered_products
        ],
        "reference_fingerprint": reference_fingerprint,
        "findings": findings,
    }
    run_id = (
        "run-"
        + sha256(
            json.dumps(
                run_payload,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                default=str,
            ).encode("utf-8")
        ).hexdigest()[:16]
    )
    for row in findings:
        row["run_id"] = run_id

    product_models = sorted(
        {evidence.product.model for evidence in ordered_products},
        key=lambda value: (value.casefold(), value),
    )
    failed_catalog_urls = sorted(
        {
            str(item.get("catalog_url") or "").strip().rstrip("/")
            for item in (catalog_failures or [])
            if item.get("catalog_url")
        }
    )
    recall_gaps: list[dict[str, Any]] = []
    for index, identity_text, _key in reference_records:
        if index in matched_reference_indexes:
            continue
        entry = reference_entries[index]
        source_url = str(entry.get("source_url") or "").strip().rstrip("/")
        failed_models = sorted(
            fetch_failed_models_by_index.get(index, set()),
            key=lambda value: (value.casefold(), value),
        )
        if failed_models:
            row = _recall_gap_row(
                entry=entry,
                reason=RECALL_GAP_CATALOG_FETCH_FAILED,
                candidate_suggestion=failed_models[0],
            )
        elif any(
            source_url == failed_url or source_url.startswith(f"{failed_url}/")
            for failed_url in failed_catalog_urls
        ):
            row = _recall_gap_row(
                entry=entry,
                reason=RECALL_GAP_CATALOG_FETCH_FAILED,
            )
        else:
            candidate, score = _closest_discovered_candidate(
                identity_text,
                product_models,
            )
            if (
                candidate is not None
                and score >= _GAP_MISMATCH_MIN_SIMILARITY
            ):
                row = _recall_gap_row(
                    entry=entry,
                    reason=RECALL_GAP_POSSIBLE_NAMING_MISMATCH,
                    candidate_suggestion=candidate,
                )
            else:
                row = _recall_gap_row(
                    entry=entry,
                    reason=RECALL_GAP_NOT_IN_CONFIGURED_CATALOGS,
                )
        row["run_id"] = run_id
        recall_gaps.append(row)
    recall_gaps.sort(
        key=lambda row: (
            str(row["model"]).casefold(),
            str(row["model"]),
            str(row["source_url"]),
            str(row["batch_id"]),
            row["row_number"],
        )
    )

    counts = {category: 0 for category in CATEGORY_ORDER}
    for row in findings:
        counts[row["category"]] = counts.get(row["category"], 0) + 1
    total_reference = len(reference_records)
    matched_reference = len(matched_reference_indexes)
    recall = (
        matched_reference / total_reference
        if total_reference
        else None
    )
    recall_display = f"{matched_reference}/{total_reference}"
    if recall is not None:
        recall_display = f"{recall_display} ({recall * 100:.2f}%)"
    metrics: dict[str, Any] = {
        "run_id": run_id,
        "report_version": REPORT_VERSION,
        "products_discovered": len(ordered_products),
        "matched_to_existing": matched_products_count,
        "existing_verified": counts[CATEGORY_EXISTING_VERIFIED],
        "existing_changed": counts[CATEGORY_EXISTING_CHANGED],
        "new_product_proposals": counts[CATEGORY_NEW_PRODUCT],
        "unverifiable": counts[CATEGORY_UNVERIFIABLE],
        "unverifiable_products": unverifiable_products,
        "findings": len(findings),
        "reference_entries_total": total_reference,
        "reference_entries_matched": matched_reference,
        "recall": round(recall, 6) if recall is not None else None,
        "recall_display": recall_display,
        "recall_gaps": len(recall_gaps),
    }
    gap_counts = {reason: 0 for reason in RECALL_GAP_REASONS}
    for row in recall_gaps:
        gap_counts[row["reason"]] = gap_counts.get(row["reason"], 0) + 1
    for reason in RECALL_GAP_REASONS:
        metrics[f"recall_gap_{reason}"] = gap_counts[reason]
    return ComparisonResult(
        findings=findings,
        metrics=metrics,
        run_id=run_id,
        recall_gaps=recall_gaps,
    )


__all__ = [
    "CATEGORY_EXISTING_CHANGED",
    "CATEGORY_EXISTING_VERIFIED",
    "CATEGORY_NEW_PRODUCT",
    "CATEGORY_ORDER",
    "CATEGORY_UNVERIFIABLE",
    "ComparisonResult",
    "RECALL_GAP_CATALOG_FETCH_FAILED",
    "RECALL_GAP_NOT_IN_CONFIGURED_CATALOGS",
    "RECALL_GAP_POSSIBLE_NAMING_MISMATCH",
    "RECALL_GAP_REASONS",
    "REPORT_VERSION",
    "compare_catalog_products",
    "is_amd_source_url",
    "load_amd_cpu_reference_entries",
]
