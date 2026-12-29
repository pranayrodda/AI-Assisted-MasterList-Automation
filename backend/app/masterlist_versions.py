"""Artifact-backed versioned MasterList XLSX store.

Stores draft and published MasterList versions as XLSX files on disk under
``settings.masterlist_artifact_dir`` (outside Git) with a lightweight
``manifest.json`` metadata index. Published MasterLists are NEVER stored as
MongoDB collections, and original reference files / ``uploaded_entries`` are
never modified.

Reuses:
- ``cpu_list_builder`` for schema columns and extraction evidence
- ``catalog_proposals`` for approved-only proposal re-validation and changelog
- ``export_service._create_workbook`` / ``_xlsx_cell_value`` for safe XLSX
- ``catalog_report._normalize_xlsx_bytes`` for byte-deterministic output
"""

from __future__ import annotations

import copy
import hashlib
import json
import xml.etree.ElementTree as _stdlib_etree
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any

from pymongo import ASCENDING, DESCENDING
from pymongo.database import Database

from .aws_ec2_adapter import (
    CATEGORY_INSTANCE_TYPE,
    INSTANCE_TYPE_COLUMNS,
    LIST_TYPE_INSTANCE,
    load_aws_instancetype_reference_entries,
)
from .catalog_comparison import load_amd_cpu_reference_entries
from .catalog_discovery import sku_identity_key
from .catalog_proposals import (
    ACTION_APPROVE,
    CATALOG_DECISIONS_COLLECTION,
    CATALOG_PROPOSALS_COLLECTION,
    CHANGELOG_HEADERS,
    PROPOSAL_TYPE_ADD,
    PROPOSAL_TYPE_UPDATE,
    STATUS_APPROVED,
    STATUS_NEEDS_CHANGES,
    STATUS_PENDING,
    STATUS_REJECTED,
    _validate_approved_proposal_for_export,
)
from .catalog_report import _normalize_xlsx_bytes
from .cpu_list_builder import REFERENCE_COLUMNS
from .export_service import _create_workbook, _xlsx_cell_value
from .spec_comparison import map_entry_fields
from .spec_extraction.units import clean_display_text, normalize_text


MANIFEST_FILENAME = "manifest.json"
VERSIONS_SUBDIR = "versions"
DRAFTS_SUBDIR = "drafts"
DEFAULT_CATEGORY = "CPU"
MASTERLIST_FORMAT_VERSION = "masterlist-xlsx-v1"


