"""Configurable, read-only reference loading for MasterList discovery (Task 8A.1).

Each category may be backed by its own approved reference workbook (for example
``MasterList_v3_CPUModel.xlsx``) or by a sheet inside the combined MasterList
workbook. Nothing here writes to a reference file, promotes an uploaded value,
or fabricates an entry: when no usable reference exists the category is reported
as missing so the pipeline can classify rows as ``NO_REFERENCE_DATA``.
"""

from __future__ import annotations

import json
import zipfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from .config import Settings
from .discovery_registry import (
    CATEGORY_REGISTRY_VERSION,
    OS_VERSION_MATCHING,
    CategorySpec,
    ReferenceSourceSpec,
    canonical_category,
    category_spec,
    implemented_categories,
    normalize_os_version,
    os_distribution_key,
    os_distribution_label,
    parse_os_value,
    registry_key,
)
from .masterlist_analyzer import normalize_value
from .synthetic_data.data_dictionary import (
    read_worksheet_names_from_bytes,
    read_worksheet_rows_from_bytes,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
APPROVAL_NOT_VERIFIED = "approval_not_verified"
REFERENCE_STATUS_AVAILABLE = "available"
REFERENCE_STATUS_PARTIAL = "partial"
REFERENCE_STATUS_MISSING = "missing"

_READ_ERRORS = (
    OSError,
    ValueError,
    RuntimeError,
    NotImplementedError,
    zipfile.BadZipFile,
    ElementTree.ParseError,
    KeyError,
    IndexError,
    zlib.error,
)


@dataclass(frozen=True)
class ReferenceIssue:
    code: str
    detail: str


@dataclass(frozen=True)
class ReferenceEntry:
    """One approved reference value plus the identity it belongs to."""

    value: str
    normalized: str
    identity: tuple[str, ...]
    metadata: dict[str, str]
    source_sheet: str
    source_file: str
    role: str = "value"


@dataclass
class CategoryReference:
    """Everything discovery needs for one category's reference data."""

    category: str
    status: str
    approval_status: str
    source_files: list[str] = field(default_factory=list)
    source_sheets: list[str] = field(default_factory=list)
    entries: list[ReferenceEntry] = field(default_factory=list)
    aliases: dict[str, str] = field(default_factory=dict)
    distributions: dict[str, str] = field(default_factory=dict)
    issues: list[ReferenceIssue] = field(default_factory=list)
    registry_version: str = CATEGORY_REGISTRY_VERSION

    @property
    def available(self) -> bool:
        return self.status in {REFERENCE_STATUS_AVAILABLE, REFERENCE_STATUS_PARTIAL}

    def metadata(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "approval_status": self.approval_status,
            "source_files": list(self.source_files),
            "source_sheets": list(self.source_sheets),
            "candidate_count": len({entry.value for entry in self.entries}),
            "alias_count": len(self.aliases),
            "issues": [
                {"code": issue.code, "detail": issue.detail}
                for issue in self.issues
            ],
        }


@dataclass(frozen=True)
class ReferenceBundle:
    """Per-category reference data for one discovery run."""

    categories: dict[str, CategoryReference]
    registry_version: str = CATEGORY_REGISTRY_VERSION
    manufacturer_aliases: dict[str, str] = field(default_factory=dict)

    def get(self, category: str | None) -> CategoryReference | None:
        if not category:
            return None
        return self.categories.get(category)

    def metadata(self, category: str | None) -> dict[str, Any]:
        reference = self.get(category)
        if reference is None:
            return {
                "status": REFERENCE_STATUS_MISSING,
                "approval_status": APPROVAL_NOT_VERIFIED,
                "source_files": [],
                "source_sheets": [],
                "candidate_count": 0,
                "alias_count": 0,
                "issues": [
                    {
                        "code": "unsupported_category",
                        "detail": f"Category {category!r} has no reference source.",
                    }
                ],
            }
        return reference.metadata()

    def manufacturer_key(self, value: str | None) -> str:
        key = registry_key(value)
        return self.manufacturer_aliases.get(key, key)


def resolve_reference_path(configured_path: str | Path) -> Path:
    path = Path(configured_path)
    return path if path.is_absolute() else PROJECT_ROOT / path


def _configured_paths(settings: Settings) -> dict[str, str]:
    """Read the optional ``MASTERLIST_REFERENCE_FILES`` category mapping."""

    raw = str(getattr(settings, "masterlist_reference_files", "") or "").strip()
    if not raw:
        return {}
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        return {}
    if not isinstance(payload, dict):
        return {}
    configured: dict[str, str] = {}
    for key, value in payload.items():
        category = canonical_category(str(key))
        if category is None or not isinstance(value, str) or not value.strip():
            continue
        configured[category] = value.strip()
    return configured


def manufacturer_alias_map(settings: Settings) -> dict[str, str]:
    """Read the optional approved manufacturer alias mapping."""

    raw = str(getattr(settings, "masterlist_manufacturer_aliases", "") or "").strip()
    if not raw:
        return {}
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        return {}
    if not isinstance(payload, dict):
        return {}
    aliases: dict[str, str] = {}
    for alias, canonical in payload.items():
        alias_key = registry_key(str(alias))
        canonical_key = registry_key(str(canonical))
        if alias_key and canonical_key and alias_key != canonical_key:
            aliases[alias_key] = canonical_key
    return aliases


class _WorkbookReader:
    """Small read-only cache so one workbook is parsed at most once per request."""

    def __init__(self) -> None:
        self._cache: dict[Path, tuple[list[str], bytes] | None] = {}

    def _load(self, path: Path) -> tuple[list[str], bytes] | None:
        if path in self._cache:
            return self._cache[path]
        loaded: tuple[list[str], bytes] | None = None
        try:
            data = path.read_bytes()
            loaded = (read_worksheet_names_from_bytes(data), data)
        except _READ_ERRORS:
            loaded = None
        self._cache[path] = loaded
        return loaded

    def sheet_names(self, path: Path) -> list[str]:
        loaded = self._load(path)
        return loaded[0] if loaded else []

    def rows(self, path: Path, sheet_name: str) -> list[list[str]]:
        loaded = self._load(path)
        if loaded is None:
            raise ValueError(f"Workbook {path.name!r} could not be read.")
        return read_worksheet_rows_from_bytes(
            loaded[1],
            sheet_name,
            strip_values=False,
        )


def _pick_sheet(
    available: list[str],
    wanted: tuple[str, ...],
    *,
    allow_single_sheet_fallback: bool,
) -> str | None:
    by_casefold = {name.strip().casefold(): name for name in available}
    for name in wanted:
        if name.casefold() in by_casefold:
            return by_casefold[name.casefold()]
    by_key = {registry_key(name): name for name in available if name.strip()}
    for name in wanted:
        candidate = by_key.get(registry_key(name))
        if candidate:
            return candidate
    if allow_single_sheet_fallback:
        populated = [name for name in available if name.strip()]
        if len(populated) == 1:
            return populated[0]
    return None


def _header_indexes(rows: list[list[str]]) -> dict[str, int]:
    if not rows:
        return {}
    indexes: dict[str, int] = {}
    for index, header in enumerate(rows[0]):
        key = registry_key(str(header))
        if key:
            indexes.setdefault(key, index)
    return indexes


def _column(indexes: dict[str, int], aliases: tuple[str, ...]) -> int | None:
    for alias in aliases:
        key = registry_key(alias)
        if key in indexes:
            return indexes[key]
    return None


def _cell(row: list[str], index: int | None) -> str:
    if index is None or index >= len(row):
        return ""
    return str(row[index]).strip()


def _role_metadata_labels(spec: CategorySpec) -> dict[str, str]:
    return {
        field.role: field.metadata_label
        for field in spec.context
        if field.metadata_label
    }


def _extract_entries(
    spec: CategorySpec,
    rows: list[list[str]],
    sheet_name: str,
    file_name: str,
) -> tuple[list[ReferenceEntry], list[ReferenceIssue], dict[str, str]]:
    source = spec.reference
    assert source is not None  # guarded by the caller
    indexes = _header_indexes(rows)
    value_column = _column(indexes, source.value_columns)
    distribution_column = _column(indexes, source.distribution_columns)
    version_column = _column(indexes, source.version_columns)
    if value_column is None and spec.matching_strategy == OS_VERSION_MATCHING:
        # OS workbooks may expose distribution and version in separate columns.
        value_column = distribution_column
    if value_column is None:
        return (
            [],
            [
                ReferenceIssue(
                    "missing_value_column",
                    f"Sheet {sheet_name!r} in {file_name!r} has no column matching "
                    f"{list(source.value_columns)}.",
                )
            ],
            {},
        )

    secondary_columns = [
        _column(indexes, aliases) for aliases in source.secondary_value_columns
    ]
    metadata_indexes = {
        label: _column(indexes, aliases)
        for label, aliases in source.metadata_columns
    }
    role_labels = _role_metadata_labels(spec)

    entries: list[ReferenceEntry] = []
    issues: list[ReferenceIssue] = []
    distributions: dict[str, str] = {}
    skipped_rows = 0

    for row in rows[1:]:
        if not any(str(cell).strip() for cell in row):
            continue
        value = _cell(row, value_column)
        if not value:
            skipped_rows += 1
            continue
        metadata = {
            label: _cell(row, index)
            for label, index in metadata_indexes.items()
            if _cell(row, index)
        }

        if spec.matching_strategy == OS_VERSION_MATCHING:
            distribution_text = _cell(row, distribution_column) or value
            version_text = _cell(row, version_column)
            distribution_text, parsed_version = parse_os_value(distribution_text)
            version = version_text or parsed_version
            if not distribution_text:
                skipped_rows += 1
                continue
            label = os_distribution_label(distribution_text)
            distribution_key = os_distribution_key(distribution_text)
            if not distribution_key:
                skipped_rows += 1
                continue
            distributions[distribution_key] = label
            canonical = f"{label} {version}".strip() if version else label
            entry_metadata = {"Distribution": label}
            if version:
                entry_metadata["Version"] = version
            entries.append(
                ReferenceEntry(
                    value=canonical,
                    normalized=normalize_value(canonical),
                    identity=(distribution_key, normalize_os_version(version)),
                    metadata=entry_metadata,
                    source_sheet=sheet_name,
                    source_file=file_name,
                )
            )
            continue

        identity = tuple(
            registry_key(metadata.get(role_labels.get(role, ""), ""))
            for role in spec.identity_roles
        )
        entries.append(
            ReferenceEntry(
                value=value,
                normalized=normalize_value(value),
                identity=identity,
                metadata=metadata,
                source_sheet=sheet_name,
                source_file=file_name,
            )
        )
        for column in secondary_columns:
            extra = _cell(row, column)
            if extra and normalize_value(extra) != normalize_value(value):
                entries.append(
                    ReferenceEntry(
                        value=extra,
                        normalized=normalize_value(extra),
                        identity=identity,
                        metadata=metadata,
                        source_sheet=sheet_name,
                        source_file=file_name,
                        role="full_model",
                    )
                )
        if spec.category == "ServerOEM":
            manufacturer = metadata.get("Manufacturer", "")
            if manufacturer:
                composite = f"{manufacturer} {value}".strip()
                entries.append(
                    ReferenceEntry(
                        value=composite,
                        normalized=normalize_value(composite),
                        identity=identity,
                        metadata=metadata,
                        source_sheet=sheet_name,
                        source_file=file_name,
                        role="composite",
                    )
                )

    if skipped_rows:
        issues.append(
            ReferenceIssue(
                "rows_without_value",
                f"{skipped_rows} row(s) in {sheet_name!r} were skipped because no "
                "usable value was present.",
            )
        )
    return entries, issues, distributions


def _load_aliases(
    reader: _WorkbookReader,
    path: Path,
    source: ReferenceSourceSpec,
    spec: CategorySpec,
) -> dict[str, str]:
    if not source.alias_sheet_names:
        return {}
    sheet = _pick_sheet(
        reader.sheet_names(path),
        source.alias_sheet_names,
        allow_single_sheet_fallback=False,
    )
    if sheet is None:
        return {}
    try:
        rows = reader.rows(path, sheet)
    except _READ_ERRORS:
        return {}
    indexes = _header_indexes(rows)
    alias_column = _column(indexes, ("alias", "aliases", "input", "variant"))
    original_column = _column(indexes, ("original", "canonical", "value", "masterlist"))
    if alias_column is None or original_column is None:
        return {}
    aliases: dict[str, str] = {}
    for row in rows[1:]:
        alias = _cell(row, alias_column)
        canonical = _cell(row, original_column)
        if alias and canonical:
            aliases[normalize_value(alias)] = canonical
    return aliases


def _load_category(
    spec: CategorySpec,
    candidates: list[tuple[Path, bool]],
    reader: _WorkbookReader,
) -> CategoryReference:
    assert spec.reference is not None  # guarded by the caller
    issues: list[ReferenceIssue] = []
    tried: list[str] = []
    for path, allow_fallback in candidates:
        tried.append(path.name)
        if not path.is_file():
            continue
        sheet = _pick_sheet(
            reader.sheet_names(path),
            spec.reference.sheet_names,
            allow_single_sheet_fallback=allow_fallback,
        )
        if sheet is None:
            issues.append(
                ReferenceIssue(
                    "missing_sheet",
                    f"{path.name!r} has no sheet matching "
                    f"{list(spec.reference.sheet_names)}.",
                )
            )
            continue
        try:
            rows = reader.rows(path, sheet)
        except _READ_ERRORS:
            issues.append(
                ReferenceIssue(
                    "unreadable_workbook",
                    f"{path.name!r} could not be read as an XLSX workbook.",
                )
            )
            continue
        entries, extraction_issues, distributions = _extract_entries(
            spec, rows, sheet, path.name
        )
        issues.extend(extraction_issues)
        if not entries:
            issues.append(
                ReferenceIssue(
                    "no_reference_values",
                    f"Sheet {sheet!r} in {path.name!r} contained no usable values.",
                )
            )
            continue
        aliases = _load_aliases(reader, path, spec.reference, spec)
        deduplicated: dict[tuple[str, tuple[str, ...]], ReferenceEntry] = {}
        for entry in entries:
            deduplicated.setdefault((entry.value, entry.identity), entry)
        status = (
            REFERENCE_STATUS_AVAILABLE
            if not extraction_issues
            else REFERENCE_STATUS_PARTIAL
        )
        return CategoryReference(
            category=spec.category,
            status=status,
            approval_status=spec.reference.approval_status,
            source_files=[path.name],
            source_sheets=[sheet],
            entries=list(deduplicated.values()),
            aliases=aliases,
            distributions=distributions,
            issues=issues,
        )

    return CategoryReference(
        category=spec.category,
        status=REFERENCE_STATUS_MISSING,
        approval_status=APPROVAL_NOT_VERIFIED,
        source_files=tried,
        source_sheets=[],
        entries=[],
        aliases={},
        distributions={},
        issues=issues
        or [
            ReferenceIssue(
                "reference_file_missing",
                f"No reference workbook for {spec.category} was found; expected "
                f"{spec.reference.default_path} or a combined MasterList sheet.",
            )
        ],
    )


def load_reference_bundle(
    settings: Settings,
    *,
    reader: _WorkbookReader | None = None,
) -> ReferenceBundle:
    """Load every implemented category's reference, never raising for absence."""

    reader = reader or _WorkbookReader()
    configured = _configured_paths(settings)
    combined = resolve_reference_path(settings.masterlist_path)
    categories: dict[str, CategoryReference] = {}
    for category in implemented_categories():
        spec = category_spec(category)
        if spec is None or spec.reference is None:
            continue
        candidates: list[tuple[Path, bool]] = []
        if category in configured:
            candidates.append((resolve_reference_path(configured[category]), True))
        candidates.append((combined, False))
        candidates.append((resolve_reference_path(spec.reference.default_path), True))
        seen: set[Path] = set()
        unique: list[tuple[Path, bool]] = []
        for path, allow_fallback in candidates:
            if path in seen:
                continue
            seen.add(path)
            unique.append((path, allow_fallback))
        categories[category] = _load_category(spec, unique, reader)
    return ReferenceBundle(
        categories=categories,
        registry_version=CATEGORY_REGISTRY_VERSION,
        manufacturer_aliases=manufacturer_alias_map(settings),
    )
