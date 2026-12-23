"""Analyst export discovery and triage against the MasterList references (Task 8A.1).

This module is strictly read-only with respect to every configured reference
workbook and every existing MasterList collection. It parses an analyst-exported
distinct-value file (XLSX or JSON), resolves category-specific context columns,
compares values with the configured reference data through the versioned
category registry, and produces provisional classifications for SME triage. No
official website research, AI, or LLM calls are made here.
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

from .config import Settings
from .discovery_matching import MatchOutcome, match_group
from .discovery_reference import (
    APPROVAL_NOT_VERIFIED,
    REFERENCE_STATUS_MISSING,
    ReferenceBundle,
    load_reference_bundle,
    resolve_reference_path,
)
from .discovery_registry import (
    CATEGORY_REGISTRY_VERSION,
    CategorySpec,
    canonical_category,
    category_spec,
    context_used,
    implemented_categories,
    registry_document,
    resolve_context,
    supported_categories,
)
from .discovery_rules import (
    CLASSIFICATIONS,
    EXACT_MATCH,
    JUNK_OR_PLACEHOLDER,
    JUNK_RULES_VERSION,
    NORMALIZED_MATCH,
    NO_REFERENCE_DATA,
    POSSIBLE_ALIAS,
    POSSIBLE_NEW_ENTRY,
    UNRESOLVED,
    match_junk_rule,
)
from .masterlist_analyzer import normalize_value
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
MAX_CONTEXT_FIELDS = 16
MAX_VALIDATION_ERRORS = 1000
MAX_CANDIDATES = 3

SUPPORTED_CATEGORIES = supported_categories()
IMPLEMENTED_CATEGORIES = implemented_categories()

__all__ = [
    "CLASSIFICATIONS",
    "DISCOVERY_DATABASE",
    "DISCOVERY_JOB_COLLECTION",
    "EXACT_MATCH",
    "IMPLEMENTED_CATEGORIES",
    "JUNK_OR_PLACEHOLDER",
    "NORMALIZED_MATCH",
    "NO_REFERENCE_DATA",
    "POSSIBLE_ALIAS",
    "POSSIBLE_NEW_ENTRY",
    "SUPPORTED_CATEGORIES",
    "UNRESOLVED",
    "DiscoveryError",
    "DiscoveryInputRow",
    "ParsedDiscoveryExport",
    "analyze_discovery_export",
    "build_discovery_job",
    "canonical_category",
    "ensure_discovery_indexes",
    "parse_discovery_upload",
    "public_discovery",
    "resolve_masterlist_path",
]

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
    "servermodel",
    "gpu",
    "os",
    "operatingsystem",
}

_CORE_COLUMN_KEYS = frozenset(_COLUMN_ALIASES)
_JSON_ROW_ALIASES = _COLUMN_ALIASES
_JSON_CORE_KEYS = frozenset(
    alias for aliases in _COLUMN_ALIASES.values() for alias in aliases
)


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


def resolve_masterlist_path(configured_path: str | Path) -> Path:
    """Resolve a configured workbook path relative to the project root."""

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


@dataclass
class DiscoveryInputRow:
    row_number: int
    field_name: str
    raw_value: str
    frequency: int
    frequency_assumed: bool
    context: dict[str, str] = field(default_factory=dict)


def _context_fields(
    extra_context: dict[str, Any] | None,
    context_value: Any,
) -> dict[str, str]:
    """Collect category context columns without dropping the original names."""

    fields: dict[str, str] = {}
    dict_context = context_value if isinstance(context_value, dict) else {}
    for source in (extra_context or {}, dict_context):
        for key, value in source.items():
            if len(fields) >= MAX_CONTEXT_FIELDS:
                break
            if isinstance(value, (dict, list, tuple)):
                continue
            text = _clean_text(value)
            if not text:
                continue
            fields.setdefault(str(key).strip(), text[:MAX_CONTEXT_LENGTH])
    if isinstance(context_value, str):
        text = _clean_text(context_value)
        if text and len(fields) < MAX_CONTEXT_FIELDS:
            fields.setdefault("context", text[:MAX_CONTEXT_LENGTH])
    return fields


def _append_row(
    parsed: ParsedDiscoveryExport,
    *,
    row_number: int,
    raw_value: Any,
    frequency_value: Any,
    field_value: Any,
    context_value: Any,
    default_field_name: str | None,
    extra_context: dict[str, Any] | None = None,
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
    parsed.rows.append(
        DiscoveryInputRow(
            row_number=row_number,
            field_name=field_name,
            raw_value=raw_text,
            frequency=frequency,
            frequency_assumed=assumed,
            context=_context_fields(extra_context, context_value),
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
    context_headers = [
        (index, str(cell).strip())
        for index, cell in enumerate(rows[0])
        if str(cell).strip()
        and normalize_header(str(cell)) not in _CORE_COLUMN_KEYS
    ]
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
            extra_context={
                header_text: _cell(row, index)
                for index, header_text in context_headers
            },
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
            extra_context={
                str(key): value
                for key, value in item.items()
                if isinstance(key, str)
                and normalize_header(key) not in _JSON_CORE_KEYS
            },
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
    spec: CategorySpec,
) -> list[dict[str, Any]]:
    """Aggregate identical values that share the same identity context.

    Rows that differ only in a composite-identity discriminator (manufacturer,
    cloud provider, OS version) must never be merged, so the identity context is
    part of the aggregation key.
    """

    groups: dict[tuple[Any, ...], dict[str, Any]] = {}
    for row in rows:
        roles = resolve_context(spec, row.context) if row.context else {}
        identity_key = tuple(
            sorted(
                (role, normalize_value(roles[role]))
                for role in spec.context_key_roles
                if roles.get(role)
            )
        )
        key = (row.field_name.casefold(), row.raw_value, identity_key)
        group = groups.get(key)
        if group is None:
            group = {
                "field_name": row.field_name,
                "raw_value": row.raw_value,
                "frequency": 0,
                "frequency_assumed": True,
                "context": dict(row.context),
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


def _result(
    group: dict[str, Any],
    outcome: MatchOutcome,
    *,
    category: str,
    normalized_value: str,
    context: list[dict[str, str]],
    reference_approval_status: str,
    reference_status: str,
    junk_rule: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Render a matching outcome into the stored, reportable result row."""

    classification = outcome.classification
    requires_official_research = (
        outcome.requires_official_research
        if outcome.requires_official_research is not None
        else classification in {POSSIBLE_NEW_ENTRY, UNRESOLVED}
    )
    requires_sme_review = (
        outcome.requires_sme_review
        if outcome.requires_sme_review is not None
        else classification in {POSSIBLE_ALIAS, POSSIBLE_NEW_ENTRY, UNRESOLVED}
    )
    return {
        "category": category,
        "field_name": group["field_name"],
        "original_value": group["raw_value"],
        "frequency": group["frequency"],
        "frequency_assumed": group["frequency_assumed"],
        "normalized_value": normalized_value,
        "classification": classification,
        "suggested_canonical_value": outcome.suggested,
        "top_candidates": outcome.top_candidates,
        "identifier_mismatch_warnings": outcome.warnings,
        "reason": outcome.reason,
        "context_used": context,
        "reference_source": outcome.reference_source if outcome.suggested else None,
        "reference_sheet": outcome.reference_sheet,
        "reference_approval_status": reference_approval_status,
        "reference_status": reference_status,
        "identity_ambiguous": outcome.identity_ambiguous,
        "requires_official_research": requires_official_research,
        "requires_sme_review": requires_sme_review,
        "junk_rule": junk_rule,
        "input_references": group["input_references"],
    }


