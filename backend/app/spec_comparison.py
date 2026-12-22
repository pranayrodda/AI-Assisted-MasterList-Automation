"""Field mapping and evidence-backed comparison for MasterList entries."""

from __future__ import annotations

from typing import Any

from .masterlist_uploads import normalize_header
from .spec_extraction.base import SUPPORTED_ATTRIBUTES
from .spec_extraction.units import (
    extract_sku_tokens,
    is_placeholder_value,
    normalize_text,
    parse_attribute_value,
)


STATUS_VERIFIED = "VERIFIED"
STATUS_FORMAT_DIFFERENCE = "FORMAT_DIFFERENCE"
STATUS_PROPOSED_CHANGE = "PROPOSED_CHANGE"
STATUS_CANNOT_VERIFY = "CANNOT_VERIFY"
STATUS_IDENTITY_MISMATCH = "IDENTITY_MISMATCH"


FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "product_name": (
        "ProductName",
        "Product Name",
        "Product",
        "ProcessorName",
        "Processor Name",
    ),
    "processor_model": (
        "CPUModel",
        "ProcessorModel",
        "Processor Model",
        "SKU",
        "ProcessorSKU",
        "ProductLine",
        "Product Line",
    ),
    "core_count": (
        "No.ofCores",
        "No. of Cores",
        "NoOfCores",
        "NumberOfCores",
        "Number of Cores",
        "CoreCount",
        "Core Count",
        "Cores",
        "TotalCores",
        "Total Cores",
    ),
    "thread_count": (
        "No.ofThreads",
        "No. of Threads",
        "NoOfThreads",
        "NumberOfThreads",
        "Number of Threads",
        "ThreadCount",
        "Thread Count",
        "Threads",
        "TotalThreads",
        "Total Threads",
    ),
    "base_clock": (
        "BaseClock",
        "Base Clock",
        "BaseClockGHz",
        "BaseFrequency",
        "Base Frequency",
        "CPUBaseClock",
        "CPU Base Clock",
        "Base Clock Frequency",
    ),
    "boost_clock": (
        "BoostClock",
        "Boost Clock",
        "MaxBoostClock",
        "Max. Boost Clock",
        "Max Boost Clock",
        "MaxBoost",
        "Max Boost",
    ),
    "l3_cache": (
        "L3Cache",
        "L3 Cache",
        "L3CacheMB",
        "L3 Cache (MB)",
        "L3CacheSize",
        "L3 Cache Size",
        "L3",
    ),
    "tdp": (
        "TDP",
        "DefaultTDP",
        "Default TDP",
        "TDPW",
        "TDP (W)",
        "Power",
        "Wattage",
    ),
    "socket": (
        "Socket",
        "CPUSocket",
        "CPU Socket",
        "SocketType",
        "Socket Type",
    ),
}

_NORMALIZED_ALIASES: dict[str, tuple[str, ...]] = {
    attribute: tuple(normalize_header(alias) for alias in aliases)
    for attribute, aliases in FIELD_ALIASES.items()
}


def map_entry_fields(
    original_fields: dict[str, Any] | None,
) -> dict[str, tuple[str, Any]]:
    if not isinstance(original_fields, dict):
        return {}
    lookup: dict[str, tuple[str, Any]] = {}
    for key, value in original_fields.items():
        if not isinstance(key, str):
            continue
        normalized_key = normalize_header(key)
        if normalized_key and normalized_key not in lookup:
            lookup[normalized_key] = (key, value)
    mapped: dict[str, tuple[str, Any]] = {}
    for attribute, aliases in _NORMALIZED_ALIASES.items():
        for alias in aliases:
            if alias in lookup:
                mapped[attribute] = lookup[alias]
                break
    return mapped