class MasterListVersionError(Exception):
    """Structured error for versioned MasterList artifact operations."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _artifact_root(artifact_dir: str | Path) -> Path:
    root = Path(artifact_dir)
    root.mkdir(parents=True, exist_ok=True)
    (root / VERSIONS_SUBDIR).mkdir(parents=True, exist_ok=True)
    (root / DRAFTS_SUBDIR).mkdir(parents=True, exist_ok=True)
    return root


def _manifest_path(artifact_dir: str | Path) -> Path:
    return _artifact_root(artifact_dir) / MANIFEST_FILENAME


def _load_manifest(artifact_dir: str | Path) -> dict[str, Any]:
    path = _manifest_path(artifact_dir)
    if not path.exists():
        return {"versions": [], "drafts": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {"versions": [], "drafts": []}
        data.setdefault("versions", [])
        data.setdefault("drafts", [])
        return data
    except (OSError, ValueError):
        return {"versions": [], "drafts": []}


def _save_manifest(artifact_dir: str | Path, manifest: dict[str, Any]) -> None:
    path = _manifest_path(artifact_dir)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False),
        encoding="utf-8",
    )
    tmp.replace(path)


def _load_workbook_safe(raw: bytes) -> Any:
    """Load an XLSX workbook without mutating global ElementTree namespace map."""
    namespace_map = dict(getattr(_stdlib_etree, "_namespace_map", {}))
    try:
        from openpyxl import load_workbook
    finally:
        if hasattr(_stdlib_etree, "_namespace_map"):
            _stdlib_etree._namespace_map.clear()
            _stdlib_etree._namespace_map.update(namespace_map)
    return load_workbook(BytesIO(raw), read_only=True, data_only=True)


def _read_rows_from_xlsx(path: Path, sheet_name: str = "MasterList") -> tuple[list[str], list[dict[str, str]]]:
    wb = _load_workbook_safe(path.read_bytes())
    try:
        if sheet_name not in wb.sheetnames:
            return [], []
        ws = wb[sheet_name]
        iter_rows = ws.iter_rows(values_only=True)
        header_row = next(iter_rows, None)
        if not header_row:
            return [], []
        headers = [str(cell or "").strip() for cell in header_row]
        rows: list[dict[str, str]] = []
        for values in iter_rows:
            row = {
                headers[idx]: "" if values[idx] is None else str(values[idx])
                for idx in range(min(len(headers), len(values)))
                if headers[idx]
            }
            if any(v.strip() for v in row.values()):
                rows.append(row)
        return [h for h in headers if h], rows
    finally:
        wb.close()


def _ordered_columns(records: list[dict[str, Any]], category: str = DEFAULT_CATEGORY) -> list[str]:
    """Preserve exact MasterList v3 column order for the category."""
    base_cols = INSTANCE_TYPE_COLUMNS if category == CATEGORY_INSTANCE_TYPE else REFERENCE_COLUMNS
    cols: list[str] = []
    seen: set[str] = set()
    for col in base_cols:
        cols.append(col)
        seen.add(col)
    for row in records:
        for key in row:
            if key not in seen:
                cols.append(key)
                seen.add(key)
    return cols


def _row_identity_key(row: dict[str, Any], category: str) -> str | None:
    if category == CATEGORY_INSTANCE_TYPE:
        it = str(row.get("instanceType") or "").strip()
        return it.casefold() or None
    sku_text = str(row.get("CPUModel") or row.get("Model") or "").strip()
    key, _ = sku_identity_key(sku_text)
    return key


def _row_sort_key(row: dict[str, Any], category: str) -> tuple[str, str, str]:
    primary = str(row.get("instanceType") if category == CATEGORY_INSTANCE_TYPE else row.get("CPUModel") or "")
    return (primary.casefold(), primary, str(row.get("Source URL") or ""))


def _category_versions(manifest: dict[str, Any], category: str) -> list[dict[str, Any]]:
    return sorted(
        [
            v
            for v in (manifest.get("versions") or [])
            if str(v.get("category") or DEFAULT_CATEGORY) == category
        ],
        key=lambda v: int(v.get("version") or 0),
        reverse=True,
    )


def load_baseline_rows(
    database: Database,
    artifact_dir: str | Path,
    category: str = DEFAULT_CATEGORY,
) -> tuple[list[dict[str, Any]], int | None, str]:
    """Load rows from latest published XLSX artifact, else reference entries.

    Returns ``(rows_copy, previous_version_or_none, source_label)``.
    """
    manifest = _load_manifest(artifact_dir)
    versions = _category_versions(manifest, category)
    if versions:
        latest = versions[0]
        xlsx_path = _artifact_root(artifact_dir) / VERSIONS_SUBDIR / str(latest["filename"])
        if xlsx_path.exists():
            _headers, rows = _read_rows_from_xlsx(xlsx_path, "MasterList")
            return rows, int(latest["version"]), f"published_v{latest['version']}"

    entries = (
        load_aws_instancetype_reference_entries(database)
        if category == CATEGORY_INSTANCE_TYPE
        else load_amd_cpu_reference_entries(database)
    )
    records = [copy.deepcopy(entry.get("original_fields") or {}) for entry in entries]
    return records, None, "uploaded_reference_entries"


def render_masterlist_xlsx(
    *,
    info_rows: list[tuple[str, Any]],
    records: list[dict[str, Any]],
    changelog: list[dict[str, Any]] | None = None,
    evidence_rows: list[dict[str, Any]] | None = None,
    conflicts: list[dict[str, Any]] | None = None,
    category: str = DEFAULT_CATEGORY,
) -> bytes:
    """Render a byte-deterministic MasterList XLSX artifact."""
    workbook = _create_workbook()

    info = workbook.active
    info.title = "Version Info"
    info.append(["key", "value"])
    for key, value in info_rows:
        info.append([key, _xlsx_cell_value(value)])

    headers = _ordered_columns(records, category=category)
    data_sheet = workbook.create_sheet("MasterList")
    data_sheet.append(headers)
    for row in records:
        data_sheet.append([_xlsx_cell_value(row.get(col, "")) for col in headers])

    if changelog is not None:
        cl_sheet = workbook.create_sheet("Changelog")
        cl_sheet.append(list(CHANGELOG_HEADERS))
        for item in changelog:
            cl_sheet.append([_xlsx_cell_value(item.get(col, "")) for col in CHANGELOG_HEADERS])

    if evidence_rows is not None:
        ev_sheet = workbook.create_sheet("Source Evidence")
        ev_headers = ("sku", "model", "status", "field", "old_value", "proposed_value", "source_url", "snapshot_hash", "evidence_snippet")
        ev_sheet.append(list(ev_headers))
        for item in evidence_rows:
            ev_sheet.append([_xlsx_cell_value(item.get(col, "")) for col in ev_headers])

    if conflicts is not None:
        cf_sheet = workbook.create_sheet("Blocked Conflicts")
        cf_sheet.append(["proposal_id", "reason", "column", "current_value", "expected_old_value"])
        for item in conflicts:
            cf_sheet.append(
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


def _records_content_hash(records: list[dict[str, Any]], changelog: list[dict[str, Any]]) -> str:
    payload = json.dumps(
        {"format": MASTERLIST_FORMAT_VERSION, "records": records, "changelog": changelog},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def generate_draft_xlsx(
    database: Database,
    artifact_dir: str | Path,
    *,
    job_id: str,
    run_id: str,
    findings: list[dict[str, Any]],
    built_rows: list[dict[str, Any]] | None = None,
    category: str = DEFAULT_CATEGORY,
) -> dict[str, Any]:
    """Generate a draft XLSX artifact without auto-publishing or deleting rows.

    Verified unchanged entries are retained from the previous published version
    (or reference entries); existing values are preserved when source evidence
    is missing; new products and factual changes are recorded in Source Evidence
    for SME review and NOT applied to the published MasterList.
    """
    records, prev_version, source_label = load_baseline_rows(
        database, artifact_dir, category=category
    )
    records.sort(key=lambda r: _row_sort_key(r, category))

    built_by_sku: dict[str, dict[str, Any]] = {}
    for row in built_rows or []:
        key, _ = sku_identity_key(str(row.get("CPUModel") or ""))
        if key:
            built_by_sku[key] = row

    # Never invent missing specs or overwrite existing published values in a draft.
    # Record proposed additions/changes in Source Evidence for SME review.
    evidence_rows: list[dict[str, Any]] = []
    new_count = 0
    changed_count = 0
    unchanged_count = 0
    for f in findings:
        category = str(f.get("category") or "")
        model = clean_display_text(f.get("model") or "")
        sku_key, _ = sku_identity_key(model)
        sku = sku_key.upper() if sku_key else model
        if category == "new_product":
            new_count += 1
            status = "pending_new_product"
        elif category == "existing_changed":
            changed_count += 1
            status = "pending_change"
        elif category == "existing_verified":
            unchanged_count += 1
            status = "verified_unchanged"
        else:
            status = category or "unverifiable"
        evidence_rows.append(
            {
                "sku": sku,
                "model": model,
                "status": status,
                "field": str(f.get("field") or ""),
                "old_value": f.get("old_value", ""),
                "proposed_value": f.get("new_value", ""),
                "source_url": str(f.get("source_url") or ""),
                "snapshot_hash": str(f.get("snapshot_hash") or ""),
                "evidence_snippet": str(f.get("evidence_snippet") or ""),
            }
        )

    evidence_rows.sort(
        key=lambda e: (e["status"], e["sku"].casefold(), e["field"], e["source_url"])
    )

    content_hash = _records_content_hash(records, [])
    info_rows: list[tuple[str, Any]] = [
        ("status", "draft_not_published"),
        ("format_version", MASTERLIST_FORMAT_VERSION),
        ("category", category),
        ("job_id", job_id),
        ("run_id", run_id),
        ("baseline_source", source_label),
        ("previous_version", prev_version if prev_version is not None else "reference_v3"),
        ("retained_rows", len(records)),
        ("verified_unchanged_findings", unchanged_count),
        ("pending_new_products", new_count),
        ("pending_changed_values", changed_count),
        ("content_hash", content_hash),
    ]
    raw = render_masterlist_xlsx(
        info_rows=info_rows,
        records=records,
        changelog=[],
        evidence_rows=evidence_rows,
        category=category,
    )
    prefix = "instancetype_draft_" if category == CATEGORY_INSTANCE_TYPE else "masterlist_draft_"
    filename = f"{prefix}{job_id}.xlsx"
    target = _artifact_root(artifact_dir) / DRAFTS_SUBDIR / filename
    target.write_bytes(raw)
    file_sha256 = hashlib.sha256(raw).hexdigest()

    meta = {
        "job_id": job_id,
        "run_id": run_id,
        "category": category,
        "filename": filename,
        "path": str(target),
        "sha256": file_sha256,
        "content_hash": content_hash,
        "previous_version": prev_version,
        "retained_rows": len(records),
        "unchanged_count": unchanged_count,
        "new_count": new_count,
        "changed_count": changed_count,
        "created_at": _utc_now_iso(),
    }
    manifest = _load_manifest(artifact_dir)
    manifest["drafts"] = [d for d in manifest["drafts"] if d.get("job_id") != job_id]
    manifest["drafts"].append(meta)
    _save_manifest(artifact_dir, manifest)
    return meta


def publish_approved_version(
    database: Database,
    artifact_dir: str | Path,
    *,
    reviewer_id: str,
    confirm: bool,
    run_id: str | None = None,
    built_rows: list[dict[str, Any]] | None = None,
    category: str = DEFAULT_CATEGORY,
) -> dict[str, Any]:
    """Publish the next MasterList XLSX artifact applying ONLY approved proposals.

    Requires explicit ``confirm=True`` and non-blank ``reviewer_id``.
    Never deletes absent products, preserves existing values when evidence is
    missing, re-validates approved proposals against stored snapshots/findings,
    and writes an immutable versioned XLSX artifact.
    """
    if not confirm:
        raise MasterListVersionError(
            422,
            "Explicit confirmation (confirm=true) is required to publish a MasterList version.",
        )
    publisher = (reviewer_id or "").strip()
    if not publisher:
        raise MasterListVersionError(422, "reviewer_id must not be blank.")

    target_list_type = LIST_TYPE_INSTANCE if category == CATEGORY_INSTANCE_TYPE else "CPU"
    base_cols = INSTANCE_TYPE_COLUMNS if category == CATEGORY_INSTANCE_TYPE else REFERENCE_COLUMNS

    records, prev_version, source_label = load_baseline_rows(
        database, artifact_dir, category=category
    )
    by_key: dict[str, list[dict[str, Any]]] = {}
    for row in records:
        key = _row_identity_key(row, category)
        if key is not None:
            by_key.setdefault(key, []).append(row)

    built_by_key: dict[str, dict[str, Any]] = {}
    for row in built_rows or []:
        key = _row_identity_key(row, category)
        if key:
            built_by_key[key] = row

    query: dict[str, Any] = {"list_type": target_list_type}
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
    ignored_changes = sum(1 for p in all_proposals if p.get("review_status") == STATUS_NEEDS_CHANGES)

    # Detect conflicting approved proposals targeting the same (key, field).
    by_target: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for p in approved:
        raw_id = str(p.get("sku") or p.get("model") or "").strip()
        k = raw_id.casefold() if category == CATEGORY_INSTANCE_TYPE else sku_identity_key(raw_id)[0]
        if k:
            by_target.setdefault((k, str(p.get("field") or "").casefold()), []).append(p)
    conflicting_targets = {
        tk
        for tk, items in by_target.items()
        if len({normalize_text(i.get("proposed_value")) for i in items}) > 1
    }

    changelog: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    for proposal in approved:
        raw_sku = str(proposal.get("sku") or proposal.get("model") or "").strip()
        if category == CATEGORY_INSTANCE_TYPE:
            key = raw_sku.casefold() or None
            key_reason = None if key else "missing_instance_type"
            display_sku = raw_sku
        else:
            display_sku = raw_sku.upper()
            key, key_reason = sku_identity_key(display_sku)
        if key is None:
            conflicts.append({"proposal_id": proposal["proposal_id"], "reason": f"invalid_identity:{key_reason}"})
            continue
        target_key = (key, str(proposal.get("field") or "").casefold())
        if target_key in conflicting_targets:
            conflicts.append({"proposal_id": proposal["proposal_id"], "reason": "conflicting_approved_proposals"})
            continue

        valid, invalid_reason, decision = _validate_approved_proposal_for_export(database, proposal)
        if not valid:
            conflicts.append({"proposal_id": proposal["proposal_id"], "reason": invalid_reason})
            continue

        approval_ts = ""
        raw_ts = (decision or {}).get("decided_at") or proposal.get("reviewed_at")
        if isinstance(raw_ts, datetime):
            if raw_ts.tzinfo is None:
                raw_ts = raw_ts.replace(tzinfo=timezone.utc)
            approval_ts = raw_ts.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        elif raw_ts:
            approval_ts = str(raw_ts)
        approver = str((decision or {}).get("reviewer_id") or proposal.get("reviewed_by") or "")

        if proposal.get("proposal_type") == PROPOSAL_TYPE_UPDATE:
            targets = by_key.get(key, [])
            if not targets:
                conflicts.append({"proposal_id": proposal["proposal_id"], "reason": "reference_entry_not_found"})
                continue
            target_col = str(proposal.get("reference_column") or proposal.get("field") or "")
            for target in targets:
                mapped = map_entry_fields(target)
                field_key = str(proposal.get("field") or "")
                col_name = (
                    target_col
                    if category == CATEGORY_INSTANCE_TYPE
                    else (mapped[field_key][0] if field_key in mapped else target_col)
                )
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
                changelog.append(
                    {
                        "action": PROPOSAL_TYPE_UPDATE,
                        "proposal_id": proposal["proposal_id"],
                        "run_id": str(proposal.get("run_id") or ""),
                        "sku": display_sku,
                        "model": clean_display_text(proposal.get("model") or ""),
                        "column": col_name,
                        "old_value": current_val,
                        "new_value": proposal.get("proposed_value"),
                        "evidence_snippet": str(proposal.get("evidence_snippet") or ""),
                        "source_url": str(proposal.get("source_url") or ""),
                        "snapshot_hash": str(proposal.get("snapshot_hash") or ""),
                        "approver": approver,
                        "approval_timestamp": approval_ts,
                        "decision_id": str(proposal.get("latest_decision_id") or ""),
                    }
                )
        elif proposal.get("proposal_type") == PROPOSAL_TYPE_ADD:
            if key in by_key:
                conflicts.append({"proposal_id": proposal["proposal_id"], "reason": "entry_already_exists"})
                continue
            built_match = built_by_key.get(key)
            new_row: dict[str, Any] = {col: "" for col in base_cols}
            if built_match is not None:
                for col in base_cols:
                    if built_match.get(col):
                        new_row[col] = str(built_match[col])
            if category == CATEGORY_INSTANCE_TYPE:
                new_row["instanceType"] = display_sku
                new_row["CloudProvider"] = "AWS"
                new_row["Source URL"] = str(proposal.get("source_url") or new_row.get("Source URL") or "")
                cl_col, cl_new = "instanceType", display_sku
            else:
                new_row["CPUModel"] = display_sku
                new_row["Model"] = clean_display_text(proposal.get("model") or new_row.get("Model") or "")
                new_row["CPUManufacturer"] = new_row.get("CPUManufacturer") or "AMD"
                new_row["Source URL"] = str(proposal.get("source_url") or new_row.get("Source URL") or "")
                cl_col, cl_new = "CPUModel", new_row["Model"]
            records.append(new_row)
            by_key.setdefault(key, []).append(new_row)
            changelog.append(
                {
                    "action": PROPOSAL_TYPE_ADD,
                    "proposal_id": proposal["proposal_id"],
                    "run_id": str(proposal.get("run_id") or ""),
                    "sku": display_sku,
                    "model": str(new_row.get("Model") or display_sku),
                    "column": cl_col,
                    "old_value": "",
                    "new_value": cl_new,
                    "evidence_snippet": str(proposal.get("evidence_snippet") or ""),
                    "source_url": str(proposal.get("source_url") or ""),
                    "snapshot_hash": str(proposal.get("snapshot_hash") or ""),
                    "approver": approver,
                    "approval_timestamp": approval_ts,
                    "decision_id": str(proposal.get("latest_decision_id") or ""),
                }
            )

    records.sort(key=lambda r: _row_sort_key(r, category))
    changelog.sort(
        key=lambda c: (c["action"], c["sku"].casefold(), c["column"], c["proposal_id"])
    )

    manifest = _load_manifest(artifact_dir)
    cat_versions = _category_versions(manifest, category)
    next_version = (
        max((int(v.get("version") or 0) for v in cat_versions), default=0) + 1
    )
    content_hash = _records_content_hash(records, changelog)
    info_rows: list[tuple[str, Any]] = [
        ("status", "published"),
        ("format_version", MASTERLIST_FORMAT_VERSION),
        ("version", next_version),
        ("category", category),
        ("previous_version", prev_version if prev_version is not None else "reference_v3"),
        ("baseline_source", source_label),
        ("run_id", run_id or ""),
        ("published_by", publisher),
        ("record_count", len(records)),
        ("applied_count", len(changelog)),
        ("conflict_count", len(conflicts)),
        ("pending_ignored", ignored_pending),
        ("rejected_ignored", ignored_rejected),
        ("needs_changes_ignored", ignored_changes),
        ("content_hash", content_hash),
    ]
    raw = render_masterlist_xlsx(
        info_rows=info_rows,
        records=records,
        changelog=changelog,
        conflicts=conflicts,
        category=category,
    )
    file_prefix = "instancetype_v" if category == CATEGORY_INSTANCE_TYPE else "masterlist_v"
    filename = f"{file_prefix}{next_version}.xlsx"
    target = _artifact_root(artifact_dir) / VERSIONS_SUBDIR / filename
    target.write_bytes(raw)
    file_sha256 = hashlib.sha256(raw).hexdigest()

    entry = {
        "version": next_version,
        "status": "published",
        "category": category,
        "filename": filename,
        "path": str(target),
        "sha256": file_sha256,
        "content_hash": content_hash,
        "previous_version": prev_version,
        "run_id": run_id or "",
        "published_by": publisher,
        "published_at": _utc_now_iso(),
        "record_count": len(records),
        "applied_count": len(changelog),
        "conflict_count": len(conflicts),
        "pending_ignored": ignored_pending,
        "rejected_ignored": ignored_rejected,
        "needs_changes_ignored": ignored_changes,
        "changelog_count": len(changelog),
    }
    manifest["versions"].append(entry)
    _save_manifest(artifact_dir, manifest)
    return {**entry, "changelog": changelog, "conflicts": conflicts}


def list_published_versions(
    artifact_dir: str | Path,
    category: str | None = None,
) -> list[dict[str, Any]]:
    manifest = _load_manifest(artifact_dir)
    if category:
        return _category_versions(manifest, category)
    versions = list(manifest.get("versions") or [])
    versions.sort(key=lambda v: int(v.get("version") or 0), reverse=True)
    return versions


def get_current_masterlist_view(
    database: Database,
    artifact_dir: str | Path,
    *,
    category: str = DEFAULT_CATEGORY,
    limit: int = 200,
    offset: int = 0,
) -> dict[str, Any]:
    """Return current published MasterList (or baseline preview if none published)."""
    base_cols = INSTANCE_TYPE_COLUMNS if category == CATEGORY_INSTANCE_TYPE else REFERENCE_COLUMNS
    versions = list_published_versions(artifact_dir, category=category)
    if versions:
        latest = versions[0]
        path = _artifact_root(artifact_dir) / VERSIONS_SUBDIR / str(latest["filename"])
        if path.exists():
            headers, rows = _read_rows_from_xlsx(path, "MasterList")
            _cl_headers, changelog = _read_rows_from_xlsx(path, "Changelog")
            return {
                "published": True,
                "version": latest["version"],
                "category": latest.get("category", category),
                "last_updated": latest.get("published_at"),
                "published_by": latest.get("published_by"),
                "sha256": latest.get("sha256"),
                "content_hash": latest.get("content_hash"),
                "filename": latest.get("filename"),
                "download_url": f"/masterlist/published/versions/{latest['version']}/download?category={category}",
                "columns": headers or list(base_cols),
                "total_rows": len(rows),
                "rows": rows[max(offset, 0) : max(offset, 0) + max(1, min(limit, 500))],
                "changelog": changelog,
                "previous_versions": versions[1:],
            }

    records, _prev, _source = load_baseline_rows(database, artifact_dir, category=category)
    records.sort(key=lambda r: _row_sort_key(r, category))
    columns = _ordered_columns(records, category=category)
    return {
        "published": False,
        "version": None,
        "category": category,
        "last_updated": None,
        "published_by": None,
        "sha256": None,
        "content_hash": None,
        "filename": None,
        "download_url": None,
        "columns": columns,
        "total_rows": len(records),
        "rows": records[max(offset, 0) : max(offset, 0) + max(1, min(limit, 500))],
        "changelog": [],
        "previous_versions": [],
    }


def read_published_version_bytes(
    artifact_dir: str | Path,
    version: int,
    *,
    category: str | None = None,
) -> tuple[bytes, dict[str, Any]]:
    for item in list_published_versions(artifact_dir, category=category):
        if int(item.get("version") or 0) == version:
            path = _artifact_root(artifact_dir) / VERSIONS_SUBDIR / str(item["filename"])
            if not path.exists():
                raise MasterListVersionError(404, f"Artifact for version {version} was not found on disk.")
            return path.read_bytes(), item
    raise MasterListVersionError(404, f"Published MasterList version {version} was not found.")


def read_draft_bytes(
    artifact_dir: str | Path,
    job_id: str,
) -> tuple[bytes, dict[str, Any]]:
    manifest = _load_manifest(artifact_dir)
    for item in manifest.get("drafts") or []:
        if item.get("job_id") == job_id:
            path = _artifact_root(artifact_dir) / DRAFTS_SUBDIR / str(item["filename"])
            if not path.exists():
                raise MasterListVersionError(404, f"Draft XLSX for job {job_id!r} was not found on disk.")
            return path.read_bytes(), item
    raise MasterListVersionError(404, f"Draft XLSX for job {job_id!r} was not found.")


__all__ = [
    "DEFAULT_CATEGORY",
    "MASTERLIST_FORMAT_VERSION",
    "MasterListVersionError",
    "generate_draft_xlsx",
    "get_current_masterlist_view",
    "list_published_versions",
    "load_baseline_rows",
    "publish_approved_version",
    "read_draft_bytes",
    "read_published_version_bytes",
    "render_masterlist_xlsx",
]
