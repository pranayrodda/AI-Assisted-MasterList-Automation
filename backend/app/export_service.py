"""Approved-only MasterList export, conflict detection, audit report, and download support."""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import math
import os
import re
from datetime import date, datetime, timezone
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from typing import Any
from uuid import uuid4

import xml.etree.ElementTree as _stdlib_etree

from bson import Decimal128, ObjectId
from pymongo import ASCENDING, DESCENDING
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError, PyMongoError

from .masterlist_upload_store import (
    UPLOAD_BATCH_COLLECTION,
    UPLOAD_ENTRIES_COLLECTION,
)
from .proposal_service import PROPOSAL_COLLECTION
from .review_service import (
    ACTION_APPROVE,
    DECISION_COLLECTION,
    REVIEW_STATUS_APPROVED,
    REVIEW_STATUS_NEEDS_CHANGES,
    REVIEW_STATUS_PENDING,
    REVIEW_STATUS_REJECTED,
)
from .spec_comparison import map_entry_fields


EXPORT_COLLECTION = "exports"
SUPPORTED_EXPORT_FORMATS = ("xlsx", "json")
XLSX_MEDIA_TYPE = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
)
JSON_MEDIA_TYPE = "application/json"
AUDIT_SHEET_NAME = "Audit"
_MAX_SHEET_NAME_LENGTH = 31
_INVALID_SHEET_CHARS = set("[]:*?/\\")
_FORMULA_PREFIXES = ("=", "+", "-", "@")
_ILLEGAL_XML_CHARACTERS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_AUDIT_CORRECTION_KEYS = (
    "export_id",
    "batch_id",
    "proposal_id",
    "uploaded_entry_id",
    "field_path",
    "source_field",
    "target_path",
    "original_value",
    "approved_value",
    "reviewer_id",
    "approval_timestamp",
    "decision_id",
    "proposal_version",
    "source_url",
    "snapshot_id",
    "evidence_reference",
)
_AUDIT_SUMMARY_KEYS = (
    "total_records",
    "approved_corrections_applied",
    "unchanged_records",
    "pending_proposals_ignored",
    "rejected_proposals_ignored",
    "needs_changes_proposals_ignored",
    "export_timestamp",
)