def _classify_group(
    group: dict[str, Any],
    *,
    category: str,
    spec: CategorySpec,
    bundle: ReferenceBundle,
) -> dict[str, Any]:
    """Classify one aggregated value through the registry's matching strategy."""

    trimmed = group["raw_value"].strip()
    normalized = normalize_value(trimmed)
    reference = bundle.get(category)
    approval_status = (
        reference.approval_status if reference else APPROVAL_NOT_VERIFIED
    )
    reference_status = reference.status if reference else REFERENCE_STATUS_MISSING
    context = context_used(spec, group.get("context") or {})

    junk_rule = match_junk_rule(trimmed, category, group["field_name"])
    if junk_rule is not None:
        outcome = MatchOutcome(
            classification=JUNK_OR_PLACEHOLDER,
            reason=(
                f"Matched junk/placeholder rule '{junk_rule['rule_id']}' "
                f"(rules version {junk_rule['version']}): "
                f"{junk_rule['description']}."
            ),
        )
    elif not spec.implemented:
        outcome = MatchOutcome(
            classification=UNRESOLVED,
            reason=(
                f"Category '{category}' is accepted for future discovery, but "
                "vendor-specific matching is not implemented in Task 8A."
            ),
            identity_ambiguous=True,
        )
    else:
        outcome = match_group(group, spec, bundle)

    return _result(
        group,
        outcome,
        category=category,
        normalized_value=normalized,
        context=context,
        reference_approval_status=approval_status,
        reference_status=reference_status,
        junk_rule=junk_rule,
    )


