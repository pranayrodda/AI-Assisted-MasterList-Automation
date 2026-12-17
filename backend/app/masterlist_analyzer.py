"""Read-only allowlisted value-frequency and MasterList gap analysis."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .hygiene.masterlist import (
    MasterListReference,
    load_masterlist,
    normalize_reference_key,
)


SYNTHETIC_DATABASE = "compute_benchmark_dw_synthetic"
PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Only configured descriptive fields are exposed; dynamic metrics and arbitrary
# user-supplied MongoDB paths are deliberately excluded.
FIELD_REFERENCE_KEYS: dict[tuple[str, str], str] = {
    ("benchmark_executions", "benchmark_name"): "benchmark_names",
    ("benchmark_executions", "benchmark_category"): "benchmark_categories",
    (
        "benchmark_executions",
        "sut_instance_metadata.instance_type",
    ): "instance_types",
    ("benchmark_executions", "sut_instance_metadata.sut_type"): "sut_types",
    (
        "benchmark_executions",
        "sut_instance_metadata.cloud_provider",
    ): "cloud_providers",
    (
        "platform_profiles",
        "platform_profile.Summary.Server.CPUModel",
    ): "cpu_models",
    (
        "platform_profiles",
        "platform_profile.Summary.Server.Manufacturer",
    ): "server_manufacturers",
    (
        "platform_profiles",
        "platform_profile.Summary.Server.Model",
    ): "server_models",
    (
        "platform_profiles",
        "platform_profile.Summary.BIOS.PowerProfile",
    ): "bios_enums:PowerProfile",
    (
        "platform_profiles",
        "platform_profile.Summary.BIOS.CorePerformanceBoost",
    ): "bios_enums:CorePerformanceBoost",
    (
        "platform_profiles",
        "platform_profile.Chassis.Manufacturer",
    ): "server_manufacturers",
    (
        "platform_profiles",
        "platform_profile.Chassis.Systems.Processor.Model",
    ): "cpu_models",
    (
        "platform_profiles",
        "platform_profile.Chassis.Systems.Processor.Manufacturer",
    ): "processor_vendors",
    (
        "platform_profiles",
        "platform_profile.Chassis.Systems.Processor.Characteristics.CPUFamily",
    ): "processor_families",
    (
        "processor_catalog",
        "vendor",
    ): "processor_vendors",
}


@dataclass(frozen=True)
class ReferenceIndex:
    exact_values: frozenset[str]
    normalized_values: dict[str, frozenset[str]]
    aliases: dict[str, frozenset[str]]


def normalize_value(value: str) -> str:
    """Normalize case, spacing, and safe separator variants deterministically."""
    normalized = unicodedata.normalize("NFKC", value).casefold()
    normalized = normalized.translate(
        str.maketrans(
            {
                "\u2010": "-",
                "\u2011": "-",
                "\u2012": "-",
                "\u2013": "-",
                "\u2014": "-",
                "\u2212": "-",
            }
        )
    )
    normalized = re.sub(r"[\s_-]+", " ", normalized)
    return normalized.strip()


def _reference_index(
    values: Iterable[str],
    aliases: dict[str, set[str]] | None = None,
) -> ReferenceIndex:
    exact_values = frozenset(value.strip() for value in values if value.strip())
    normalized: dict[str, set[str]] = {}
    for value in exact_values:
        normalized.setdefault(normalize_value(value), set()).add(value)
    alias_targets = aliases or {}
    return ReferenceIndex(
        exact_values=exact_values,
        normalized_values={
            key: frozenset(candidates) for key, candidates in normalized.items()
        },
        aliases={
            key: frozenset(candidates)
            for key, candidates in alias_targets.items()
        },
    )


def _lookup_values(lookup: dict[str, set[str]]) -> set[str]:
    return {
        candidate
        for candidates in lookup.values()
        for candidate in candidates
        if candidate.strip()
    }


def _reference_index_for(
    reference: MasterListReference,
    selector: str,
) -> ReferenceIndex | None:
    if selector.startswith("bios_enums:"):
        field_key = normalize_reference_key(selector.split(":", 1)[1])
        entry = reference.bios_enums.get(field_key)
        values = _lookup_values(entry[1]) if entry else set()
        return _reference_index(values) if values else None

    lookup = getattr(reference, selector)
    if selector == "benchmark_categories":
        values = _lookup_values(lookup)
        return _reference_index(values) if values else None

    alias_targets: dict[str, set[str]] = {}
    if selector == "instance_types":
        for alias_key, candidates in reference.instance_type_aliases.items():
            alias_targets.setdefault(alias_key, set()).update(candidates)
        for alias_key, candidates in reference.instance_type_alias_issues.items():
            alias_targets.setdefault(alias_key, set()).update(candidates)
    values = _lookup_values(lookup)
    if not values and not alias_targets:
        return None
    return _reference_index(values, alias_targets)


def _extract_path_values(document: dict[str, Any], field_path: str) -> list[Any]:
    parts = field_path.split(".")
    values: list[Any] = []

    def visit(current: Any, index: int) -> None:
        if isinstance(current, list):
            for item in current:
                visit(item, index)
            return
        if index == len(parts):
            values.append(current)
            return
        if isinstance(current, dict) and parts[index] in current:
            visit(current[parts[index]], index + 1)

    visit(document, 0)
    return values


def _classify(
    value: str,
    reference: ReferenceIndex | None,
) -> tuple[str, str | None]:
    normalized = normalize_value(value)
    if reference is None:
        return "PENDING", None
    if value in reference.exact_values:
        return "EXACT_MATCH", value

    candidates = set(reference.normalized_values.get(normalized, ()))
    candidates.update(
        reference.aliases.get(normalize_reference_key(value), ())
    )
    if len(candidates) > 1:
        return "AMBIGUOUS", None
    if candidates:
        return "NORMALIZED_MATCH", next(iter(candidates))
    return "UNMATCHED", None


def generate_gap_report(
    database: Any,
    collection_name: str,
    field_path: str,
    limit: int = 100,
    masterlist_path: Path | None = None,
) -> dict[str, Any]:
    selector = FIELD_REFERENCE_KEYS.get((collection_name, field_path))
    if selector is None:
        raise ValueError(
            f"Field path {field_path!r} is not allowed for {collection_name!r}."
        )

    path = masterlist_path or (
        PROJECT_ROOT / "sample_data" / "MasterList_v3.xlsx"
    )
    path = path if path.is_absolute() else PROJECT_ROOT / path
    reference = load_masterlist(path) if path.is_file() else None
    reference_index = (
        _reference_index_for(reference, selector) if reference is not None else None
    )

    frequencies: Counter[Any] = Counter()
    missing_count = 0
    null_count = 0
    ignored_value_count = 0
    document_count = 0

    for document in database[collection_name].find(
        {},
        {field_path: 1},
    ):
        document_count += 1
        values = _extract_path_values(document, field_path)
        if not values:
            missing_count += 1
            continue
        for value in values:
            if value is None:
                null_count += 1
            elif isinstance(value, (str, int, float, bool)):
                frequencies[value] += 1
            else:
                ignored_value_count += 1

    rows = []
    for original_value, frequency in frequencies.items():
        string_value = (
            original_value
            if isinstance(original_value, str)
            else str(original_value)
        )
        match_status, matched_reference = _classify(
            string_value,
            reference_index,
        )
        rows.append(
            {
                "original_value": original_value,
                "normalized_value": normalize_value(string_value),
                "frequency": frequency,
                "match_status": match_status,
                "matched_reference": matched_reference,
            }
        )

    rows.sort(
        key=lambda row: (
            -row["frequency"],
            row["match_status"],
            str(row["original_value"]).casefold(),
        )
    )
    return {
        "database": SYNTHETIC_DATABASE,
        "collection": collection_name,
        "field_path": field_path,
        "reference_status": "available" if reference is not None else "pending",
        "field_reference_status": (
            "available" if reference_index is not None else "pending"
        ),
        "reference_source": (
            "configured_masterlist_workbook" if reference is not None else None
        ),
        "reference_approval_status": (
            "not_recorded_in_workbook" if reference is not None else "pending"
        ),
        "document_count": document_count,
        "distinct_value_count": len(rows),
        "missing_count": missing_count,
        "null_count": null_count,
        "ignored_value_count": ignored_value_count,
        "limit": limit,
        "values": rows[:limit],
    }