class ExportError(Exception):
    """Structured export error mapped to an HTTP response."""

    def __init__(self, status_code: int, detail: Any) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso_timestamp(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _json_safe_value(value: Any) -> Any:
    """Convert supported BSON/date values into JSON-safe values recursively."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, datetime):
        return _iso_timestamp(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, (Decimal, Decimal128)):
        return str(value)
    if isinstance(value, bytes):
        return base64.b64encode(value).decode("ascii")
    if isinstance(value, dict):
        return {
            str(key): _json_safe_value(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple, set)):
        return [_json_safe_value(item) for item in value]
    return str(value)


def _looks_like_formula(text: str) -> bool:
    if not text:
        return False
    if text[0] in ("\t", "\r"):
        return True
    stripped = text.lstrip()
    return bool(stripped) and stripped[0] in _FORMULA_PREFIXES


def _xlsx_cell_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, (datetime, date)):
        return _iso_timestamp(value)
    if isinstance(value, (dict, list, tuple, set)):
        text = json.dumps(
            _json_safe_value(value),
            ensure_ascii=False,
            separators=(",", ":"),
        )
    else:
        text = str(value)
    text = _ILLEGAL_XML_CHARACTERS_RE.sub("", text)
    if _looks_like_formula(text):
        return "'" + text
    return text


def _normalize_valid_sheet_name(name: Any) -> str | None:
    if not isinstance(name, str):
        return None
    candidate = name.strip()
    if not candidate or len(candidate) > _MAX_SHEET_NAME_LENGTH:
        return None
    if any(char in _INVALID_SHEET_CHARS for char in candidate):
        return None
    if candidate.startswith("'") or candidate.endswith("'"):
        return None
    return candidate


def _default_sheet_name(batch: dict[str, Any]) -> str:
    candidate = _normalize_valid_sheet_name(batch.get("sheet_name"))
    if candidate:
        return candidate
    list_type = batch.get("list_type")
    if isinstance(list_type, str) and list_type.strip():
        cleaned = re.sub(r"[\[\]:*?/\\]", " ", list_type).strip()
        cleaned = cleaned[:_MAX_SHEET_NAME_LENGTH].strip("'")
        if cleaned:
            return cleaned
    return "MasterList"


def ensure_export_indexes(database: Database) -> None:
    exports = database[EXPORT_COLLECTION]
    exports.create_index("export_id", unique=True)
    exports.create_index(
        [("batch_id", ASCENDING), ("created_at", DESCENDING)]
    )
    exports.create_index(
        [
            ("batch_id", ASCENDING),
            ("format", ASCENDING),
            ("include_audit", ASCENDING),
            ("decision_set_hash", ASCENDING),
        ]
    )
    exports.create_index("request_id", unique=True, sparse=True)


def _public_export(
    export: dict[str, Any],
    *,
    idempotent: bool,
) -> dict[str, Any]:
    export_id = export.get("export_id")
    status_value = export.get("status")
    return {
        "export_id": export_id,
        "batch_id": export.get("batch_id"),
        "format": export.get("format"),
        "include_audit": bool(export.get("include_audit")),
        "status": status_value,
        "record_count": export.get("record_count"),
        "correction_count": export.get("correction_count"),
        "content_hash": export.get("content_hash"),
        "decision_set_hash": export.get("decision_set_hash"),
        "approved_decision_ids": list(export.get("approved_decision_ids") or []),
        "audit_reference": export.get("audit_reference"),
        "download_url": (
            f"/masterlist/exports/{export_id}/download"
            if status_value == "ready" and export_id
            else None
        ),
        "created_at": export.get("created_at"),
        "idempotent": idempotent,
    }


def _entry_id_for(entry: dict[str, Any], batch_id: str) -> str:
    if entry.get("_id") is not None:
        return str(entry["_id"])
    return f"{batch_id}:{entry.get('row_number')}"


def _values_equivalent(left: Any, right: Any) -> bool:
    if left == right:
        return True
    if left is None or right is None:
        return False
    if isinstance(left, bool) or isinstance(right, bool):
        return False
    return str(left) == str(right)


def _add_conflict(
    conflicts: list[dict[str, Any]],
    code: str,
    message: str,
    *,
    proposal: dict[str, Any] | None = None,
    uploaded_entry_id: str | None = None,
    field_path: str | None = None,
    **extra: Any,
) -> None:
    conflict: dict[str, Any] = {"code": code, "message": message}
    if proposal is not None:
        if proposal.get("proposal_id") is not None:
            conflict["proposal_id"] = str(proposal.get("proposal_id"))
        if uploaded_entry_id is None and proposal.get("uploaded_entry_id") is not None:
            uploaded_entry_id = str(proposal.get("uploaded_entry_id"))
        if field_path is None and proposal.get("field_path") is not None:
            field_path = str(proposal.get("field_path"))
    if uploaded_entry_id is not None:
        conflict["uploaded_entry_id"] = uploaded_entry_id
    if field_path is not None:
        conflict["field_path"] = field_path
    for key, value in extra.items():
        if value is not None:
            conflict[key] = _json_safe_value(value)
    conflicts.append(conflict)


def _resolve_target_path(
    entry_fields: dict[str, Any],
    proposal: dict[str, Any],
) -> tuple[tuple[str, ...] | None, str | None, Any, str | None, str | None]:
    """Resolve the proposal target to a tuple path and current value.

    Returns (segments, display_path, current_value, error_code, error_message).
    """
    raw_path = proposal.get("source_field")
    field_path = proposal.get("field_path")
    if not isinstance(raw_path, str) or not raw_path:
        raw_path = None
    if raw_path is None:
        if isinstance(field_path, str) and field_path in entry_fields:
            raw_path = field_path
        else:
            mapping = map_entry_fields(entry_fields)
            if isinstance(field_path, str) and field_path in mapping:
                raw_path = mapping[field_path][0]
            elif isinstance(field_path, str) and "." in field_path:
                raw_path = field_path
    if not isinstance(raw_path, str) or not raw_path.strip():
        return (
            None,
            None,
            None,
            "unsupported_field_path",
            "Proposal does not identify a supported target field.",
        )
    path = raw_path
    if "\x00" in path:
        return (
            None,
            None,
            None,
            "unsupported_field_path",
            "Target field path contains unsupported characters.",
        )
    if "[" in path or "]" in path:
        return (
            None,
            None,
            None,
            "ambiguous_nested_update",
            "Bracket or indexed nested paths cannot be applied unambiguously.",
        )
    # Preserve literal top-level column names even when they contain dots.
    if path in entry_fields:
        return (path,), path, entry_fields[path], None, None
    if "." not in path:
        return (
            None,
            path,
            None,
            "unsupported_field_path",
            "Target field does not exist in the uploaded record.",
        )
    segments = path.split(".")
    if any(segment == "" for segment in segments):
        return (
            None,
            path,
            None,
            "unsupported_field_path",
            "Target field path contains empty segments.",
        )
    if any(
        segment in {"__proto__", "constructor", "prototype"}
        for segment in segments
    ):
        return (
            None,
            path,
            None,
            "unsupported_field_path",
            "Target field path contains an unsupported segment.",
        )
    current: Any = entry_fields
    for index, segment in enumerate(segments):
        if not isinstance(current, dict):
            return (
                None,
                path,
                None,
                "ambiguous_nested_update",
                "Nested update traverses a non-object value.",
            )
        if segment not in current:
            return (
                None,
                path,
                None,
                "unsupported_field_path",
                "Target nested field does not exist in the uploaded record.",
            )
        if index == len(segments) - 1:
            return tuple(segments), path, current[segment], None, None
        next_value = current[segment]
        if isinstance(next_value, dict):
            current = next_value
            continue
        if isinstance(next_value, list):
            return (
                None,
                path,
                None,
                "ambiguous_nested_update",
                "Nested update would traverse an array.",
            )
        return (
            None,
            path,
            None,
            "ambiguous_nested_update",
            "Nested update would traverse a scalar value.",
        )
    return (
        None,
        path,
        None,
        "unsupported_field_path",
        "Target field path could not be resolved.",
    )


def _set_record_path(
    record: dict[str, Any],
    segments: tuple[str, ...],
    value: Any,
) -> None:
    if len(segments) == 1:
        record[segments[0]] = copy.deepcopy(value)
        return
    current: Any = record
    for segment in segments[:-1]:
        current = current[segment]
    current[segments[-1]] = copy.deepcopy(value)


def _paths_overlap(left: tuple[str, ...], right: tuple[str, ...]) -> bool:
    if left == right:
        return False
    shorter, longer = (left, right) if len(left) <= len(right) else (right, left)
    return longer[: len(shorter)] == shorter


def _validate_decision_reference(
    proposal: dict[str, Any],
    decision: dict[str, Any] | None,
    proposal_decisions: list[dict[str, Any]],
    batch_id: str,
    conflicts: list[dict[str, Any]],
) -> bool:
    proposal_id = str(proposal.get("proposal_id") or "")
    latest_decision_id = proposal.get("latest_decision_id")
    if not decision:
        _add_conflict(
            conflicts,
            "missing_decision",
            "Approved proposal has no matching SME decision record.",
            proposal=proposal,
            decision_id=latest_decision_id,
        )
        return False
    valid = True
    if decision.get("proposal_id") != proposal_id:
        _add_conflict(
            conflicts,
            "invalid_decision",
            "Decision does not belong to this proposal.",
            proposal=proposal,
            decision_id=decision.get("decision_id"),
        )
        valid = False
    if (
        decision.get("action") != ACTION_APPROVE
        or decision.get("new_status") != REVIEW_STATUS_APPROVED
    ):
        _add_conflict(
            conflicts,
            "invalid_decision",
            "Decision is not a valid approval for this proposal.",
            proposal=proposal,
            decision_id=decision.get("decision_id"),
        )
        valid = False
    proposal_version = int(proposal.get("proposal_version") or 1)
    if int(decision.get("proposal_version") or 0) != proposal_version:
        _add_conflict(
            conflicts,
            "decision_version_mismatch",
            "Proposal and decision versions do not agree.",
            proposal=proposal,
            decision_id=decision.get("decision_id"),
            decision_proposal_version=decision.get("proposal_version"),
            proposal_version=proposal_version,
        )
        valid = False
    if decision.get("batch_id") not in (None, batch_id):
        _add_conflict(
            conflicts,
            "invalid_decision",
            "Decision belongs to a different batch.",
            proposal=proposal,
            decision_id=decision.get("decision_id"),
        )
        valid = False
    if proposal.get("evidence_reference") is not None and decision.get(
        "evidence_reference"
    ) != proposal.get("evidence_reference"):
        _add_conflict(
            conflicts,
            "invalid_decision",
            "Decision evidence reference does not match the proposal.",
            proposal=proposal,
            decision_id=decision.get("decision_id"),
        )
        valid = False
    if proposal.get("snapshot_id") is not None and decision.get(
        "snapshot_id"
    ) != proposal.get("snapshot_id"):
        _add_conflict(
            conflicts,
            "invalid_decision",
            "Decision snapshot reference does not match the proposal.",
            proposal=proposal,
            decision_id=decision.get("decision_id"),
        )
        valid = False
    latest_version = max(
        (int(item.get("decision_version") or 0) for item in proposal_decisions),
        default=0,
    )
    if int(decision.get("decision_version") or 0) < latest_version:
        _add_conflict(
            conflicts,
            "stale_approval_reference",
            "Proposal references an older decision for this proposal.",
            proposal=proposal,
            decision_id=decision.get("decision_id"),
        )
        valid = False
    same_version_decisions = [
        item
        for item in proposal_decisions
        if int(item.get("proposal_version") or 0) == proposal_version
    ]
    if len(same_version_decisions) > 1:
        _add_conflict(
            conflicts,
            "duplicate_approval_reference",
            "Multiple decisions exist for the same proposal version.",
            proposal=proposal,
            decision_id=decision.get("decision_id"),
        )
        valid = False
    return valid


def _validate_evidence(
    proposal: dict[str, Any],
    conflicts: list[dict[str, Any]],
) -> bool:
    proposed_value = proposal.get("proposed_value")
    if proposed_value is None:
        _add_conflict(
            conflicts,
            "missing_proposed_value",
            "Approved proposal does not contain a proposed value.",
            proposal=proposal,
        )
        return False
    evidence = proposal.get("evidence")
    if not isinstance(evidence, dict) or not evidence:
        _add_conflict(
            conflicts,
            "missing_evidence",
            "Approved proposal does not contain stored evidence.",
            proposal=proposal,
        )
        return False
    if evidence.get("verified") is False:
        _add_conflict(
            conflicts,
            "evidence_not_verified",
            "Approved proposal evidence is marked unverified.",
            proposal=proposal,
        )
        return False
    candidates = [
        value
        for value in (evidence.get("display_value"), evidence.get("value"))
        if value is not None
    ]
    if candidates:
        if not any(
            _values_equivalent(proposed_value, candidate)
            for candidate in candidates
        ):
            _add_conflict(
                conflicts,
                "proposed_value_not_supported",
                "Approved value does not match the stored evidence.",
                proposal=proposal,
            )
            return False
    elif not (
        evidence.get("verified") is True
        or evidence.get("supporting_text")
    ):
        _add_conflict(
            conflicts,
            "missing_evidence",
            "Approved proposal evidence does not support the approved value.",
            proposal=proposal,
        )
        return False
    return True


def _derived_columns(entries: list[dict[str, Any]]) -> list[str]:
    columns: list[str] = []
    seen: set[str] = set()
    for entry in entries:
        fields = entry.get("original_fields")
        if not isinstance(fields, dict):
            continue
        for key in fields:
            if isinstance(key, str) and key not in seen:
                seen.add(key)
                columns.append(key)
    return columns


def _columns_for_batch(
    batch: dict[str, Any],
    entries: list[dict[str, Any]],
) -> list[str]:
    raw_columns = batch.get("column_names")
    columns: list[str] = []
    seen: set[str] = set()
    if isinstance(raw_columns, list):
        for column in raw_columns:
            if isinstance(column, str) and column not in seen:
                seen.add(column)
                columns.append(column)
    for column in _derived_columns(entries):
        if column not in seen:
            seen.add(column)
            columns.append(column)
    return columns


def _entry_matches_sheet(
    entry: dict[str, Any],
    metadata: dict[str, Any],
    name: str,
) -> bool:
    entry_ids = metadata.get("entry_ids") or metadata.get("uploaded_entry_ids")
    if isinstance(entry_ids, list) and entry_ids:
        return _entry_id_for(entry, str(entry.get("batch_id") or "")) in {
            str(item) for item in entry_ids
        }
    row_numbers = metadata.get("row_numbers")
    if isinstance(row_numbers, list) and row_numbers:
        return entry.get("row_number") in row_numbers
    list_type = metadata.get("list_type")
    if isinstance(list_type, str) and list_type:
        return entry.get("list_type") == list_type
    if entry.get("sheet_name") is not None:
        return entry.get("sheet_name") == name
    return True


def _resolve_sheet_layout(
    batch: dict[str, Any],
    entries: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    base_columns = _columns_for_batch(batch, entries)
    raw_metadata = batch.get("sheets")
    if raw_metadata is None:
        raw_metadata = batch.get("sheet_metadata")
    if raw_metadata is not None:
        if not isinstance(raw_metadata, list) or not raw_metadata:
            raise ExportError(
                409,
                {
                    "message": "Export blocked: sheet metadata is invalid.",
                    "conflict_count": 1,
                    "conflicts": [
                        {
                            "code": "invalid_sheet_metadata",
                            "message": "Sheet metadata must be a non-empty list.",
                        }
                    ],
                },
            )
        sheets: list[dict[str, Any]] = []
        assigned_ids: set[str] = set()
        used_names: set[str] = set()
        for item in raw_metadata:
            if not isinstance(item, dict):
                raise ExportError(
                    409,
                    {
                        "message": "Export blocked: sheet metadata is invalid.",
                        "conflict_count": 1,
                        "conflicts": [
                            {
                                "code": "invalid_sheet_metadata",
                                "message": "Each sheet metadata entry must be an object.",
                            }
                        ],
                    },
                )
            raw_name = item.get("name", item.get("sheet_name"))
            name = _normalize_valid_sheet_name(raw_name)
            if name is None or name.casefold() in used_names:
                raise ExportError(
                    409,
                    {
                        "message": "Export blocked: sheet metadata is invalid.",
                        "conflict_count": 1,
                        "conflicts": [
                            {
                                "code": "invalid_sheet_metadata",
                                "message": "Sheet metadata contains an invalid or duplicate sheet name.",
                            }
                        ],
                    },
                )
            used_names.add(name.casefold())
            raw_columns = item.get("columns", item.get("column_names"))
            columns: list[str] = []
            seen_columns: set[str] = set()
            if isinstance(raw_columns, list) and raw_columns:
                for column in raw_columns:
                    if isinstance(column, str) and column not in seen_columns:
                        seen_columns.add(column)
                        columns.append(column)
            else:
                columns = list(base_columns)
            selected = [
                entry
                for entry in entries
                if _entry_matches_sheet(entry, item, name)
            ]
            selected_ids = {_entry_id_for(entry, str(entry.get("batch_id") or "")) for entry in selected}
            overlap = selected_ids & assigned_ids
            if overlap:
                raise ExportError(
                    409,
                    {
                        "message": "Export blocked: sheet metadata is ambiguous.",
                        "conflict_count": 1,
                        "conflicts": [
                            {
                                "code": "ambiguous_sheet_metadata",
                                "message": "A record is assigned to more than one sheet.",
                            }
                        ],
                    },
                )
            assigned_ids.update(selected_ids)
            for entry in selected:
                fields = entry.get("original_fields")
                if isinstance(fields, dict):
                    for key in fields:
                        if isinstance(key, str) and key not in seen_columns:
                            seen_columns.add(key)
                            columns.append(key)
            sheets.append(
                {
                    "name": name,
                    "columns": columns,
                    "entries": selected,
                }
            )
        all_ids = {
            _entry_id_for(entry, str(entry.get("batch_id") or ""))
            for entry in entries
        }
        if assigned_ids != all_ids:
            raise ExportError(
                409,
                {
                    "message": "Export blocked: sheet metadata does not cover every record.",
                    "conflict_count": 1,
                    "conflicts": [
                        {
                            "code": "incomplete_sheet_metadata",
                            "message": "Sheet metadata cannot reconstruct every stored record without guessing.",
                        }
                    ],
                },
            )
        return sheets

    return [
        {
            "name": _default_sheet_name(batch),
            "columns": base_columns,
            "entries": entries,
        }
    ]


def _unique_sheet_title(base: str, used: set[str]) -> str:
    candidate = _normalize_valid_sheet_name(base) or "Sheet"
    if candidate.casefold() not in used:
        used.add(candidate.casefold())
        return candidate
    prefix = base[:25]
    for index in range(1, 100):
        suffix = f" ({index})"
        candidate = _normalize_valid_sheet_name(prefix + suffix)
        if candidate and candidate.casefold() not in used:
            used.add(candidate.casefold())
            return candidate
    raise ExportError(409, "Export sheet names could not be made unique.")


def _build_audit(
    *,
    export_id: str,
    batch_id: str,
    summary: dict[str, Any],
    corrections: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "export_id": export_id,
        "batch_id": batch_id,
        "summary": {
            key: summary[key] for key in _AUDIT_SUMMARY_KEYS
        },
        "corrections": corrections,
    }


def _create_workbook() -> Any:
    """Import openpyxl lazily without changing global ElementTree prefixes."""
    namespace_map = dict(getattr(_stdlib_etree, "_namespace_map", {}))
    try:
        from openpyxl import Workbook
    finally:
        if hasattr(_stdlib_etree, "_namespace_map"):
            _stdlib_etree._namespace_map.clear()
            _stdlib_etree._namespace_map.update(namespace_map)
    return Workbook()


def _append_audit_worksheet(
    workbook: Any,
    audit: dict[str, Any],
    used_titles: set[str],
) -> str:
    title = _unique_sheet_title(AUDIT_SHEET_NAME, used_titles)
    worksheet = workbook.create_sheet(title=title)
    worksheet.append(["Export Audit Summary"])
    worksheet.append(["Key", "Value"])
    summary = audit.get("summary") or {}
    for key in _AUDIT_SUMMARY_KEYS:
        worksheet.append([key, _xlsx_cell_value(summary.get(key))])
    worksheet.append([])
    worksheet.append(["Applied Corrections"])
    worksheet.append(list(_AUDIT_CORRECTION_KEYS))
    for correction in audit.get("corrections") or []:
        worksheet.append(
            [
                _xlsx_cell_value(correction.get(key))
                for key in _AUDIT_CORRECTION_KEYS
            ]
        )
    return title


def _build_xlsx(
    batch: dict[str, Any],
    entries: list[dict[str, Any]],
    record_fields_by_entry: dict[str, dict[str, Any]],
    *,
    include_audit: bool,
    audit: dict[str, Any] | None,
) -> tuple[bytes, str | None]:
    layouts = _resolve_sheet_layout(batch, entries)
    workbook = _create_workbook()
    workbook.remove(workbook.active)
    used_titles: set[str] = set()
    for layout in layouts:
        title = _unique_sheet_title(layout["name"], used_titles)
        worksheet = workbook.create_sheet(title=title)
        columns = layout["columns"]
        worksheet.append([_xlsx_cell_value(column) for column in columns])
        for entry in layout["entries"]:
            entry_id = _entry_id_for(entry, str(batch.get("batch_id") or ""))
            fields = record_fields_by_entry.get(entry_id, {})
            worksheet.append(
                [_xlsx_cell_value(fields.get(column)) for column in columns]
            )
    audit_sheet_title: str | None = None
    if include_audit and audit is not None:
        audit_sheet_title = _append_audit_worksheet(
            workbook,
            audit,
            used_titles,
        )
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue(), audit_sheet_title


def _build_json(
    *,
    export_id: str,
    batch: dict[str, Any],
    record_fields: list[dict[str, Any]],
    include_audit: bool,
    audit: dict[str, Any] | None,
    generated_at: str,
) -> bytes:
    payload: dict[str, Any] = {
        "export_id": export_id,
        "batch_id": batch.get("batch_id"),
        "list_type": batch.get("list_type"),
        "generated_at": generated_at,
        "record_count": len(record_fields),
        "records": record_fields,
    }
    if include_audit and audit is not None:
        payload["audit"] = audit
    return json.dumps(
        _json_safe_value(payload),
        ensure_ascii=False,
        indent=2,
        allow_nan=False,
    ).encode("utf-8")


def _decision_set_hash(applied_plans: list[dict[str, Any]]) -> str:
    canonical = [
        {
            "decision_id": plan["decision"].get("decision_id"),
            "proposal_id": plan["proposal"].get("proposal_id"),
            "proposal_version": int(
                plan["proposal"].get("proposal_version") or 1
            ),
        }
        for plan in sorted(
            applied_plans,
            key=lambda item: (
                str(item["proposal"].get("proposal_id")),
                str(item["decision"].get("decision_id")),
            ),
        )
    ]
    encoded = json.dumps(
        canonical,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _conflict_blocked_error(
    batch_id: str,
    conflicts: list[dict[str, Any]],
) -> ExportError:
    return ExportError(
        409,
        {
            "message": "Export blocked: approved corrections have conflicts.",
            "batch_id": batch_id,
            "conflict_count": len(conflicts),
            "conflicts": conflicts,
        },
    )


def _prepare_export_plans(
    batch_id: str,
    entries: list[dict[str, Any]],
    proposals: list[dict[str, Any]],
    decisions: Any,
) -> tuple[list[dict[str, Any]], dict[str, int], list[dict[str, Any]]]:
    entries_by_id = {
        _entry_id_for(entry, batch_id): entry for entry in entries
    }
    conflicts: list[dict[str, Any]] = []
    counts = {
        "pending": 0,
        "rejected": 0,
        "needs_changes": 0,
    }
    approved: list[dict[str, Any]] = []
    for proposal in sorted(
        proposals,
        key=lambda item: (
            item.get("row_number") if item.get("row_number") is not None else 0,
            str(item.get("uploaded_entry_id") or ""),
            str(item.get("field_path") or ""),
            str(item.get("proposal_id") or ""),
        ),
    ):
        status = str(proposal.get("review_status") or REVIEW_STATUS_PENDING)
        if status == REVIEW_STATUS_APPROVED:
            approved.append(proposal)
        elif status == REVIEW_STATUS_PENDING:
            counts["pending"] += 1
        elif status == REVIEW_STATUS_REJECTED:
            counts["rejected"] += 1
        elif status == REVIEW_STATUS_NEEDS_CHANGES:
            counts["needs_changes"] += 1

    plans: list[dict[str, Any]] = []
    for proposal in approved:
        proposal_valid = True
        proposal_id = str(proposal.get("proposal_id") or "")
        uploaded_entry_id = (
            str(proposal.get("uploaded_entry_id"))
            if proposal.get("uploaded_entry_id") is not None
            else ""
        )
        if not proposal_id:
            _add_conflict(
                conflicts,
                "invalid_proposal",
                "Approved proposal is missing an identifier.",
                proposal=proposal,
                uploaded_entry_id=uploaded_entry_id or None,
            )
            continue

        latest_decision_id = proposal.get("latest_decision_id")
        decision = (
            decisions.find_one({"decision_id": str(latest_decision_id)})
            if latest_decision_id
            else None
        )
        proposal_decisions = list(
            decisions.find({"proposal_id": proposal_id}, {"_id": 0})
        )
        if not _validate_decision_reference(
            proposal,
            decision,
            proposal_decisions,
            batch_id,
            conflicts,
        ):
            proposal_valid = False

        if not _validate_evidence(proposal, conflicts):
            proposal_valid = False

        entry = entries_by_id.get(uploaded_entry_id)
        if entry is None:
            _add_conflict(
                conflicts,
                "missing_entry",
                "Approved proposal references an uploaded entry that does not exist.",
                proposal=proposal,
                uploaded_entry_id=uploaded_entry_id or None,
            )
            proposal_valid = False
            continue
        fields = entry.get("original_fields")
        if not isinstance(fields, dict):
            _add_conflict(
                conflicts,
                "invalid_entry_record",
                "Uploaded entry does not contain a field object.",
                proposal=proposal,
                uploaded_entry_id=uploaded_entry_id,
            )
            proposal_valid = False
            continue

        segments, target_path, actual_original, error_code, error_message = (
            _resolve_target_path(fields, proposal)
        )
        if error_code is not None:
            _add_conflict(
                conflicts,
                error_code,
                error_message or "Target field path is invalid.",
                proposal=proposal,
                uploaded_entry_id=uploaded_entry_id,
                target_path=target_path,
            )
            proposal_valid = False
            continue
        if not _values_equivalent(actual_original, proposal.get("original_value")):
            _add_conflict(
                conflicts,
                "original_value_mismatch",
                "Proposal original value does not match the uploaded entry.",
                proposal=proposal,
                uploaded_entry_id=uploaded_entry_id,
                target_path=target_path,
            )
            proposal_valid = False
            continue
        if not proposal_valid or segments is None or decision is None:
            continue
        plans.append(
            {
                "proposal": proposal,
                "decision": decision,
                "entry": entry,
                "entry_id": uploaded_entry_id,
                "segments": segments,
                "target_path": target_path or ".".join(segments),
                "original_value": actual_original,
                "approved_value": proposal.get("proposed_value"),
            }
        )

    seen_by_entry: dict[str, list[dict[str, Any]]] = {}
    for plan in plans:
        proposal = plan["proposal"]
        key = plan["segments"]
        existing = seen_by_entry.setdefault(plan["entry_id"], [])
        duplicate = next(
            (item for item in existing if item["segments"] == key),
            None,
        )
        if duplicate is not None:
            if not _values_equivalent(
                duplicate["approved_value"],
                plan["approved_value"],
            ):
                _add_conflict(
                    conflicts,
                    "conflicting_approved_values",
                    "Multiple approved proposals provide conflicting values for the same entry and field.",
                    proposal=proposal,
                    uploaded_entry_id=plan["entry_id"],
                    target_path=plan["target_path"],
                    conflicting_proposal_id=duplicate["proposal"].get(
                        "proposal_id"
                    ),
                )
            else:
                _add_conflict(
                    conflicts,
                    "duplicate_approval_reference",
                    "Duplicate approved proposals target the same entry and field.",
                    proposal=proposal,
                    uploaded_entry_id=plan["entry_id"],
                    target_path=plan["target_path"],
                    duplicate_proposal_id=duplicate["proposal"].get(
                        "proposal_id"
                    ),
                )
            continue
        overlapping = next(
            (
                item
                for item in existing
                if _paths_overlap(item["segments"], key)
            ),
            None,
        )
        if overlapping is not None:
            _add_conflict(
                conflicts,
                "ambiguous_nested_update",
                "Approved proposals apply overlapping parent and nested field updates.",
                proposal=proposal,
                uploaded_entry_id=plan["entry_id"],
                target_path=plan["target_path"],
                overlapping_proposal_id=overlapping["proposal"].get(
                    "proposal_id"
                ),
            )
            continue
        existing.append(plan)

    return plans, counts, conflicts


def _safe_download_filename(
    batch_id: str,
    export_id: str,
    export_format: str,
) -> str:
    safe_batch = re.sub(r"[^A-Za-z0-9._-]", "_", batch_id or "batch")
    safe_export = re.sub(r"[^A-Za-z0-9._-]", "_", export_id or "export")
    safe_batch = safe_batch[:80] or "batch"
    safe_export = safe_export[:80] or "export"
    return f"masterlist_{safe_batch}_{safe_export}.{export_format}"


def create_batch_export(
    database: Database,
    batch_id: str,
    *,
    export_format: str,
    include_audit: bool = True,
    export_directory: str,
    request_id: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    if export_format not in SUPPORTED_EXPORT_FORMATS:
        raise ExportError(
            422,
            "Unsupported export format. Supported formats are xlsx and json.",
        )
    cleaned_request_id = None
    if request_id is not None:
        if not isinstance(request_id, str) or not request_id.strip():
            raise ExportError(422, "request_id must not be blank.")
        cleaned_request_id = request_id.strip()

    ensure_export_indexes(database)
    batch = database[UPLOAD_BATCH_COLLECTION].find_one({"batch_id": batch_id})
    if not batch:
        raise ExportError(404, "MasterList batch was not found.")
    if batch.get("processing_status") != "completed":
        raise ExportError(
            409,
            "MasterList batch must be completed before it can be exported.",
        )

    exports_collection = database[EXPORT_COLLECTION]
    if cleaned_request_id is not None:
        existing_request = exports_collection.find_one(
            {"request_id": cleaned_request_id}
        )
        if existing_request is not None:
            if (
                existing_request.get("batch_id") == batch_id
                and existing_request.get("format") == export_format
                and bool(existing_request.get("include_audit")) == bool(include_audit)
            ):
                if existing_request.get("status") != "ready":
                    raise ExportError(
                        409,
                        "An export for this request_id exists but is not ready.",
                    )
                return _public_export(existing_request, idempotent=True)
            raise ExportError(
                409,
                "request_id was already used for a different export request.",
            )

    entries = list(
        database[UPLOAD_ENTRIES_COLLECTION]
        .find({"batch_id": batch_id})
        .sort("row_number", 1)
    )
    for entry in entries:
        if not isinstance(entry.get("original_fields"), dict):
            raise ExportError(
                409,
                {
                    "message": "Export blocked: an uploaded entry is malformed.",
                    "batch_id": batch_id,
                    "conflict_count": 1,
                    "conflicts": [
                        {
                            "code": "invalid_entry_record",
                            "message": "Uploaded entry does not contain a field object.",
                            "uploaded_entry_id": _entry_id_for(entry, batch_id),
                        }
                    ],
                },
            )
    proposals = list(
        database[PROPOSAL_COLLECTION].find({"batch_id": batch_id})
    )
    plans, ignored_counts, conflicts = _prepare_export_plans(
        batch_id,
        entries,
        proposals,
        database[DECISION_COLLECTION],
    )
    if conflicts:
        raise _conflict_blocked_error(batch_id, conflicts)

    decision_set_hash = _decision_set_hash(plans)
    existing_decision_set = exports_collection.find_one(
        {
            "batch_id": batch_id,
            "format": export_format,
            "include_audit": bool(include_audit),
            "decision_set_hash": decision_set_hash,
            "status": "ready",
        }
    )
    if existing_decision_set is not None:
        return _public_export(existing_decision_set, idempotent=True)

    created_at = now or _utc_now()
    export_id = str(uuid4())
    record_copies = {
        _entry_id_for(entry, batch_id): copy.deepcopy(
            entry.get("original_fields") or {}
        )
        for entry in entries
    }
    ordered_plans = sorted(
        plans,
        key=lambda item: (
            item["entry"].get("row_number")
            if item["entry"].get("row_number") is not None
            else 0,
            str(item["proposal"].get("field_path") or ""),
            str(item["proposal"].get("proposal_id") or ""),
        ),
    )
    applied_entry_ids: set[str] = set()
    corrections: list[dict[str, Any]] = []
    for plan in ordered_plans:
        record = record_copies[plan["entry_id"]]
        _set_record_path(record, plan["segments"], plan["approved_value"])
        applied_entry_ids.add(plan["entry_id"])
        proposal = plan["proposal"]
        decision = plan["decision"]
        corrections.append(
            {
                "export_id": export_id,
                "batch_id": batch_id,
                "proposal_id": proposal.get("proposal_id"),
                "uploaded_entry_id": plan["entry_id"],
                "field_path": proposal.get("field_path"),
                "source_field": proposal.get("source_field"),
                "target_path": plan["target_path"],
                "original_value": _json_safe_value(plan["original_value"]),
                "approved_value": _json_safe_value(plan["approved_value"]),
                "reviewer_id": decision.get("reviewer_id"),
                "approval_timestamp": _iso_timestamp(
                    decision.get("decided_at") or proposal.get("reviewed_at")
                ),
                "decision_id": decision.get("decision_id"),
                "proposal_version": int(
                    proposal.get("proposal_version") or 1
                ),
                "source_url": proposal.get("source_url"),
                "snapshot_id": proposal.get("snapshot_id"),
                "evidence_reference": proposal.get("evidence_reference"),
            }
        )

    summary = {
        "total_records": len(entries),
        "approved_corrections_applied": len(corrections),
        "unchanged_records": len(entries) - len(applied_entry_ids),
        "pending_proposals_ignored": ignored_counts["pending"],
        "rejected_proposals_ignored": ignored_counts["rejected"],
        "needs_changes_proposals_ignored": ignored_counts["needs_changes"],
        "export_timestamp": _iso_timestamp(created_at),
    }
    audit = _build_audit(
        export_id=export_id,
        batch_id=batch_id,
        summary=summary,
        corrections=corrections,
    )
    record_fields = [
        record_copies[_entry_id_for(entry, batch_id)] for entry in entries
    ]
    if export_format == "xlsx":
        content, audit_sheet_title = _build_xlsx(
            batch,
            entries,
            record_copies,
            include_audit=include_audit,
            audit=audit,
        )
    else:
        content = _build_json(
            export_id=export_id,
            batch=batch,
            record_fields=record_fields,
            include_audit=include_audit,
            audit=audit,
            generated_at=_iso_timestamp(created_at) or "",
        )
        audit_sheet_title = None
    content_hash = hashlib.sha256(content).hexdigest()
    approved_decision_ids = sorted(
        str(plan["decision"].get("decision_id")) for plan in ordered_plans
    )

    directory = Path(export_directory)
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ExportError(
            503,
            "Export output directory could not be prepared.",
        ) from exc
    stored_filename = f"{export_id}.{export_format}"
    target_path = directory / stored_filename
    temporary_path = directory / f".{export_id}.{uuid4().hex}.tmp"
    if include_audit and export_format == "xlsx":
        audit_reference = f"worksheet:{audit_sheet_title or AUDIT_SHEET_NAME}"
    elif include_audit and export_format == "json":
        audit_reference = "json:audit"
    else:
        audit_reference = None
    export_document: dict[str, Any] = {
        "export_id": export_id,
        "batch_id": batch_id,
        "format": export_format,
        "include_audit": bool(include_audit),
        "created_at": created_at,
        "record_count": len(entries),
        "correction_count": len(corrections),
        "status": "ready",
        "content_hash": content_hash,
        "audit_reference": audit_reference,
        "approved_decision_ids": approved_decision_ids,
        "decision_set_hash": decision_set_hash,
        "stored_filename": stored_filename,
        "byte_size": len(content),
        "summary": summary,
    }
    if cleaned_request_id is not None:
        export_document["request_id"] = cleaned_request_id
    try:
        temporary_path.write_bytes(content)
        os.replace(temporary_path, target_path)
    except OSError as exc:
        for path in (temporary_path, target_path):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        raise ExportError(
            503,
            "Export file could not be written.",
        ) from exc
    try:
        exports_collection.insert_one(export_document)
    except DuplicateKeyError as exc:
        try:
            target_path.unlink(missing_ok=True)
        except OSError:
            pass
        if cleaned_request_id is not None:
            existing_request = exports_collection.find_one(
                {"request_id": cleaned_request_id}
            )
            if existing_request is not None and existing_request.get(
                "batch_id"
            ) == batch_id and existing_request.get("format") == export_format:
                return _public_export(existing_request, idempotent=True)
        raise ExportError(
            409,
            "A conflicting export request was recorded; retry the request.",
        ) from exc
    except PyMongoError as exc:
        try:
            target_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise ExportError(
            503,
            "Export metadata could not be stored; the generated file was removed.",
        ) from exc
    return _public_export(export_document, idempotent=False)


def read_export_download(
    database: Database,
    export_id: str,
    *,
    export_directory: str,
) -> tuple[bytes, str, str]:
    export = database[EXPORT_COLLECTION].find_one({"export_id": export_id})
    if not export:
        raise ExportError(404, "Export was not found.")
    if export.get("status") != "ready":
        raise ExportError(
            409,
            "Export is not ready for download.",
        )
    export_format = export.get("format")
    if export_format not in SUPPORTED_EXPORT_FORMATS:
        raise ExportError(409, "Export format is not downloadable.")
    stored_filename = export.get("stored_filename") or f"{export_id}.{export_format}"
    if (
        not isinstance(stored_filename, str)
        or not stored_filename
        or Path(stored_filename).name != stored_filename
        or stored_filename in {".", ".."}
    ):
        raise ExportError(409, "Export file reference is invalid.")
    directory = Path(export_directory).resolve()
    candidate = (directory / stored_filename).resolve()
    if candidate.parent != directory:
        raise ExportError(409, "Export file reference is invalid.")
    if not candidate.is_file():
        raise ExportError(409, "Export file is unavailable.")
    try:
        content = candidate.read_bytes()
    except OSError as exc:
        raise ExportError(409, "Export file could not be read.") from exc
    expected_hash = export.get("content_hash")
    if expected_hash and hashlib.sha256(content).hexdigest() != expected_hash:
        raise ExportError(
            409,
            "Export file failed integrity verification.",
        )
    media_type = (
        XLSX_MEDIA_TYPE if export_format == "xlsx" else JSON_MEDIA_TYPE
    )
    download_name = _safe_download_filename(
        str(export.get("batch_id") or "batch"),
        export_id,
        export_format,
    )
    return content, media_type, download_name


__all__ = [
    "EXPORT_COLLECTION",
    "ExportError",
    "SUPPORTED_EXPORT_FORMATS",
    "create_batch_export",
    "ensure_export_indexes",
    "read_export_download",
]