_CLASSIFICATION_ORDER = {name: index for index, name in enumerate(CLASSIFICATIONS)}


def _category_summary(results: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    summary: dict[str, dict[str, int]] = {}
    for row in results:
        category = row.get("category") or "unknown"
        counts = summary.setdefault(category, {name: 0 for name in CLASSIFICATIONS})
        counts[row["classification"]] += 1
    return summary


def analyze_discovery_export(
    parsed: ParsedDiscoveryExport,
    bundle: ReferenceBundle,
) -> dict[str, Any]:
    """Classify a parsed analyst export against the configured reference data."""

    if parsed.category is None:
        raise DiscoveryError(422, "MasterList category is required.")
    spec = category_spec(parsed.category)
    if spec is None:
        raise DiscoveryError(422, "Unsupported MasterList category.")

    groups = _aggregate_rows(parsed.rows, spec)
    results = [
        _classify_group(
            group,
            category=parsed.category,
            spec=spec,
            bundle=bundle,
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

    classification_counts: dict[str, int] = {}
    for name in CLASSIFICATIONS:
        count = sum(1 for row in results if row["classification"] == name)
        if count:
            classification_counts[name] = count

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
        "category_summary": _category_summary(results),
        "total_affected_frequency": sum(
            row["frequency"] for row in results
        ),
        "results": results,
    }


def _registry_metadata() -> dict[str, Any]:
    """Compact registry description stored with every discovery job."""

    document = registry_document()
    return {
        "version": document["version"],
        "categories": {
            item["category"]: {
                "implemented": item["implemented"],
                "identity": item["identity"],
                "matching_strategy": item["matching_strategy"],
                "identifier_protection": item["identifier_protection"],
                "junk_scopes": item["junk_scopes"],
            }
            for item in document["categories"]
        },
    }


def build_discovery_job(
    parsed: ParsedDiscoveryExport,
    settings: Settings,
    *,
    filename: str,
    content_hash: str,
    bundle: ReferenceBundle | None = None,
) -> dict[str, Any]:
    """Compare an analyst export with the configured references and build a job."""

    bundle = bundle if bundle is not None else load_reference_bundle(settings)
    analysis = analyze_discovery_export(parsed, bundle)
    category_metadata = bundle.metadata(parsed.category)
    source_files = list(category_metadata.get("source_files") or [])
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
        "category_registry": _registry_metadata(),
        "reference": {
            "source": "configured_masterlist_reference",
            "workbook": source_files[0] if source_files else None,
            "source_files": source_files,
            "status": category_metadata.get("status"),
            "approval_status": category_metadata.get("approval_status"),
            "candidate_count": category_metadata.get("candidate_count", 0),
            "alias_count": category_metadata.get("alias_count", 0),
            "issues": category_metadata.get("issues", []),
            "categories": {
                category: bundle.metadata(category)
                for category in bundle.categories
            },
            "registry_version": bundle.registry_version,
        },
        "input_summary": analysis["input_summary"],
        "classification_counts": analysis["classification_counts"],
        "category_summary": analysis["category_summary"],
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
        "category_registry_version": (
            job.get("category_registry") or {}
        ).get("version"),
        "reference": job.get("reference"),
        "reference_status": (job.get("reference") or {}).get("status"),
        "input_summary": job.get("input_summary"),
        "classification_counts": job.get("classification_counts"),
        "category_summary": job.get("category_summary"),
        "total_affected_frequency": job.get("total_affected_frequency"),
        "report_reference": job.get("report_reference"),
        "report_download_url": (
            f"/masterlist/discovery/{discovery_id}/download"
            if status_value == "completed" and discovery_id
            else None
        ),
    }