def compare_field(
    attribute: str,
    original_value: Any,
    evidence: dict[str, Any],
) -> tuple[str, str | None, str | None]:
    original_raw = "" if original_value is None else str(original_value).strip()
    if not original_raw or is_placeholder_value(original_value):
        return STATUS_CANNOT_VERIFY, None, "original_value_missing"
    extracted_raw = (
        "" if evidence.get("value") is None else str(evidence.get("value")).strip()
    )
    if not extracted_raw:
        return STATUS_CANNOT_VERIFY, None, "extracted_value_missing"
    display_value = evidence.get("display_value") or extracted_raw
    if original_raw == extracted_raw:
        return STATUS_VERIFIED, display_value, None
    parsed_original = parse_attribute_value(attribute, original_raw)
    parsed_extracted = parse_attribute_value(attribute, extracted_raw)
    if parsed_original is not None and parsed_extracted is not None:
        if parsed_original.normalized_value == parsed_extracted.normalized_value:
            return STATUS_FORMAT_DIFFERENCE, display_value, "formatting_equivalent"
        if attribute == "processor_model":
            original_tokens = extract_sku_tokens(original_raw)
            extracted_tokens = extract_sku_tokens(extracted_raw)
            if (
                original_tokens
                and original_tokens == extracted_tokens
            ):
                return (
                    STATUS_FORMAT_DIFFERENCE,
                    display_value,
                    "same_sku_model_formatting",
                )
        return STATUS_PROPOSED_CHANGE, display_value, "values_differ"
    if normalize_text(original_raw) == normalize_text(extracted_raw):
        return STATUS_FORMAT_DIFFERENCE, display_value, "text_equivalent"
    return STATUS_CANNOT_VERIFY, None, "original_value_not_comparable"


def _unverified_evidence(
    extraction_document: dict[str, Any],
    attribute: str,
    evidence: dict[str, Any],
) -> dict[str, Any]:
    return {
        "attribute": attribute,
        "verified": False,
        "value": None,
        "normalized_value": None,
        "display_value": None,
        "supporting_text": None,
        "extraction_method": evidence.get("extraction_method"),
        "parser_version": extraction_document.get("parser_version"),
        "extraction_timestamp": evidence.get("extraction_timestamp")
        or extraction_document.get("extracted_at"),
        "source_url": extraction_document.get("source_url"),
        "snapshot_id": extraction_document.get("snapshot_id"),
        "reason": evidence.get("reason") or "attribute_not_found",
    }


def _page_identity(
    extraction_document: dict[str, Any],
) -> tuple[set[str], dict[str, Any] | None]:
    attributes = extraction_document.get("attributes") or {}
    tokens: set[str] = set()
    primary: dict[str, Any] | None = None
    for attribute in ("processor_model", "product_name"):
        evidence = attributes.get(attribute) or {}
        if not evidence.get("verified"):
            continue
        if primary is None:
            primary = evidence
        value = evidence.get("value")
        if value:
            tokens.update(extract_sku_tokens(str(value)))
    return tokens, primary


def _identity_evidence(
    extraction_document: dict[str, Any],
    primary: dict[str, Any] | None,
) -> dict[str, Any]:
    if primary is not None:
        return dict(primary)
    attributes = extraction_document.get("attributes") or {}
    fallback = attributes.get("processor_model") or attributes.get("product_name") or {}
    return {
        "attribute": "processor_model",
        "verified": False,
        "value": None,
        "normalized_value": None,
        "display_value": None,
        "supporting_text": None,
        "extraction_method": fallback.get("extraction_method"),
        "parser_version": extraction_document.get("parser_version"),
        "extraction_timestamp": fallback.get("extraction_timestamp")
        or extraction_document.get("extracted_at"),
        "source_url": extraction_document.get("source_url"),
        "snapshot_id": extraction_document.get("snapshot_id"),
        "reason": fallback.get("reason") or "product_identity_missing",
    }


def evaluate_identity(
    entry_identity: Any,
    extraction_document: dict[str, Any],
) -> dict[str, Any]:
    page_tokens, primary = _page_identity(extraction_document)
    evidence = _identity_evidence(extraction_document, primary)
    entry_text = entry_identity.strip() if isinstance(entry_identity, str) else ""
    entry_tokens = extract_sku_tokens(entry_text) if entry_text else set()
    result = {
        "status": "verified",
        "reason": None,
        "entry_sku_tokens": sorted(entry_tokens),
        "page_sku_tokens": sorted(page_tokens),
        "evidence": evidence,
    }
    if not entry_text:
        return {**result, "status": "cannot_verify", "reason": "entry_identity_missing"}
    if not entry_tokens:
        return {
            **result,
            "status": "cannot_verify",
            "reason": "entry_identity_has_no_sku",
        }
    if not page_tokens:
        return {
            **result,
            "status": "cannot_verify",
            "reason": "product_identity_missing",
        }
    if len(page_tokens) > 1:
        return {
            **result,
            "status": "identity_mismatch",
            "reason": "ambiguous_product_identity",
        }
    if len(entry_tokens) > 1:
        return {
            **result,
            "status": "identity_mismatch",
            "reason": "ambiguous_entry_identity",
        }
    if entry_tokens != page_tokens:
        return {
            **result,
            "status": "identity_mismatch",
            "reason": "sku_mismatch",
        }
    return result


