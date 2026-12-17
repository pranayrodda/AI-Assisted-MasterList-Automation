"""Read-only fuzzy suggestions from configured MasterList workbook values."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from rapidfuzz import fuzz

from .hygiene.masterlist import MasterListReference, load_masterlist
from .masterlist_analyzer import (
    FIELD_REFERENCE_KEYS,
    _extract_path_values,
    generate_gap_report,
    normalize_value,
)


MIN_SIMILARITY = 75.0
MAX_CANDIDATES = 3
SOURCE_SHEETS = {
    "benchmark_names": "Benchmark",
    "benchmark_categories": "Benchmark",
    "instance_types": "instanceType",
    "cloud_providers": "instanceType",
    "sut_types": "sutType",
    "cpu_models": "CPUModel",
    "processor_families": "CPUModel",
    "processor_vendors": "CPUModel",
    "server_manufacturers": "ServerOEM",
    "server_models": "ServerOEM",
}

_METADATA_CONTEXTS: dict[
    tuple[str, str],
    tuple[str, str, dict[str, tuple[str, ...]]],
] = {
    (
        "benchmark_executions",
        "sut_instance_metadata.instance_type",
    ): (
        "sut_instance_metadata",
        "instance_type",
        {
            "Instance provider": ("cloud_provider",),
            "Instance family": ("family", "instance_family"),
            "CPU manufacturer": ("CPUManufacturer", "cpu_manufacturer"),
            "CPU family": ("CPUFamily", "cpu_family"),
            "Core count": ("No.ofCores", "core_count"),
        },
    ),
    (
        "platform_profiles",
        "platform_profile.Chassis.Systems.Processor.Model",
    ): (
        "platform_profile.Chassis.Systems.Processor",
        "Model",
        {
            "CPU manufacturer": ("Manufacturer",),
            "CPU family": ("Characteristics.CPUFamily",),
            "Core count": ("TotalCores",),
        },
    ),
}

_IDENTIFIER_RE = re.compile(
    r"[a-z]+\d+(?:\.\d+)*(?:[a-z]+)?|\d{3,}\s*[a-z]?"
    r"|\d+(?:xlarge|large|medium|small)",
    re.IGNORECASE,
)
_STATE_RE = re.compile(r"\b(enabled|disabled)\b", re.IGNORECASE)


@dataclass(frozen=True)
class CandidateValue:
    value: str
    source_sheet: str
    metadata: dict[str, str]


def _clean_metadata(record: dict[str, str], mapping: dict[str, str]) -> dict[str, str]:
    return {
        label: record.get(column, "").strip()
        for label, column in mapping.items()
        if record.get(column, "").strip()
    }


def _candidate_values(
    reference: MasterListReference,
    selector: str,
) -> list[CandidateValue]:
    candidates: list[CandidateValue] = []

    def add(
        value: str,
        sheet: str,
        metadata: dict[str, str] | None = None,
    ) -> None:
        value = value.strip()
        if value:
            candidates.append(CandidateValue(value, sheet, metadata or {}))

    if selector == "benchmark_names":
        for row in reference.benchmark_records:
            add(row["benchmarkType"], "Benchmark")
    elif selector == "benchmark_categories":
        for row in reference.benchmark_records:
            add(row["benchmarkCategory"], "Benchmark")
    elif selector == "instance_types":
        metadata_columns = {
            "Instance provider": "CloudProvider",
            "Instance family": "Family",
            "CPU manufacturer": "CPUManufacturer",
            "CPU family": "Family",
            "Core count": "No.ofCores",
        }
        for row in reference.instance_type_records:
            add(
                row["instanceType"],
                "instanceType",
                _clean_metadata(row, metadata_columns),
            )
    elif selector == "cpu_models":
        metadata_columns = {
            "CPU manufacturer": "CPUManufacturer",
            "CPU family": "Family",
            "Core count": "No.ofCores",
        }
        for row in reference.cpu_model_records:
            metadata = _clean_metadata(row, metadata_columns)
            add(row["CPUModel"], "CPUModel", metadata)
            add(row["Model"], "CPUModel", metadata)
    elif selector == "processor_families":
        for row in reference.cpu_model_records:
            add(row["Family"], "CPUModel")
    elif selector == "processor_vendors":
        for row in reference.cpu_model_records:
            add(row["CPUManufacturer"], "CPUModel")
    elif selector == "server_manufacturers":
        for row in reference.server_oem_records:
            add(row["Manufacturer"], "ServerOEM")
    elif selector == "server_models":
        for row in reference.server_oem_records:
            add(row["Model"], "ServerOEM")
    elif selector.startswith("bios_enums:"):
        field_key = selector.split(":", 1)[1]
        enum = reference.bios_enums.get(
            "".join(character for character in field_key.casefold() if character.isalnum())
        )
        if enum:
            for value in _lookup_values(enum[1]):
                add(value, "ENUMs")
    elif selector in {"cloud_providers", "sut_types"}:
        # Candidate values come from the same reference workbook sheets as the
        # parser's canonical lookup tables.
        lookup = getattr(reference, selector)
        sheet = SOURCE_SHEETS[selector]
        for value in _lookup_values(lookup):
            add(value, sheet)
    return _merge_duplicate_candidates(candidates)


def _lookup_values(lookup: dict[str, set[str]]) -> set[str]:
    return {
        candidate
        for candidates in lookup.values()
        for candidate in candidates
        if candidate.strip()
    }


def _merge_duplicate_candidates(
    candidates: Iterable[CandidateValue],
) -> list[CandidateValue]:
    merged: dict[tuple[str, str], dict[str, set[str]]] = {}
    for candidate in candidates:
        metadata = merged.setdefault(
            (candidate.source_sheet, candidate.value),
            defaultdict(set),
        )
        for field, value in candidate.metadata.items():
            metadata[field].add(value)
    return [
        CandidateValue(
            value=value,
            source_sheet=sheet,
            metadata={
                field: " | ".join(sorted(values))
                for field, values in metadata.items()
            },
        )
        for (sheet, value), metadata in merged.items()
    ]


def _protected_identifiers(value: str) -> tuple[set[str], set[str]]:
    normalized = normalize_value(value)
    identifiers = {
        match.group(0).replace(" ", "").casefold()
        for match in _IDENTIFIER_RE.finditer(normalized)
    }
    states = {match.group(1).casefold() for match in _STATE_RE.finditer(normalized)}
    return identifiers, states


def _identifiers_compatible(query: str, candidate: str) -> bool:
    query_ids, query_states = _protected_identifiers(query)
    candidate_ids, candidate_states = _protected_identifiers(candidate)
    if query_ids and query_ids != candidate_ids:
        return False
    if query_states and query_states != candidate_states:
        return False
    return True


def _metadata_conflicts(
    candidate: CandidateValue,
    observed: dict[str, set[str]],
) -> list[dict[str, Any]]:
    conflicts: list[dict[str, Any]] = []
    for field, observed_values in observed.items():
        candidate_value = candidate.metadata.get(field)
        if not candidate_value:
            continue
        reference_values = {
            value.strip()
            for value in candidate_value.split(" | ")
            if value.strip()
        }
        normalized_reference = {normalize_value(value) for value in reference_values}
        normalized_observed = {normalize_value(value) for value in observed_values}
        if normalized_observed and not normalized_observed.issubset(
            normalized_reference
        ):
            conflicts.append(
                {
                    "field": field,
                    "observed_values": sorted(observed_values),
                    "candidate_values": sorted(reference_values),
                }
            )
    return conflicts


def rank_candidates(
    original_value: str,
    candidates: Iterable[CandidateValue],
    observed_metadata: dict[str, set[str]] | None = None,
    top_n: int = MAX_CANDIDATES,
) -> list[dict[str, Any]]:
    observed_metadata = observed_metadata or {}
    ranked: list[dict[str, Any]] = []
    for candidate in candidates:
        if not _identifiers_compatible(original_value, candidate.value):
            continue
        similarity = float(
            fuzz.ratio(
                normalize_value(original_value),
                normalize_value(candidate.value),
            )
        )
        if similarity < MIN_SIMILARITY:
            continue
        conflicts = _metadata_conflicts(candidate, observed_metadata)
        ranking_score = max(0.0, similarity - 18.0 * len(conflicts))
        checks_available = any(
            field in observed_metadata and field in candidate.metadata
            for field in observed_metadata
        )
        if conflicts:
            explanation = (
                "Fuzzy similarity is only a lead. Metadata conflicts were found; "
                "ranking was reduced and manual verification is required."
            )
        elif checks_available:
            explanation = (
                "Fuzzy similarity is only a lead. Available metadata agrees, "
                "but the candidate is not confirmed; manual verification is required."
            )
        else:
            explanation = (
                "Fuzzy similarity is only a lead; metadata was unavailable or "
                "incomplete, so manual verification is required."
            )
        ranked.append(
            {
                "candidate_reference_value": candidate.value,
                "similarity_score": round(similarity, 2),
                "ranking_score": round(ranking_score, 2),
                "match_explanation": explanation,
                "source_sheet": candidate.source_sheet,
                "metadata_status": (
                    "conflict"
                    if conflicts
                    else "consistent"
                    if checks_available
                    else "unavailable"
                ),
                "metadata_mismatches": conflicts,
            }
        )
    ranked.sort(
        key=lambda item: (
            -item["ranking_score"],
            -item["similarity_score"],
            item["candidate_reference_value"].casefold(),
        )
    )
    return ranked[:top_n]


def _metadata_projection(
    collection_name: str,
    field_path: str,
) -> tuple[str, str, dict[str, tuple[str, ...]]] | None:
    return _METADATA_CONTEXTS.get((collection_name, field_path))


def _child_value(record: dict[str, Any], path: str) -> Any:
    current: Any = record
    for part in path.split("."):
        if not isinstance(current, dict):
            return None
        current = current.get(part)
    return current


def _collect_observed_metadata(
    database: Any,
    collection_name: str,
    field_path: str,
    requested_values: set[str],
) -> dict[str, dict[str, set[str]]]:
    context = _metadata_projection(collection_name, field_path)
    if context is None or not requested_values:
        return {}
    parent_path, value_key, metadata_paths = context
    projection = {field_path: 1}
    for metadata_path in metadata_paths.values():
        for path in metadata_path:
            prefix = f"{parent_path}.{path}"
            projection[prefix] = 1

    results: dict[str, dict[str, set[str]]] = defaultdict(
        lambda: defaultdict(set)
    )
    for document in database[collection_name].find({}, projection):
        parents = _extract_path_values(document, parent_path)
        for parent in parents:
            if not isinstance(parent, dict):
                continue
            raw_value = parent.get(value_key)
            if not isinstance(raw_value, str) or raw_value not in requested_values:
                continue
            for label, paths in metadata_paths.items():
                for path in paths:
                    value = _child_value(parent, path)
                    if value is not None and str(value).strip():
                        results[raw_value][label].add(str(value).strip())
    return {
        raw_value: {
            label: values for label, values in dimensions.items()
        }
        for raw_value, dimensions in results.items()
    }


def generate_suggestion_report(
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
        Path(__file__).resolve().parents[2]
        / "sample_data"
        / "MasterList_v3.xlsx"
    )
    path = path if path.is_absolute() else Path(__file__).resolve().parents[2] / path
    gap_report = generate_gap_report(
        database,
        collection_name,
        field_path,
        1000,
        masterlist_path=path,
    )
    if (
        gap_report["reference_status"] != "available"
        or gap_report["field_reference_status"] != "available"
        or not path.is_file()
    ):
        return {
            "collection": collection_name,
            "field_path": field_path,
            "reference_status": "pending",
            "reference_approval_status": "pending",
            "suggestion_status": "REFERENCE_DATA_UNAVAILABLE",
            "limit": limit,
            "processed_value_count": 0,
            "values": [],
        }

    reference = load_masterlist(path)
    candidates = _candidate_values(reference, selector)
    eligible_values = [
        row
        for row in gap_report["values"]
        if row["match_status"] in {"UNMATCHED", "AMBIGUOUS"}
    ][:limit]
    if not eligible_values:
        return {
            "collection": collection_name,
            "field_path": field_path,
            "reference_status": gap_report["reference_status"],
            "reference_approval_status": gap_report["reference_approval_status"],
            "suggestion_status": "NO_UNMATCHED_VALUES",
            "limit": limit,
            "processed_value_count": 0,
            "values": [],
        }

    requested_values = {
        str(row["original_value"]) for row in eligible_values
    }
    observed_metadata = _collect_observed_metadata(
        database,
        collection_name,
        field_path,
        requested_values,
    )
    source_workbook = path.name
    output_values: list[dict[str, Any]] = []
    for row in eligible_values:
        original_value = str(row["original_value"])
        ranked = rank_candidates(
            original_value,
            candidates,
            observed_metadata.get(original_value),
        )
        for candidate in ranked:
            candidate["original_value"] = row["original_value"]
            candidate["source_workbook"] = source_workbook
            candidate["reference_approval_status"] = (
                gap_report["reference_approval_status"]
            )
        output_values.append(
            {
                "original_value": row["original_value"],
                "frequency": row["frequency"],
                "match_status": row["match_status"],
                "suggestion_status": (
                    "SUGGESTED" if ranked else "NO_SUITABLE_CANDIDATE"
                ),
                "candidates": ranked,
            }
        )
    return {
        "collection": collection_name,
        "field_path": field_path,
        "reference_status": gap_report["reference_status"],
        "reference_approval_status": gap_report["reference_approval_status"],
        "suggestion_status": "COMPLETE",
        "limit": limit,
        "processed_value_count": len(output_values),
        "values": output_values,
    }
