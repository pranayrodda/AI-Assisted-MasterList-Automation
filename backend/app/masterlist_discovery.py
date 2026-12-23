"""Analyst export discovery and triage against the configured MasterList (Task 8A).

This module is strictly read-only with respect to the configured MasterList
workbook and every existing MasterList collection. It parses an analyst-exported
distinct-value file (XLSX or JSON), normalizes values deterministically, compares
them with the configured reference workbook, and produces provisional
classifications for SME triage. No official website research, AI, or LLM calls
are made here.
"""

from __future__ import annotations

import json
import math
import zipfile
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4
from xml.etree import ElementTree

from rapidfuzz import fuzz

from .config import Settings
from .discovery_rules import JUNK_RULES_VERSION, match_junk_rule
from .hygiene.masterlist import MasterListReference, load_masterlist
from .masterlist_analyzer import normalize_value
from .masterlist_suggestions import (
    MIN_SIMILARITY,
    CandidateValue,
    _candidate_values,
    _identifiers_compatible,
    rank_candidates,
)
from .masterlist_uploads import (
    MAX_UPLOAD_BYTES,
    UPLOAD_BATCH_DATABASE,
    _xlsx_package_error,
    normalize_header,
)
from .synthetic_data.data_dictionary import (
    read_worksheet_names_from_bytes,
    read_worksheet_rows_from_bytes,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DISCOVERY_DATABASE = UPLOAD_BATCH_DATABASE
DISCOVERY_JOB_COLLECTION = "masterlist_discovery_jobs"
MAX_DISCOVERY_ROWS = 5000
MAX_RAW_VALUE_LENGTH = 2048
MAX_FIELD_NAME_LENGTH = 200
MAX_CONTEXT_LENGTH = 2048
MAX_VALIDATION_ERRORS = 1000
MAX_CANDIDATES = 3

EXACT_MATCH = "EXACT_MATCH"
NORMALIZED_MATCH = "NORMALIZED_MATCH"
POSSIBLE_ALIAS = "POSSIBLE_ALIAS"
POSSIBLE_NEW_ENTRY = "POSSIBLE_NEW_ENTRY"
JUNK_OR_PLACEHOLDER = "JUNK_OR_PLACEHOLDER"
UNRESOLVED = "UNRESOLVED"

CLASSIFICATIONS = (
    EXACT_MATCH,
    NORMALIZED_MATCH,
    POSSIBLE_ALIAS,
    POSSIBLE_NEW_ENTRY,
    JUNK_OR_PLACEHOLDER,
    UNRESOLVED,
)

SUPPORTED_CATEGORIES = ("CPUModel", "instanceType", "ServerOEM", "GPU", "OS")
# Only CPUModel matching is implemented in Task 8A. The remaining categories are
# accepted and stored so future tasks can add matching without a parser change.
IMPLEMENTED_CATEGORIES = ("CPUModel",)

_REFERENCE_SELECTORS = {
    "CPUModel": "cpu_models",
    "instanceType": "instance_types",
    "ServerOEM": "server_manufacturers",
}

_CATEGORY_ALIASES = {
    "cpumodel": "CPUModel",
    "cpu": "CPUModel",
    "processor": "CPUModel",
    "processors": "CPUModel",
    "instancetype": "instanceType",
    "cloudinstance": "instanceType",
    "instance": "instanceType",
    "serveroem": "ServerOEM",
    "server": "ServerOEM",
    "oem": "ServerOEM",
    "gpu": "GPU",
    "gpumodel": "GPU",
    "os": "OS",
    "operatingsystem": "OS",
}

_COLUMN_ALIASES = {
    "raw_value": ("rawvalue", "value", "distinctvalue", "distinctvalues"),
    "field_name": ("fieldname", "field", "fieldpath"),
    "frequency": ("frequency", "freq", "count", "occurrences"),
    "context": ("context", "source", "notes", "example"),
}

_SINGLE_COLUMN_HEADERS = {
    "rawvalue",
    "value",
    "distinctvalue",
    "distinctvalues",
    "cpumodel",
    "model",
    "instancetype",
    "serveroem",
    "gpu",
    "os",
}

_JSON_ROW_ALIASES = _COLUMN_ALIASES


class DiscoveryError(Exception):
    """Structured discovery error mapped to an HTTP response."""

    def __init__(self, status_code: int, detail: Any) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass
class DiscoveryInputRow:
    row_number: int
    field_name: str
    raw_value: str
    frequency: int
    frequency_assumed: bool
    context: str | None = None


@dataclass
class ParsedDiscoveryExport:
    category: str | None = None
    field_name: str | None = None
    input_format: str | None = None
    total_input_rows: int = 0
    rows: list[DiscoveryInputRow] = field(default_factory=list)
    validation_errors: list[str] = field(default_factory=list)


def _utc_iso() -> str:
    return (
        datetime.now(timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )


def canonical_category(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    return _CATEGORY_ALIASES.get(normalize_header(value))


def resolve_masterlist_path(configured_path: str | Path) -> Path:
    path = Path(configured_path)
    return path if path.is_absolute() else PROJECT_ROOT / path


def ensure_discovery_indexes(database: Any) -> None:
    jobs = database[DISCOVERY_JOB_COLLECTION]
    jobs.create_index("discovery_id", unique=True)
    jobs.create_index("created_at")


def _add_error(parsed: ParsedDiscoveryExport, message: str) -> None:
    if len(parsed.validation_errors) < MAX_VALIDATION_ERRORS:
        parsed.validation_errors.append(message)
    elif len(parsed.validation_errors) == MAX_VALIDATION_ERRORS:
        parsed.validation_errors.append("additional_validation_errors_omitted")


def _row_error(parsed: ParsedDiscoveryExport, row_number: int, code: str) -> None:
    _add_error(parsed, f"row {row_number}: {code}")


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _raw_text(value: Any) -> str | None:
    """Return a preserved raw value, or None when the value type is invalid."""

    if value is None:
        return ""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        if value.is_integer():
            return str(int(value))
        return repr(value)
    if isinstance(value, str):
        return value
    return None


def _parse_frequency(
    value: Any,
) -> tuple[int | None, bool, str | None]:
    """Return (frequency, assumed, error_code). Blank input defaults to 1."""

    if value is None:
        return 1, True, None
    if isinstance(value, bool):
        return None, False, "invalid_frequency"
    if isinstance(value, str) and not value.strip():
        return 1, True, None
    number: int | None = None
    if isinstance(value, int):
        number = value
    elif isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            return None, False, "invalid_frequency"
        number = int(value)
    elif isinstance(value, str):
        text = value.strip()
        try:
            number = int(text)
        except ValueError:
            try:
                parsed_float = float(text)
            except ValueError:
                return None, False, "invalid_frequency"
            if not math.isfinite(parsed_float) or not parsed_float.is_integer():
                return None, False, "invalid_frequency"
            number = int(parsed_float)
    else:
        return None, False, "invalid_frequency"
    if number is None or number < 1:
        return None, False, "invalid_frequency"
    return number, False, None


def _append_row(
    parsed: ParsedDiscoveryExport,
    *,
    row_number: int,
    raw_value: Any,
    frequency_value: Any,
    field_value: Any,
    context_value: Any,
    default_field_name: str | None,
) -> None:
    field_name = _clean_text(field_value) or default_field_name
    if not field_name:
        _row_error(parsed, row_number, "missing_field_name")
        return
    if len(field_name) > MAX_FIELD_NAME_LENGTH:
        _row_error(parsed, row_number, "field_name_too_long")
        return
    raw_text = _raw_text(raw_value)
    if raw_text is None:
        _row_error(parsed, row_number, "invalid_raw_value")
        return
    if len(raw_text) > MAX_RAW_VALUE_LENGTH:
        _row_error(parsed, row_number, "raw_value_too_long")
        return
    frequency, assumed, frequency_error = _parse_frequency(frequency_value)
    if frequency_error or frequency is None:
        _row_error(parsed, row_number, frequency_error or "invalid_frequency")
        return
    context = _clean_text(context_value)
    if context is not None:
        context = context[:MAX_CONTEXT_LENGTH]
    parsed.rows.append(
        DiscoveryInputRow(
            row_number=row_number,
            field_name=field_name,
            raw_value=raw_text,
            frequency=frequency,
            frequency_assumed=assumed,
            context=context,
        )
    )


def _format_a_column_indexes(header: list[str]) -> dict[str, int]:
    indexes: dict[str, int] = {}
    for key, aliases in _COLUMN_ALIASES.items():
        for alias in aliases:
            if alias in header:
                indexes[key] = header.index(alias)
                break
    return indexes


def _cell(row: list[str], index: int | None) -> Any:
    if index is None or index >= len(row):
        return None
    return row[index]


def _parse_xlsx(
    parsed: ParsedDiscoveryExport,
    content: bytes,
    requested_field_name: str | None,
) -> None:
    package_error = _xlsx_package_error(content)
    if package_error:
        _add_error(parsed, package_error)
        return
    try:
        sheet_names = read_worksheet_names_from_bytes(content)
    except (
        OSError,
        RuntimeError,
        NotImplementedError,
        zipfile.BadZipFile,
        ElementTree.ParseError,
        KeyError,
        zlib.error,
    ):
        _add_error(parsed, "invalid_xlsx_structure")
        return
    if not sheet_names:
        _add_error(parsed, "xlsx_has_no_worksheets")
        return
    try:
        rows = read_worksheet_rows_from_bytes(
            content,
            sheet_names[0],
            strip_values=False,
        )
    except (
        OSError,
        RuntimeError,
        NotImplementedError,
        zipfile.BadZipFile,
        ElementTree.ParseError,
        KeyError,
        ValueError,
        IndexError,
        zlib.error,
    ):
        _add_error(parsed, "invalid_xlsx_structure")
        return
    if not rows:
        _add_error(parsed, "no_data_rows")
        return

    populated_counts = [
        sum(1 for cell in row if str(cell).strip()) for row in rows
    ]
    if max(populated_counts or [0]) <= 1:
        _parse_single_column(parsed, rows, requested_field_name)
        return

    header = [normalize_header(str(cell)) for cell in rows[0]]
    indexes = _format_a_column_indexes(header)
    if "raw_value" not in indexes:
        _add_error(parsed, "missing_raw_value_column")
        return
    parsed.input_format = "format_a"
    for row_number, row in enumerate(rows[1:], start=2):
        if not any(str(cell).strip() for cell in row):
            continue
        _append_row(
            parsed,
            row_number=row_number,
            raw_value=_cell(row, indexes.get("raw_value")),
            frequency_value=_cell(row, indexes.get("frequency")),
            field_value=_cell(row, indexes.get("field_name")),
            context_value=_cell(row, indexes.get("context")),
            default_field_name=requested_field_name,
        )


def _parse_single_column(
    parsed: ParsedDiscoveryExport,
    rows: list[list[str]],
    requested_field_name: str | None,
) -> None:
    parsed.input_format = "format_b"
    start = 0
    if rows:
        first = next((cell for cell in rows[0] if str(cell).strip()), "")
        if normalize_header(str(first)) in _SINGLE_COLUMN_HEADERS:
            start = 1
    if not requested_field_name:
        # Format B always requires an explicit field name; the category is
        # validated once the whole export has been parsed.
        _add_error(parsed, "missing_field_name")
        return
    for offset, row in enumerate(rows[start:], start=start + 1):
        if not any(str(cell).strip() for cell in row):
            continue
        _append_row(
            parsed,
            row_number=offset,
            raw_value=row[0] if row else "",
            frequency_value=None,
            field_value=requested_field_name,
            context_value=None,
            default_field_name=requested_field_name,
        )


def _parse_json(
    parsed: ParsedDiscoveryExport,
    content: bytes,
    requested_category: str | None,
    requested_field_name: str | None,
) -> None:
    try:
        payload = json.loads(content)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        _add_error(parsed, "malformed_json")
        return
    if not isinstance(payload, dict):
        _add_error(parsed, "json_root_must_be_an_object")
        return

    raw_category = payload.get("category", payload.get("masterlist_category"))
    payload_category: str | None = None
    if raw_category is not None:
        payload_category = canonical_category(raw_category)
        if payload_category is None:
            _add_error(parsed, "unsupported_category")
            return
    if (
        requested_category
        and payload_category
        and requested_category != payload_category
    ):
        _add_error(parsed, "category_mismatch")
        return
    parsed.category = requested_category or payload_category
    field_name = (
        _clean_text(payload.get("field_name", payload.get("field")))
        or requested_field_name
    )

    if "values" in payload:
        items = payload["values"]
        forced_format = "format_b"
    elif "rows" in payload:
        items = payload["rows"]
        forced_format = None
    else:
        _add_error(parsed, "json_rows_must_be_an_array")
        return
    if not isinstance(items, list):
        _add_error(parsed, "json_rows_must_be_an_array")
        return

    if forced_format == "format_b":
        if any(isinstance(item, (dict, list)) or isinstance(item, bool) for item in items):
            _add_error(parsed, "json_values_must_be_scalars")
            return
        parsed.input_format = "format_b"
        _append_json_values(parsed, items, field_name)
        return

    if all(isinstance(item, dict) for item in items):
        parsed.input_format = "format_a"
        _append_json_objects(parsed, items, field_name)
        return
    if all(
        not isinstance(item, (dict, list, bool)) for item in items
    ) and items:
        parsed.input_format = "format_b"
        _append_json_values(parsed, items, field_name)
        return
    if not items:
        return
    _add_error(parsed, "json_rows_must_have_uniform_shape")


def _append_json_values(
    parsed: ParsedDiscoveryExport,
    items: list[Any],
    field_name: str | None,
) -> None:
    if not field_name:
        _add_error(parsed, "missing_field_name")
        return
    for row_number, item in enumerate(items, start=1):
        _append_row(
            parsed,
            row_number=row_number,
            raw_value=item,
            frequency_value=None,
            field_value=field_name,
            context_value=None,
            default_field_name=field_name,
        )


def _append_json_objects(
    parsed: ParsedDiscoveryExport,
    items: list[dict[str, Any]],
    default_field_name: str | None,
) -> None:
    for row_number, item in enumerate(items, start=1):
        normalized = {
            normalize_header(str(key)): value
            for key, value in item.items()
            if isinstance(key, str)
        }

        def pick(key: str) -> Any:
            for alias in _JSON_ROW_ALIASES[key]:
                if alias in normalized:
                    return normalized[alias]
            return None

        if not any(alias in normalized for alias in _JSON_ROW_ALIASES["raw_value"]):
            _row_error(parsed, row_number, "missing_raw_value")
            continue
        _append_row(
            parsed,
            row_number=row_number,
            raw_value=pick("raw_value"),
            frequency_value=pick("frequency"),
            field_value=pick("field_name"),
            context_value=pick("context"),
            default_field_name=default_field_name,
        )


def parse_discovery_upload(
    filename: str,
    content: bytes,
    *,
    category: str | None = None,
    field_name: str | None = None,
) -> ParsedDiscoveryExport:
    """Parse and validate an analyst export without modifying it."""

    parsed = ParsedDiscoveryExport()
    suffix = Path(filename.replace("\\", "/")).suffix.casefold()
    if suffix not in {".xlsx", ".json"}:
        _add_error(parsed, "unsupported_file_extension")
        return parsed
    if len(content) > MAX_UPLOAD_BYTES:
        _add_error(parsed, "file_too_large")
        return parsed
    if not content:
        _add_error(parsed, "empty_file")
        return parsed

    requested_category = None
    if category is not None and str(category).strip():
        requested_category = canonical_category(category)
        if requested_category is None:
            _add_error(parsed, "unsupported_category")
            return parsed
    parsed.category = requested_category

    requested_field_name = _clean_text(field_name)
    if requested_field_name and len(requested_field_name) > MAX_FIELD_NAME_LENGTH:
        _add_error(parsed, "field_name_too_long")
        return parsed

    if suffix == ".json":
        _parse_json(
            parsed,
            content,
            requested_category,
            requested_field_name,
        )
    else:
        _parse_xlsx(parsed, content, requested_field_name)

    if parsed.category is None:
        _add_error(parsed, "missing_category")
    if not parsed.rows and not parsed.validation_errors:
        _add_error(parsed, "no_data_rows")
    if len(parsed.rows) > MAX_DISCOVERY_ROWS:
        _add_error(parsed, "too_many_rows")

    parsed.total_input_rows = len(parsed.rows)
    distinct_fields = {row.field_name for row in parsed.rows}
    if len(distinct_fields) == 1:
        parsed.field_name = next(iter(distinct_fields))
    elif len(distinct_fields) > 1:
        parsed.field_name = "multiple"
    else:
        parsed.field_name = requested_field_name
    return parsed


def _aggregate_rows(
    rows: list[DiscoveryInputRow],
) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        key = (row.field_name.casefold(), row.raw_value)
        group = groups.get(key)
        if group is None:
            group = {
                "field_name": row.field_name,
                "raw_value": row.raw_value,
                "frequency": 0,
                "frequency_assumed": True,
                "input_references": [],
            }
            groups[key] = group
        group["frequency"] += row.frequency
        group["frequency_assumed"] = (
            group["frequency_assumed"] and row.frequency_assumed
        )
        group["input_references"].append(
            {
                "row_number": row.row_number,
                "frequency": row.frequency,
                "frequency_assumed": row.frequency_assumed,
            }
        )
    return list(groups.values())


def _reference_candidates(
    reference: MasterListReference,
    category: str,
) -> list[CandidateValue]:
    selector = _REFERENCE_SELECTORS.get(category)
    if selector is None or category not in IMPLEMENTED_CATEGORIES:
        return []
    return _candidate_values(reference, selector)


def _deterministic_candidate(
    value: str,
    sheet: str,
    workbook_name: str,
    explanation: str,
) -> dict[str, Any]:
    return {
        "candidate_reference_value": value,
        "similarity_score": 100.0,
        "ranking_score": 100.0,
        "match_explanation": explanation,
        "source_sheet": sheet,
        "source_workbook": workbook_name,
        "metadata_status": "unavailable",
        "metadata_mismatches": [],
    }


def _identifier_warnings(
    raw_value: str,
    candidates: list[CandidateValue],
    workbook_name: str,
) -> list[dict[str, Any]]:
    warnings: list[dict[str, Any]] = []
    for candidate in candidates:
        if _identifiers_compatible(raw_value, candidate.value):
            continue
        similarity = float(
            fuzz.ratio(
                normalize_value(raw_value),
                normalize_value(candidate.value),
            )
        )
        if similarity < MIN_SIMILARITY:
            continue
        warnings.append(
            {
                "candidate": candidate.value,
                "similarity_score": round(similarity, 2),
                "reason": (
                    "Distinct CPU SKU/model identifier; excluded from "
                    "equivalence suggestions."
                ),
                "source_sheet": candidate.source_sheet,
                "source_workbook": workbook_name,
            }
        )
    warnings.sort(
        key=lambda warning: (
            -warning["similarity_score"],
            warning["candidate"].casefold(),
        )
    )
    return warnings[:MAX_CANDIDATES]


def _result(
    group: dict[str, Any],
    classification: str,
    *,
    normalized_value: str,
    reason: str,
    suggested_canonical: str | None = None,
    top_candidates: list[dict[str, Any]] | None = None,
    identifier_warnings: list[dict[str, Any]] | None = None,
    reference_sheet: str | None = None,
    workbook_name: str | None = None,
    junk_rule: dict[str, str] | None = None,
) -> dict[str, Any]:
    return {
        "field_name": group["field_name"],
        "original_value": group["raw_value"],
        "frequency": group["frequency"],
        "frequency_assumed": group["frequency_assumed"],
        "normalized_value": normalized_value,
        "classification": classification,
        "suggested_canonical_value": suggested_canonical,
        "top_candidates": top_candidates or [],
        "identifier_mismatch_warnings": identifier_warnings or [],
        "reason": reason,
        "reference_source": workbook_name if suggested_canonical else None,
        "reference_sheet": reference_sheet,
        "requires_official_research": classification
        in {POSSIBLE_NEW_ENTRY, UNRESOLVED},
        "requires_sme_review": classification
        in {POSSIBLE_ALIAS, POSSIBLE_NEW_ENTRY, UNRESOLVED},
        "junk_rule": junk_rule,
        "input_references": group["input_references"],
    }


def _classify_group(
    group: dict[str, Any],
    *,
    category: str,
    candidates: list[CandidateValue],
    exact_map: dict[str, CandidateValue],
    normalized_map: dict[str, dict[str, str]],
    workbook_name: str,
) -> dict[str, Any]:
    raw_value = group["raw_value"]
    trimmed = raw_value.strip()
    normalized = normalize_value(trimmed)

    junk_rule = match_junk_rule(trimmed, category, group["field_name"])
    if junk_rule is not None:
        return _result(
            group,
            JUNK_OR_PLACEHOLDER,
            normalized_value=normalized,
            reason=(
                f"Matched junk/placeholder rule '{junk_rule['rule_id']}' "
                f"(rules version {junk_rule['version']}): "
                f"{junk_rule['description']}."
            ),
            junk_rule=junk_rule,
        )

    if category not in IMPLEMENTED_CATEGORIES:
        return _result(
            group,
            UNRESOLVED,
            normalized_value=normalized,
            reason=(
                f"Category '{category}' is accepted for future discovery, but "
                "vendor-specific matching is not implemented in Task 8A."
            ),
        )

    exact = exact_map.get(trimmed)
    if exact is not None:
        return _result(
            group,
            EXACT_MATCH,
            normalized_value=normalized,
            reason="Raw value exactly matches a configured MasterList reference.",
            suggested_canonical=exact.value,
            top_candidates=[
                _deterministic_candidate(
                    exact.value,
                    exact.source_sheet,
                    workbook_name,
                    "Exact raw-value match in the configured MasterList.",
                )
            ],
            reference_sheet=exact.source_sheet,
            workbook_name=workbook_name,
        )

    normalized_matches = normalized_map.get(normalized)
    if normalized_matches:
        if len(normalized_matches) == 1:
            value, sheet = next(iter(normalized_matches.items()))
            return _result(
                group,
                NORMALIZED_MATCH,
                normalized_value=normalized,
                reason=(
                    "Deterministic normalization produces a single unambiguous "
                    "reference match."
                ),
                suggested_canonical=value,
                top_candidates=[
                    _deterministic_candidate(
                        value,
                        sheet,
                        workbook_name,
                        "Unambiguous normalization match in the configured MasterList.",
                    )
                ],
                reference_sheet=sheet,
                workbook_name=workbook_name,
            )
        conflicting = [
            _deterministic_candidate(
                value,
                sheet,
                workbook_name,
                "Conflicting normalization match in the configured MasterList.",
            )
            for value, sheet in sorted(normalized_matches.items())
        ]
        return _result(
            group,
            UNRESOLVED,
            normalized_value=normalized,
            reason=(
                "Multiple reference values share the same normalized form; "
                "a human must disambiguate the canonical value."
            ),
            top_candidates=conflicting,
            workbook_name=workbook_name,
        )

    ranked = rank_candidates(trimmed, candidates, top_n=MAX_CANDIDATES)
    warnings = _identifier_warnings(trimmed, candidates, workbook_name)
    if ranked:
        for candidate in ranked:
            candidate["source_workbook"] = workbook_name
        if len(ranked) > 1:
            first, second = ranked[0], ranked[1]
            if (
                first["ranking_score"] == second["ranking_score"]
                and first["similarity_score"] == second["similarity_score"]
                and first["candidate_reference_value"]
                != second["candidate_reference_value"]
            ):
                return _result(
                    group,
                    UNRESOLVED,
                    normalized_value=normalized,
                    reason=(
                        "Multiple reference candidates tie on fuzzy similarity; "
                        "the suggestion is conflicting and requires human review."
                    ),
                    top_candidates=ranked,
                    identifier_warnings=warnings,
                    workbook_name=workbook_name,
                )
        top = ranked[0]
        return _result(
            group,
            POSSIBLE_ALIAS,
            normalized_value=normalized,
            reason=(
                "RapidFuzz suggests an existing reference candidate. This is a "
                "provisional alias only; fuzzy similarity never establishes "
                "correctness and requires SME verification."
            ),
            suggested_canonical=top["candidate_reference_value"],
            top_candidates=ranked,
            identifier_warnings=warnings,
            reference_sheet=top["source_sheet"],
            workbook_name=workbook_name,
        )

    reason = (
        "No compatible reference candidate exists. This is a provisional new "
        "entry and requires official research and SME review."
    )
    if warnings:
        reason = (
            "No compatible reference candidate exists. Similar reference values "
            "were excluded because SKU/model identifiers differ; research the "
            "official value before proposing a new entry."
        )
    return _result(
        group,
        POSSIBLE_NEW_ENTRY,
        normalized_value=normalized,
        reason=reason,
        identifier_warnings=warnings,
        workbook_name=workbook_name,
    )


_CLASSIFICATION_ORDER = {name: index for index, name in enumerate(CLASSIFICATIONS)}


def analyze_discovery_export(
    parsed: ParsedDiscoveryExport,
    reference: MasterListReference,
    *,
    workbook_name: str,
) -> dict[str, Any]:
    if parsed.category is None:
        raise DiscoveryError(422, "MasterList category is required.")

    groups = _aggregate_rows(parsed.rows)
    candidates = _reference_candidates(reference, parsed.category)
    if parsed.category in IMPLEMENTED_CATEGORIES and not candidates:
        raise DiscoveryError(
            503,
            "Configured MasterList workbook has no CPUModel reference values.",
        )

    exact_map: dict[str, CandidateValue] = {}
    normalized_map: dict[str, dict[str, str]] = {}
    for candidate in candidates:
        exact_map.setdefault(candidate.value, candidate)
        normalized_map.setdefault(
            normalize_value(candidate.value), {}
        )[candidate.value] = candidate.source_sheet

    results = [
        _classify_group(
            group,
            category=parsed.category,
            candidates=candidates,
            exact_map=exact_map,
            normalized_map=normalized_map,
            workbook_name=workbook_name,
        )
        for group in groups
    ]
    results.sort(
        key=lambda row: (
            -row["frequency"],
            _CLASSIFICATION_ORDER.get(row["classification"], 99),
            row["original_value"].casefold(),
        )
    )

    classification_counts = {name: 0 for name in CLASSIFICATIONS}
    for row in results:
        classification_counts[row["classification"]] += 1

    input_summary = {
        "total_input_rows": parsed.total_input_rows,
        "distinct_value_count": len(groups),
        "duplicate_input_row_count": parsed.total_input_rows - len(groups),
        "assumed_frequency_row_count": sum(
            1 for row in parsed.rows if row.frequency_assumed
        ),
    }
    return {
        "input_summary": input_summary,
        "classification_counts": classification_counts,
        "total_affected_frequency": sum(
            row["frequency"] for row in results
        ),
        "results": results,
    }


def build_discovery_job(
    parsed: ParsedDiscoveryExport,
    settings: Settings,
    *,
    filename: str,
    content_hash: str,
    reference_loader: Any = load_masterlist,
) -> dict[str, Any]:
    """Compare an analyst export with the configured MasterList and build a job."""

    workbook_path = resolve_masterlist_path(settings.masterlist_path)
    if not workbook_path.is_file():
        raise DiscoveryError(
            503,
            "Configured MasterList workbook is unavailable; discovery requires "
            "the existing reference workbook.",
        )
    try:
        reference = reference_loader(workbook_path)
    except (
        OSError,
        ValueError,
        zipfile.BadZipFile,
        ElementTree.ParseError,
        KeyError,
        IndexError,
        zlib.error,
    ) as exc:
        raise DiscoveryError(
            503,
            "Configured MasterList workbook could not be read.",
        ) from exc

    analysis = analyze_discovery_export(
        parsed,
        reference,
        workbook_name=workbook_path.name,
    )
    discovery_id = str(uuid4())
    created_at = _utc_iso()
    return {
        "discovery_id": discovery_id,
        "status": "completed",
        "input_type": "ANALYST_EXPORT",
        "input_format": parsed.input_format,
        "category": parsed.category,
        "field_name": parsed.field_name,
        "filename": filename,
        "content_sha256": content_hash,
        "created_at": created_at,
        "completed_at": created_at,
        "junk_rules_version": JUNK_RULES_VERSION,
        "reference": {
            "source": "configured_masterlist_workbook",
            "workbook": workbook_path.name,
            "approval_status": "approval_not_verified",
            "candidate_count": len(
                _reference_candidates(reference, parsed.category or "")
            ),
        },
        "input_summary": analysis["input_summary"],
        "classification_counts": analysis["classification_counts"],
        "total_affected_frequency": analysis["total_affected_frequency"],
        "report_reference": f"discovery_report:{discovery_id}",
        "results": analysis["results"],
    }


def public_discovery(job: dict[str, Any]) -> dict[str, Any]:
    discovery_id = job.get("discovery_id")
    status_value = job.get("status")
    return {
        "discovery_id": discovery_id,
        "status": status_value,
        "input_type": job.get("input_type"),
        "input_format": job.get("input_format"),
        "category": job.get("category"),
        "field_name": job.get("field_name"),
        "filename": job.get("filename"),
        "created_at": job.get("created_at"),
        "completed_at": job.get("completed_at"),
        "junk_rules_version": job.get("junk_rules_version"),
        "reference": job.get("reference"),
        "input_summary": job.get("input_summary"),
        "classification_counts": job.get("classification_counts"),
        "total_affected_frequency": job.get("total_affected_frequency"),
        "report_reference": job.get("report_reference"),
        "report_download_url": (
            f"/masterlist/discovery/{discovery_id}/download"
            if status_value == "completed" and discovery_id
            else None
        ),
    }