def build_entry_comparisons(
    entry: dict[str, Any],
    extraction_document: dict[str, Any],
) -> list[dict[str, Any]]:
    mapping = map_entry_fields(entry.get("original_fields"))
    entry_identity = entry.get("product_key")
    if not isinstance(entry_identity, str) or not entry_identity.strip():
        if "processor_model" in mapping:
            mapped_value = mapping["processor_model"][1]
            entry_identity = str(mapped_value) if mapped_value is not None else None
    extraction_id = extraction_document.get("extraction_id")
    identity = evaluate_identity(entry_identity, extraction_document)
    if identity["status"] != "verified":
        identity_status = (
            STATUS_IDENTITY_MISMATCH
            if identity["status"] == "identity_mismatch"
            else STATUS_CANNOT_VERIFY
        )
        targets = [
            (attribute, mapping[attribute][0], mapping[attribute][1])
            for attribute in SUPPORTED_ATTRIBUTES
            if attribute in mapping
        ]
        if not targets:
            targets = [("processor_model", None, entry_identity)]
        comparisons: list[dict[str, Any]] = []
        for attribute, source_field, original_value in targets:
            evidence = dict(identity["evidence"])
            evidence["verification_reason"] = identity["reason"]
            evidence["entry_sku_tokens"] = identity["entry_sku_tokens"]
            evidence["page_sku_tokens"] = identity["page_sku_tokens"]
            comparisons.append(
                {
                    "field_path": attribute,
                    "source_field": source_field,
                    "original_value": original_value,
                    "proposed_value": None,
                    "comparison_status": identity_status,
                    "evidence_reference": f"{extraction_id}:identity",
                    "evidence": evidence,
                    "verification_reason": identity["reason"],
                }
            )
        return comparisons

    comparisons = []
    attributes = extraction_document.get("attributes") or {}
    for attribute in SUPPORTED_ATTRIBUTES:
        if attribute not in mapping:
            continue
        source_field, original_value = mapping[attribute]
        attribute_evidence = attributes.get(attribute) or {}
        if not attribute_evidence.get("verified"):
            comparisons.append(
                {
                    "field_path": attribute,
                    "source_field": source_field,
                    "original_value": original_value,
                    "proposed_value": None,
                    "comparison_status": STATUS_CANNOT_VERIFY,
                    "evidence_reference": f"{extraction_id}:{attribute}",
                    "evidence": _unverified_evidence(
                        extraction_document,
                        attribute,
                        attribute_evidence,
                    ),
                    "verification_reason": attribute_evidence.get("reason")
                    or "attribute_not_verified",
                }
            )
            continue
        status, proposed_value, reason = compare_field(
            attribute,
            original_value,
            attribute_evidence,
        )
        evidence = dict(attribute_evidence)
        if reason:
            evidence["verification_reason"] = reason
        comparisons.append(
            {
                "field_path": attribute,
                "source_field": source_field,
                "original_value": original_value,
                "proposed_value": proposed_value
                if status != STATUS_CANNOT_VERIFY
                else None,
                "comparison_status": status,
                "evidence_reference": f"{extraction_id}:{attribute}",
                "evidence": evidence,
                "verification_reason": reason,
            }
        )
    return comparisons


__all__ = [
    "FIELD_ALIASES",
    "STATUS_CANNOT_VERIFY",
    "STATUS_FORMAT_DIFFERENCE",
    "STATUS_IDENTITY_MISMATCH",
    "STATUS_PROPOSED_CHANGE",
    "STATUS_VERIFIED",
    "build_entry_comparisons",
    "compare_field",
    "evaluate_identity",
    "map_entry_fields",
]
