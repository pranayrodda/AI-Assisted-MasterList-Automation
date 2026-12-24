"""Task 9D: Build AMD CPU MasterList rows from stored official snapshots and evaluate.

Builds ``MasterList_v3_CPUModel``-shaped rows strictly from stored official
AMD product-page snapshots (no network calls unless explicitly refreshed by
the CLI, no LLM, no invented values) and evaluates them against the uploaded
AMD CPU reference entries using exact SKU identity (``9754 != 9754S``,
``9654 != 9654P``).

Reference list conventions:
- ``CPUModel`` = SKU only (e.g. ``9654``)
- ``Model`` = full name (e.g. ``AMD EPYC 9654``)

Every column in ``REFERENCE_COLUMNS`` receives an explicit field status:
- ``built`` — extracted from the page with verified supporting text
- ``missing_on_page`` — extractable from AMD product pages, absent on this page
- ``not_extractable`` — not published in AMD product-page General Specifications
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any

from pymongo.database import Database

from .catalog_comparison import (
    RECALL_GAP_CATALOG_FETCH_FAILED,
    RECALL_GAP_NOT_IN_CONFIGURED_CATALOGS,
    RECALL_GAP_POSSIBLE_NAMING_MISMATCH,
    _closest_discovered_candidate,
    _GAP_MISMATCH_MIN_SIMILARITY,
    is_amd_source_url,
    load_amd_cpu_reference_entries,
)
from .catalog_discovery import CatalogProduct, latest_snapshot, sku_identity_key
from .catalog_report import _normalize_xlsx_bytes
from .export_service import _create_workbook, _xlsx_cell_value
from .source_fetch_service import SNAPSHOT_COLLECTION
from .spec_extraction.units import (
    clean_display_text,
    normalize_text,
    parse_attribute_value,
)


CPU_LIST_BUILD_VERSION = "cpu-list-builder-v2"

FIELD_STATUS_BUILT = "built"
FIELD_STATUS_MISSING_ON_PAGE = "missing_on_page"
FIELD_STATUS_NOT_EXTRACTABLE = "not_extractable"

# Full MasterList_v3_CPUModel column list, including fields AMD does not publish
# on product pages (marked ``not_extractable``, never guessed).
NOT_EXTRACTABLE_REASONS: dict[str, str] = {
    "Family": "codename_not_published_on_product_page",
    "Architecture": "not_published_in_product_spec_table",
    "Microarchitecture": "not_published_in_product_spec_table",
    "Technology": "process_node_not_published_in_product_spec_table",
    "L1dCache": "not_published_in_product_spec_table",
    "L1iCache": "not_published_in_product_spec_table",
    "L2Cache": "not_published_in_product_spec_table",
}

REFERENCE_COLUMNS: tuple[str, ...] = (
    "CPUModel",
    "Family",
    "SMTSupport",
    "Architecture",
    "No.ofCores",
    "CPUMaxMHz",
    "L3Cache",
    "Model",
    "Microarchitecture",
    "Technology",
    "CPUManufacturer",
    "LaunchDate",
    "L1dCache",
    "L1iCache",
    "L2Cache",
    "MemoryChannels",
    "SystemMemoryType",
    "CPUSocket",
    "Source URL",
)

BUILT_COLUMNS: tuple[str, ...] = (
    "CPUModel",
    "Model",
    "CPUManufacturer",
    "SMTSupport",
    "No.ofCores",
    "CPUMaxMHz",
    "L3Cache",
    "CPUSocket",
    "MemoryChannels",
    "SystemMemoryType",
    "LaunchDate",
    "Source URL",
)

PROVENANCE_COLUMNS: tuple[str, ...] = (
    "source_url",
    "retrieval_date",
    "snapshot_hash",
)

# Columns compared between built rows and reference rows (Source URL excluded
# from value-agreement scoring because AMD has multiple canonical URL trees).
EVALUATED_COLUMNS: tuple[str, ...] = (
    "CPUModel",
    "Model",
    "CPUManufacturer",
    "SMTSupport",
    "No.ofCores",
    "CPUMaxMHz",
    "L3Cache",
    "CPUSocket",
    "MemoryChannels",
    "SystemMemoryType",
    "LaunchDate",
)

_MT_SPEED_RE = re.compile(r"(\d{3,5})\s*(?:mt/s|mhz)", re.IGNORECASE)
_DATE_MDY_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")
_INT_RE = re.compile(r"^\d{1,6}$")


def _iso_date(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return str(value)


def _extract_label_value(lines: list[str], label: str) -> tuple[str | None, str | None]:
    """Return (value, supporting_text) for an exact standalone label line."""
    target = label.casefold()
    for index, raw_line in enumerate(lines):
        if raw_line.strip().casefold() != target:
            continue
        for value_index in range(index + 1, len(lines)):
            candidate = lines[value_index].strip()
            if candidate:
                snippet = "\n".join(lines[index : value_index + 1])
                return candidate, snippet
    return None, None


def _snippet_present(page_text: str, snippet: str | None) -> bool:
    if not snippet or not snippet.strip():
        return False
    return snippet in page_text or normalize_text(snippet) in normalize_text(page_text)


def _normalize_launch_date(raw: str) -> str | None:
    match = _DATE_MDY_RE.fullmatch(raw.strip())
    if not match:
        return None
    month, day, year = int(match.group(1)), int(match.group(2)), int(match.group(3))
    if not (1 <= month <= 12 and 1 <= day <= 31 and 1990 <= year <= 2100):
        return None
    return f"{month:02d}/{day:02d}/{year:04d}"


def _clock_to_mhz(raw: str) -> str | None:
    parsed = parse_attribute_value("boost_clock", raw)
    if parsed is None:
        return None
    mhz = round(float(parsed.normalized_value) * 1000)
    return str(int(mhz)) if mhz > 0 else None


def _compare_values(column: str, built: str, ref: str) -> bool:
    """Deterministic equality check preserving exact identifiers and units."""
    b_clean = clean_display_text(built)
    r_clean = clean_display_text(ref)
    if b_clean == r_clean:
        return True
    if column == "CPUModel":
        b_key, _ = sku_identity_key(b_clean)
        r_key, _ = sku_identity_key(r_clean)
        return b_key is not None and b_key == r_key
    if column == "Model":
        return normalize_text(b_clean) == normalize_text(r_clean)
    if column == "CPUSocket":
        b_p = parse_attribute_value("socket", b_clean)
        r_p = parse_attribute_value("socket", r_clean)
        return bool(b_p and r_p and b_p.normalized_value == r_p.normalized_value)
    if column == "L3Cache":
        b_p = parse_attribute_value("l3_cache", b_clean)
        r_p = parse_attribute_value("l3_cache", r_clean)
        return bool(b_p and r_p and b_p.normalized_value == r_p.normalized_value)
    if column in {"No.ofCores", "MemoryChannels", "CPUMaxMHz"}:
        if _INT_RE.fullmatch(b_clean) and _INT_RE.fullmatch(r_clean):
            return int(b_clean) == int(r_clean)
    if column == "LaunchDate":
        b_d = _normalize_launch_date(b_clean)
        r_d = _normalize_launch_date(r_clean)
        if b_d and r_d:
            return b_d == r_d
    return normalize_text(b_clean) == normalize_text(r_clean)


def build_cpu_row_from_snapshot(
    product: CatalogProduct,
    snapshot: dict[str, Any],
) -> tuple[dict[str, str] | None, dict[str, dict[str, Any]], str | None]:
    """Extract one MasterList_v3_CPUModel-shaped row from a stored snapshot.

    Returns ``(row_or_none, field_evidence, error_reason)``. Every populated
    cell has verified supporting text appearing in ``snapshot['cleaned_page_text']``.
    The returned ``row`` also includes ``source_url``, ``retrieval_date``,
    ``snapshot_hash``, ``field_status``, and ``field_reasons`` metadata keys
    stored inside ``field_evidence`` (or attached cleanly on evaluation rows).
    """
    page_text = str(snapshot.get("cleaned_page_text") or "")
    if not page_text.strip():
        return None, {}, "empty_snapshot"
    lines = page_text.splitlines()
    source_url = str(snapshot.get("canonical_url") or product.url)
    snapshot_hash = str(snapshot.get("content_hash") or "")
    retrieval_date = _iso_date(snapshot.get("fetched_at"))

    evidence: dict[str, dict[str, Any]] = {}
    row: dict[str, str] = {col: "" for col in REFERENCE_COLUMNS}
    row["Source URL"] = source_url

    field_status: dict[str, str] = {}
    field_reasons: dict[str, str] = {}
    for col, reason in NOT_EXTRACTABLE_REASONS.items():
        field_status[col] = FIELD_STATUS_NOT_EXTRACTABLE
        field_reasons[col] = reason

    def record(column: str, value: str, snippet: str, method: str) -> bool:
        if not value or not _snippet_present(page_text, snippet):
            return False
        row[column] = value
        field_status[column] = FIELD_STATUS_BUILT
        field_reasons[column] = ""
        evidence[column] = {
            "status": FIELD_STATUS_BUILT,
            "value": value,
            "supporting_text": snippet,
            "source_url": source_url,
            "retrieval_date": retrieval_date,
            "snapshot_hash": snapshot_hash,
            "method": method,
        }
        return True

    def mark_missing(column: str, reason: str) -> None:
        if column not in field_status:
            field_status[column] = FIELD_STATUS_MISSING_ON_PAGE
            field_reasons[column] = reason
            evidence[column] = {
                "status": FIELD_STATUS_MISSING_ON_PAGE,
                "reason": reason,
                "source_url": source_url,
                "retrieval_date": retrieval_date,
                "snapshot_hash": snapshot_hash,
            }

    # Source URL is always built from the canonical snapshot URL.
    field_status["Source URL"] = FIELD_STATUS_BUILT
    field_reasons["Source URL"] = ""

    # Identity: Name -> Model (full name) and CPUModel (exact SKU only)
    name_raw, name_snippet = _extract_label_value(lines, "Name")
    if not name_raw or not name_snippet:
        name_raw = product.model
        name_snippet = product.model
    model_name = clean_display_text(name_raw)
    sku_key, sku_reason = sku_identity_key(model_name)
    if sku_key is None:
        return None, {}, f"unverifiable_sku:{sku_reason}"

    catalog_key, _ = sku_identity_key(product.model)
    if catalog_key is not None and catalog_key != sku_key:
        return None, {}, f"identity_mismatch:{catalog_key}!={sku_key}"

    if not record("Model", model_name, name_snippet, "label_name_v1"):
        return None, {}, "model_evidence_missing_in_snapshot"
    record("CPUModel", sku_key.upper(), name_snippet, "derived_sku_from_name_v1")

    if is_amd_source_url(source_url) and model_name.casefold().startswith("amd "):
        record("CPUManufacturer", "AMD", name_snippet, "derived_amd_from_name_and_url_v1")
    else:
        mark_missing("CPUManufacturer", "manufacturer_not_verified_on_page")

    cores_raw, cores_snippet = _extract_label_value(lines, "# of CPU Cores")
    cores_int: int | None = None
    if cores_raw and cores_snippet:
        parsed_cores = parse_attribute_value("core_count", cores_raw)
        if parsed_cores is not None:
            cores_int = int(parsed_cores.normalized_value)
            record("No.ofCores", str(cores_int), cores_snippet, "label_cores_v1")
        else:
            mark_missing("No.ofCores", "unparseable_cores_label")
    else:
        mark_missing("No.ofCores", "cores_label_missing_on_page")

    threads_raw, threads_snippet = _extract_label_value(lines, "# of Threads")
    if (
        cores_int is not None
        and cores_snippet
        and threads_raw
        and threads_snippet
    ):
        parsed_threads = parse_attribute_value("thread_count", threads_raw)
        if parsed_threads is not None:
            threads_int = int(parsed_threads.normalized_value)
            smt_val = "Yes" if threads_int > cores_int else "No"
            record(
                "SMTSupport",
                smt_val,
                threads_snippet,
                "derived_from_cores_and_threads_v1",
            )
            evidence["SMTSupport"]["supporting_text"] = (
                f"{cores_snippet} | {threads_snippet}"
            )
        else:
            mark_missing("SMTSupport", "unparseable_threads_label")
    else:
        mark_missing("SMTSupport", "cores_or_threads_missing_on_page")

    boost_raw, boost_snippet = _extract_label_value(lines, "Max. Boost Clock")
    if boost_raw and boost_snippet:
        mhz = _clock_to_mhz(boost_raw)
        if mhz is not None:
            record("CPUMaxMHz", mhz, boost_snippet, "label_boost_clock_mhz_v1")
        else:
            mark_missing("CPUMaxMHz", "unparseable_boost_clock")
    else:
        mark_missing("CPUMaxMHz", "boost_clock_label_missing_on_page")

    l3_raw, l3_snippet = _extract_label_value(lines, "L3 Cache")
    if l3_raw and l3_snippet:
        parsed_l3 = parse_attribute_value("l3_cache", l3_raw)
        if parsed_l3 is not None:
            record("L3Cache", parsed_l3.display_value, l3_snippet, "label_l3_cache_v1")
        else:
            mark_missing("L3Cache", "unparseable_l3_cache")
    else:
        mark_missing("L3Cache", "l3_cache_label_missing_on_page")

    platform_raw, platform_snippet = _extract_label_value(lines, "Platform")
    if not platform_raw:
        platform_raw, platform_snippet = _extract_label_value(lines, "Socket")
    if platform_raw and platform_snippet:
        parsed_socket = parse_attribute_value("socket", platform_raw)
        if parsed_socket is not None:
            record(
                "CPUSocket",
                parsed_socket.display_value,
                platform_snippet,
                "label_platform_socket_v1",
            )
        else:
            mark_missing("CPUSocket", "unparseable_socket_label")
    else:
        mark_missing("CPUSocket", "platform_socket_label_missing_on_page")

    mem_ch_raw, mem_ch_snippet = _extract_label_value(lines, "Memory Channels")
    if mem_ch_raw and mem_ch_snippet and _INT_RE.fullmatch(mem_ch_raw.strip()):
        record(
            "MemoryChannels",
            str(int(mem_ch_raw.strip())),
            mem_ch_snippet,
            "label_memory_channels_v1",
        )
    else:
        mark_missing("MemoryChannels", "memory_channels_missing_on_page")

    mem_type_raw, mem_type_snippet = _extract_label_value(lines, "System Memory Type")
    mem_spec_raw, mem_spec_snippet = _extract_label_value(
        lines, "System Memory Specification"
    )
    if mem_type_raw and mem_type_snippet:
        mem_type = clean_display_text(mem_type_raw).upper()
        if mem_spec_raw and mem_spec_snippet:
            speed_match = _MT_SPEED_RE.search(mem_spec_raw)
            if speed_match and _snippet_present(page_text, mem_spec_snippet):
                combined = f"{mem_type}-{speed_match.group(1)}"
                record(
                    "SystemMemoryType",
                    combined,
                    mem_type_snippet,
                    "label_memory_type_and_speed_v1",
                )
                evidence["SystemMemoryType"]["supporting_text"] = (
                    f"{mem_type_snippet} | {mem_spec_snippet}"
                )
            else:
                record(
                    "SystemMemoryType",
                    mem_type,
                    mem_type_snippet,
                    "label_memory_type_v1",
                )
        else:
            record(
                "SystemMemoryType",
                mem_type,
                mem_type_snippet,
                "label_memory_type_v1",
            )
    else:
        mark_missing("SystemMemoryType", "system_memory_type_missing_on_page")

    launch_raw, launch_snippet = _extract_label_value(lines, "Launch Date")
    if launch_raw and launch_snippet:
        normalized_date = _normalize_launch_date(launch_raw)
        if normalized_date is not None:
            record(
                "LaunchDate",
                normalized_date,
                launch_snippet,
                "label_launch_date_v1",
            )
        else:
            mark_missing("LaunchDate", "unparseable_launch_date")
    else:
        mark_missing("LaunchDate", "launch_date_missing_on_page")

    evidence["_meta"] = {
        "source_url": source_url,
        "retrieval_date": retrieval_date,
        "snapshot_hash": snapshot_hash,
        "field_status": field_status,
        "field_reasons": field_reasons,
    }
    return row, evidence, None


def collect_products_from_stored_catalogs(
    database: Database,
    catalog_urls: list[str] | None = None,
) -> tuple[list[CatalogProduct], list[dict[str, str]]]:
    """Read discovered products strictly from stored catalog snapshots."""
    query: dict[str, Any] = {
        "fetch_status": "success",
        "discovered_products": {"$exists": True},
    }
    if catalog_urls:
        query["canonical_url"] = {"$in": list(catalog_urls)}
    latest_by_catalog: dict[str, dict[str, Any]] = {}
    for snap in (
        database[SNAPSHOT_COLLECTION]
        .find(query)
        .sort([("fetched_at", -1), ("snapshot_id", -1)])
    ):
        url = str(snap.get("canonical_url") or "")
        if url and url not in latest_by_catalog:
            latest_by_catalog[url] = snap

    products_by_url: dict[str, CatalogProduct] = {}
    failures: list[dict[str, str]] = []
    if catalog_urls:
        for url in catalog_urls:
            if url not in latest_by_catalog:
                failures.append({"catalog_url": url, "error_category": "snapshot_not_found"})

    for snap in latest_by_catalog.values():
        raw_items = snap.get("discovered_products") or []
        if not isinstance(raw_items, list):
            continue
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            product = CatalogProduct.from_document(item)
            if product.url and product.model and product.url not in products_by_url:
                products_by_url[product.url] = product

    ordered = sorted(
        products_by_url.values(),
        key=lambda p: (p.model.casefold(), p.model, p.url),
    )
    return ordered, failures


def build_and_evaluate_cpu_list(
    database: Database,
    *,
    catalog_urls: list[str] | None = None,
    reference_entries: list[dict[str, Any]] | None = None,
    user_agent: str | None = None,
    list_type: str = "CPU",
    vendor: str = "AMD",
) -> dict[str, Any]:
    """Build AMD CPU list from stored snapshots and evaluate vs reference list."""
    products, catalog_failures = collect_products_from_stored_catalogs(
        database,
        catalog_urls=catalog_urls,
    )
    refs = (
        reference_entries
        if reference_entries is not None
        else load_amd_cpu_reference_entries(database)
    )

    built_rows: list[dict[str, Any]] = []
    built_evidence: dict[str, dict[str, dict[str, Any]]] = {}
    built_by_key: dict[str, dict[str, Any]] = {}
    skipped_products: list[dict[str, str]] = []
    failed_models: dict[str, str] = {}
    field_status_totals: dict[str, Counter[str]] = {
        col: Counter() for col in REFERENCE_COLUMNS
    }

    for product in products:
        snap = latest_snapshot(database, product.url)
        if snap is None:
            skipped_products.append(
                {
                    "model": product.model,
                    "url": product.url,
                    "reason": "snapshot_not_found",
                }
            )
            key, _ = sku_identity_key(product.model)
            if key:
                failed_models[key] = product.model
            continue
        row, evidence, error = build_cpu_row_from_snapshot(product, snap)
        if row is None:
            skipped_products.append(
                {
                    "model": product.model,
                    "url": product.url,
                    "reason": error or "build_failed",
                }
            )
            key, _ = sku_identity_key(product.model)
            if key:
                failed_models[key] = product.model
            continue
        meta = evidence.get("_meta") or {}
        for col in REFERENCE_COLUMNS:
            st = (meta.get("field_status") or {}).get(col, FIELD_STATUS_MISSING_ON_PAGE)
            field_status_totals[col][st] += 1
        enriched_row: dict[str, Any] = dict(row)
        enriched_row["source_url"] = meta.get("source_url", row["Source URL"])
        enriched_row["retrieval_date"] = meta.get("retrieval_date", "")
        enriched_row["snapshot_hash"] = meta.get("snapshot_hash", "")
        enriched_row["field_status"] = dict(meta.get("field_status") or {})
        enriched_row["field_reasons"] = dict(meta.get("field_reasons") or {})
        built_rows.append(enriched_row)
        sku_key, _ = sku_identity_key(row["CPUModel"])
        if sku_key:
            built_by_key[sku_key] = enriched_row
            built_evidence[sku_key] = evidence

    built_rows.sort(
        key=lambda r: (str(r["CPUModel"]).casefold(), str(r["CPUModel"]), str(r["Source URL"]))
    )
    built_models = sorted(
        {str(r["Model"]) for r in built_rows},
        key=lambda value: (value.casefold(), value),
    )

    matched_pairs: list[tuple[dict[str, Any], dict[str, Any], str]] = []
    missing_rows: list[dict[str, str]] = []
    matched_built_keys: set[str] = set()
    failed_catalog_urls = {f["catalog_url"].rstrip("/") for f in catalog_failures}

    for entry in refs:
        orig = entry.get("original_fields") or {}
        ref_sku = str(orig.get("CPUModel") or entry.get("product_key") or "").strip()
        ref_model = str(orig.get("Model") or ref_sku).strip()
        ref_url = str(entry.get("source_url") or orig.get("Source URL") or "").strip()
        ref_key, _ = sku_identity_key(ref_sku or ref_model)
        if ref_key is not None and ref_key in built_by_key:
            matched_pairs.append((built_by_key[ref_key], orig, ref_key))
            matched_built_keys.add(ref_key)
            continue

        if ref_key is not None and ref_key in failed_models:
            reason = RECALL_GAP_CATALOG_FETCH_FAILED
            suggestion = failed_models[ref_key]
        elif any(
            ref_url.rstrip("/") == fu or ref_url.rstrip("/").startswith(f"{fu}/")
            for fu in failed_catalog_urls
        ):
            reason = RECALL_GAP_CATALOG_FETCH_FAILED
            suggestion = ""
        else:
            candidate, score = _closest_discovered_candidate(ref_sku or ref_model, built_models)
            if candidate is not None and score >= _GAP_MISMATCH_MIN_SIMILARITY:
                reason = RECALL_GAP_POSSIBLE_NAMING_MISMATCH
                suggestion = candidate
            else:
                reason = RECALL_GAP_NOT_IN_CONFIGURED_CATALOGS
                suggestion = ""
        missing_rows.append(
            {
                "CPUModel": ref_sku,
                "Model": ref_model,
                "source_url": ref_url,
                "reason": reason,
                "candidate_suggestion": suggestion,
            }
        )

    missing_rows.sort(key=lambda r: (r["CPUModel"].casefold(), r["CPUModel"], r["source_url"]))
    missing_by_reason = dict(
        sorted(Counter(row["reason"] for row in missing_rows).items())
    )

    extra_rows = [
        {
            "CPUModel": str(row["CPUModel"]),
            "Model": str(row["Model"]),
            "source_url": str(row["Source URL"]),
        }
        for row in built_rows
        if (sku_identity_key(str(row["CPUModel"]))[0] or "") not in matched_built_keys
    ]

    column_stats: dict[str, dict[str, Any]] = {}
    disagreements: list[dict[str, Any]] = []
    for col in EVALUATED_COLUMNS:
        comparable = 0
        agree = 0
        disagree = 0
        built_missing = 0
        ref_missing = 0
        for built_row, ref_orig, sku_key in matched_pairs:
            b_val = str(built_row.get(col) or "").strip()
            r_val = str(ref_orig.get(col) or "").strip()
            if not b_val and not r_val:
                continue
            if not b_val:
                built_missing += 1
                continue
            if not r_val:
                ref_missing += 1
                continue
            comparable += 1
            if _compare_values(col, b_val, r_val):
                agree += 1
            else:
                disagree += 1
                ev = built_evidence.get(sku_key, {}).get(col, {})
                disagreements.append(
                    {
                        "sku": str(built_row["CPUModel"]),
                        "model": str(built_row["Model"]),
                        "column": col,
                        "built_value": b_val,
                        "reference_value": r_val,
                        "source_url": str(built_row["Source URL"]),
                        "retrieval_date": str(built_row.get("retrieval_date") or ""),
                        "snapshot_hash": str(ev.get("snapshot_hash", "")),
                        "evidence_snippet": str(ev.get("supporting_text", "")),
                    }
                )
        pct = round((agree / comparable) * 100.0, 2) if comparable else None
        column_stats[col] = {
            "comparable": comparable,
            "agree": agree,
            "disagree": disagree,
            "built_missing": built_missing,
            "ref_missing": ref_missing,
            "agreement_pct": pct,
        }

    disagreements.sort(key=lambda d: (d["sku"].casefold(), d["sku"], d["column"]))

    # Deterministic fingerprint covers built content, missing, and disagreements.
    fingerprint = hashlib.sha256(
        json.dumps(
            {
                "version": CPU_LIST_BUILD_VERSION,
                "list_type": list_type,
                "vendor": vendor,
                "rows": [
                    {col: r.get(col, "") for col in REFERENCE_COLUMNS + ("snapshot_hash",)}
                    for r in built_rows
                ],
                "missing": missing_rows,
                "disagreements": disagreements,
            },
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
    ).hexdigest()[:16]

    return {
        "build_id": f"build-{fingerprint}",
        "builder_version": CPU_LIST_BUILD_VERSION,
        "list_type": list_type,
        "vendor": vendor,
        "user_agent": user_agent or "",
        "rows_built": len(built_rows),
        "reference_rows": len(refs),
        "matched": len(matched_pairs),
        "missing_total": len(missing_rows),
        "missing_by_reason": missing_by_reason,
        "extra_total": len(extra_rows),
        "skipped_products": skipped_products,
        "catalog_failures": catalog_failures,
        "field_status_summary": {
            col: dict(sorted(counter.items()))
            for col, counter in field_status_totals.items()
        },
        "per_column_agreement": column_stats,
        "disagreements": disagreements,
        "missing": missing_rows,
        "extra": extra_rows,
        "built_rows": built_rows,
    }


def render_cpu_list_evaluation_xlsx(evaluation: dict[str, Any]) -> bytes:
    """Render deterministic XLSX evaluation report for Task 9D with Build Info."""
    workbook = _create_workbook()

    # Build Info sheet (first tab)
    info = workbook.active
    info.title = "Build Info"
    info.append(["key", "value"])
    for key in (
        "build_id",
        "builder_version",
        "list_type",
        "vendor",
        "user_agent",
        "rows_built",
        "reference_rows",
        "matched",
        "missing_total",
        "extra_total",
    ):
        info.append([key, _xlsx_cell_value(evaluation.get(key, ""))])
    for reason, count in sorted((evaluation.get("missing_by_reason") or {}).items()):
        info.append([f"missing_{reason}", count])
    info.append(["disagreements_total", len(evaluation.get("disagreements") or [])])
    info.append(["skipped_products", len(evaluation.get("skipped_products") or [])])
    info.append(["catalog_failures", len(evaluation.get("catalog_failures") or [])])

    # Field Status sheet (built | missing_on_page | not_extractable counts per column)
    status_sheet = workbook.create_sheet("Field Status")
    status_sheet.append(["column", FIELD_STATUS_BUILT, FIELD_STATUS_MISSING_ON_PAGE, FIELD_STATUS_NOT_EXTRACTABLE])
    fs_summary = evaluation.get("field_status_summary") or {}
    for col in REFERENCE_COLUMNS:
        counts = fs_summary.get(col) or {}
        status_sheet.append(
            [
                col,
                counts.get(FIELD_STATUS_BUILT, 0),
                counts.get(FIELD_STATUS_MISSING_ON_PAGE, 0),
                counts.get(FIELD_STATUS_NOT_EXTRACTABLE, 0),
            ]
        )

    # Built CPU list sheet with provenance
    built_sheet = workbook.create_sheet("Built CPU List")
    built_headers = list(REFERENCE_COLUMNS) + list(PROVENANCE_COLUMNS)
    built_sheet.append(built_headers)
    for row in evaluation.get("built_rows") or []:
        built_sheet.append([_xlsx_cell_value(row.get(col, "")) for col in built_headers])

    # Column agreement sheet
    col_sheet = workbook.create_sheet("Column Agreement")
    col_sheet.append(
        ["column", "comparable", "agree", "disagree", "built_missing", "ref_missing", "agreement_pct"]
    )
    for col in EVALUATED_COLUMNS:
        st = (evaluation.get("per_column_agreement") or {}).get(col) or {}
        col_sheet.append(
            [
                col,
                st.get("comparable", 0),
                st.get("agree", 0),
                st.get("disagree", 0),
                st.get("built_missing", 0),
                st.get("ref_missing", 0),
                st.get("agreement_pct", ""),
            ]
        )

    # Disagreements sheet
    dis_sheet = workbook.create_sheet("Disagreements")
    dis_sheet.append(
        ["sku", "model", "column", "built_value", "reference_value", "source_url", "retrieval_date", "snapshot_hash", "evidence_snippet"]
    )
    for item in evaluation.get("disagreements") or []:
        dis_sheet.append(
            [
                _xlsx_cell_value(item.get("sku", "")),
                _xlsx_cell_value(item.get("model", "")),
                _xlsx_cell_value(item.get("column", "")),
                _xlsx_cell_value(item.get("built_value", "")),
                _xlsx_cell_value(item.get("reference_value", "")),
                _xlsx_cell_value(item.get("source_url", "")),
                _xlsx_cell_value(item.get("retrieval_date", "")),
                _xlsx_cell_value(item.get("snapshot_hash", "")),
                _xlsx_cell_value(item.get("evidence_snippet", "")),
            ]
        )

    # Missing sheet
    miss_sheet = workbook.create_sheet("Missing")
    miss_sheet.append(["CPUModel", "Model", "source_url", "reason", "candidate_suggestion"])
    for row in evaluation.get("missing") or []:
        miss_sheet.append(
            [
                _xlsx_cell_value(row.get("CPUModel", "")),
                _xlsx_cell_value(row.get("Model", "")),
                _xlsx_cell_value(row.get("source_url", "")),
                _xlsx_cell_value(row.get("reason", "")),
                _xlsx_cell_value(row.get("candidate_suggestion", "")),
            ]
        )

    # Extra sheet
    extra_sheet = workbook.create_sheet("Extra")
    extra_sheet.append(["CPUModel", "Model", "source_url"])
    for row in evaluation.get("extra") or []:
        extra_sheet.append(
            [
                _xlsx_cell_value(row.get("CPUModel", "")),
                _xlsx_cell_value(row.get("Model", "")),
                _xlsx_cell_value(row.get("source_url", "")),
            ]
        )

    buffer = BytesIO()
    workbook.save(buffer)
    return _normalize_xlsx_bytes(buffer.getvalue())


def write_cpu_list_evaluation_xlsx(
    output_path: str | Path,
    evaluation: dict[str, Any],
) -> tuple[str, str]:
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    raw = render_cpu_list_evaluation_xlsx(evaluation)
    target.write_bytes(raw)
    return str(target), hashlib.sha256(raw).hexdigest()


def write_cpu_list_evaluation_json(
    output_path: str | Path,
    evaluation: dict[str, Any],
) -> tuple[str, str]:
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(evaluation, sort_keys=True, indent=2, ensure_ascii=False, default=str).encode("utf-8")
    target.write_bytes(raw)
    return str(target), hashlib.sha256(raw).hexdigest()


__all__ = [
    "BUILT_COLUMNS",
    "CPU_LIST_BUILD_VERSION",
    "EVALUATED_COLUMNS",
    "FIELD_STATUS_BUILT",
    "FIELD_STATUS_MISSING_ON_PAGE",
    "FIELD_STATUS_NOT_EXTRACTABLE",
    "NOT_EXTRACTABLE_REASONS",
    "PROVENANCE_COLUMNS",
    "REFERENCE_COLUMNS",
    "build_and_evaluate_cpu_list",
    "build_cpu_row_from_snapshot",
    "collect_products_from_stored_catalogs",
    "render_cpu_list_evaluation_xlsx",
    "write_cpu_list_evaluation_json",
    "write_cpu_list_evaluation_xlsx",
]
