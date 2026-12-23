"""Deterministic, category-aware MasterList matching for discovery (Task 8A.1).

Strategies are selected by the category registry, never by ad-hoc conditionals
in the request pipeline. Every strategy follows the same order:

1. identity filter (composite identity is enforced before anything else),
2. exact raw-value match,
3. deterministic normalized match,
4. approved alias match, when approved alias data exists,
5. RapidFuzz candidate suggestion (provisional only),
6. provisional new entry or an explicit unresolved outcome.

Identifier-sensitive differences (CPU SKU suffixes, instance generations and
sizes, server model numbers, OS versions) are never treated as equivalent.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable

from rapidfuzz import fuzz

from .discovery_reference import CategoryReference, ReferenceBundle, ReferenceEntry
from .discovery_registry import (
    CLOUD_INSTANCE_MATCHING,
    CPU_MODEL_MATCHING,
    OEM_SERVER_MATCHING,
    OS_VERSION_MATCHING,
    CategorySpec,
    normalize_os_version,
    os_distribution_is_known,
    os_distribution_key,
    parse_os_value,
    registry_key,
    resolve_context,
)
from .discovery_rules import (
    EXACT_MATCH,
    NORMALIZED_MATCH,
    NO_REFERENCE_DATA,
    POSSIBLE_ALIAS,
    POSSIBLE_NEW_ENTRY,
    UNRESOLVED,
)
from .masterlist_analyzer import normalize_value
from .masterlist_suggestions import (
    MAX_CANDIDATES,
    MIN_SIMILARITY,
    CandidateValue,
    _identifiers_compatible,
    rank_candidates,
)

_DIGIT_CHUNK_SPLIT = re.compile(r"[^0-9a-z]+")


@dataclass
class MatchOutcome:
    """Neutral outcome produced by a strategy and rendered into a result row."""

    classification: str
    reason: str
    suggested: str | None = None
    top_candidates: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[dict[str, Any]] = field(default_factory=list)
    reference_sheet: str | None = None
    reference_source: str | None = None
    identity_ambiguous: bool = False
    requires_official_research: bool | None = None
    requires_sme_review: bool | None = None


def _similarity(left: str, right: str) -> float:
    return round(
        float(fuzz.ratio(normalize_value(left), normalize_value(right))),
        2,
    )


def _candidate_row(
    value: str,
    entry: ReferenceEntry | None,
    explanation: str,
    score: float = 100.0,
) -> dict[str, Any]:
    return {
        "candidate_reference_value": value,
        "similarity_score": round(score, 2),
        "ranking_score": round(score, 2),
        "match_explanation": explanation,
        "source_sheet": entry.source_sheet if entry else None,
        "source_workbook": entry.source_file if entry else None,
        "metadata_status": "unavailable",
        "metadata_mismatches": [],
    }


def _warning_row(
    value: str,
    score: float,
    reason: str,
    entry: ReferenceEntry | None,
) -> dict[str, Any]:
    return {
        "candidate": value,
        "similarity_score": round(score, 2),
        "reason": reason,
        "source_sheet": entry.source_sheet if entry else None,
        "source_workbook": entry.source_file if entry else None,
    }


def _digit_chunks(value: str) -> tuple[str, ...]:
    """Identifier-bearing chunks, so generations and sizes cannot be conflated."""

    chunks = _DIGIT_CHUNK_SPLIT.split(normalize_value(value))
    return tuple(
        sorted(chunk for chunk in chunks if any(char.isdigit() for char in chunk))
    )


def identifiers_compatible(spec: CategorySpec, query: str, candidate: str) -> bool:
    """Category-aware identifier protection."""

    if spec.identifier_protection == "exact_version":
        return normalize_value(query) == normalize_value(candidate)
    if _digit_chunks(query) != _digit_chunks(candidate):
        return False
    return _identifiers_compatible(query, candidate)


def _identity_role_label(spec: CategorySpec, role: str) -> str:
    for field_spec in spec.context:
        if field_spec.role == role:
            return field_spec.label
    return role


def _identity_matches(
    bundle: ReferenceBundle,
    role: str,
    observed: str,
    reference_key: str,
) -> bool:
    if role == "manufacturer":
        return bundle.manufacturer_key(observed) == reference_key
    return registry_key(observed) == reference_key


def _partition_entries(
    spec: CategorySpec,
    bundle: ReferenceBundle,
    reference: CategoryReference,
    roles: dict[str, str],
) -> tuple[list[ReferenceEntry], list[ReferenceEntry]]:
    """Split reference entries into identity-compatible and identity-conflicting."""

    compatible: list[ReferenceEntry] = []
    conflicting: list[ReferenceEntry] = []
    for entry in reference.entries:
        matches = True
        for index, role in enumerate(spec.identity_roles):
            observed = roles.get(role)
            if not observed:
                continue
            reference_key = entry.identity[index] if index < len(entry.identity) else ""
            if not reference_key:
                continue
            if not _identity_matches(bundle, role, observed, reference_key):
                matches = False
                break
        (compatible if matches else conflicting).append(entry)
    return compatible, conflicting


def _observed_metadata(
    spec: CategorySpec,
    roles: dict[str, str],
) -> dict[str, set[str]]:
    observed: dict[str, set[str]] = {}
    for field_spec in spec.context:
        value = roles.get(field_spec.role)
        if value and field_spec.metadata_label:
            observed.setdefault(field_spec.metadata_label, set()).add(value)
    return observed


def _identifier_warnings(
    spec: CategorySpec,
    reference: CategoryReference,
    value: str,
    compatible_entries: list[ReferenceEntry],
    conflicting_entries: list[ReferenceEntry],
) -> list[dict[str, Any]]:
    flagged = {id(entry) for entry in conflicting_entries}
    warnings: list[dict[str, Any]] = []
    for entry in reference.entries:
        similarity = _similarity(value, entry.value)
        if similarity < MIN_SIMILARITY:
            continue
        if id(entry) in flagged:
            reason = (
                "The value exists under a different composite identity; "
                "identities are never merged automatically."
            )
        elif identifiers_compatible(spec, value, entry.value):
            continue
        else:
            reason = (
                "Distinct model/version identifier; excluded from equivalence "
                "suggestions."
            )
        warnings.append(_warning_row(entry.value, similarity, reason, entry))
    warnings.sort(
        key=lambda warning: (
            -warning["similarity_score"],
            warning["candidate"].casefold(),
        )
    )
    return warnings[:MAX_CANDIDATES]


def _deterministic(
    spec: CategorySpec,
    classification: str,
    entry: ReferenceEntry,
    reason: str,
    missing_required: list[str],
) -> MatchOutcome:
    ambiguous = bool(missing_required)
    if ambiguous:
        labels = ", ".join(
            _identity_role_label(spec, role) for role in missing_required
        )
        reason = (
            f"{reason} Identity context is incomplete (missing {labels}); the "
            "composite identity must be confirmed before approval."
        )
    return MatchOutcome(
        classification=classification,
        reason=reason,
        suggested=entry.value,
        top_candidates=[
            _candidate_row(
                entry.value,
                entry,
                "Deterministic reference match; no fuzzy similarity involved.",
            )
        ],
        reference_sheet=entry.source_sheet,
        reference_source=entry.source_file,
        identity_ambiguous=ambiguous,
        requires_sme_review=True if ambiguous else None,
    )


def _identity_conflict(
    spec: CategorySpec,
    conflicting_entries: list[ReferenceEntry],
    value: str,
) -> MatchOutcome:
    role = spec.identity_roles[0] if spec.identity_roles else "identity"
    label = _identity_role_label(spec, role)
    return MatchOutcome(
        classification=UNRESOLVED,
        reason=(
            f"The value matches reference entries under a different {label}. "
            f"Reference entries are never merged across {label} values, so a "
            "human must resolve the composite identity."
        ),
        top_candidates=[
            _candidate_row(
                entry.value,
                entry,
                f"Same value under a different {label}.",
            )
            for entry in conflicting_entries[:MAX_CANDIDATES]
        ],
        warnings=[
            _warning_row(
                entry.value,
                _similarity(value, entry.value),
                f"{label} conflict; the value is not treated as a match.",
                entry,
            )
            for entry in conflicting_entries[:MAX_CANDIDATES]
        ],
        identity_ambiguous=True,
    )


def _match_values(
    spec: CategorySpec,
    bundle: ReferenceBundle,
    reference: CategoryReference,
    roles: dict[str, str],
    value: str,
) -> MatchOutcome:
    """Exact -> normalized -> approved alias -> fuzzy -> provisional new entry."""

    compatible, conflicting = _partition_entries(spec, bundle, reference, roles)
    normalized = normalize_value(value)
    missing_required = [
        role for role in spec.required_context if not roles.get(role)
    ]

    exact = [entry for entry in compatible if entry.value == value]
    if exact:
        if len({entry.identity for entry in exact}) > 1 and missing_required:
            return MatchOutcome(
                classification=UNRESOLVED,
                reason=(
                    "The value exists under several composite identities and the "
                    "discriminating context is missing; a human must pick the "
                    "correct identity."
                ),
                top_candidates=[
                    _candidate_row(
                        entry.value,
                        entry,
                        "Same value under several composite identities.",
                    )
                    for entry in exact[:MAX_CANDIDATES]
                ],
                identity_ambiguous=True,
            )
        return _deterministic(
            spec,
            EXACT_MATCH,
            exact[0],
            "Raw value exactly matches a configured MasterList reference.",
            missing_required,
        )

    conflicted_exact = [entry for entry in conflicting if entry.value == value]
    if conflicted_exact:
        return _identity_conflict(spec, conflicted_exact, value)

    normalized_matches: dict[str, ReferenceEntry] = {}
    for entry in compatible:
        if entry.normalized != normalized:
            continue
        if not identifiers_compatible(spec, value, entry.value):
            continue
        normalized_matches.setdefault(entry.value, entry)
    if len(normalized_matches) == 1:
        entry = next(iter(normalized_matches.values()))
        return _deterministic(
            spec,
            NORMALIZED_MATCH,
            entry,
            "Deterministic normalization produces a single unambiguous reference match.",
            missing_required,
        )
    if len(normalized_matches) > 1:
        return MatchOutcome(
            classification=UNRESOLVED,
            reason=(
                "Multiple reference values share the same normalized form; a "
                "human must disambiguate the canonical value."
            ),
            top_candidates=[
                _candidate_row(
                    entry.value,
                    entry,
                    "Conflicting normalization match in the configured MasterList.",
                )
                for entry in sorted(normalized_matches.values(), key=lambda item: item.value)
            ],
            identity_ambiguous=True,
        )

    conflicted_normalized = [
        entry
        for entry in conflicting
        if entry.normalized == normalized
        and identifiers_compatible(spec, value, entry.value)
    ]
    if conflicted_normalized:
        return _identity_conflict(spec, conflicted_normalized, value)

    alias_target = reference.aliases.get(normalized)
    if alias_target:
        target_normalized = normalize_value(alias_target)
        targets = [
            entry
            for entry in compatible
            if entry.value == alias_target or entry.normalized == target_normalized
        ]
        if targets:
            return _deterministic(
                spec,
                NORMALIZED_MATCH,
                targets[0],
                "An approved reference alias resolves this value to a canonical "
                "MasterList entry.",
                missing_required,
            )

    candidates: list[CandidateValue] = []
    files: dict[str, str] = {}
    for entry in compatible:
        files.setdefault(entry.value, entry.source_file)
        if entry.normalized == normalized:
            continue
        if not identifiers_compatible(spec, value, entry.value):
            continue
        candidates.append(
            CandidateValue(entry.value, entry.source_sheet, dict(entry.metadata))
        )

    observed = _observed_metadata(spec, roles)
    ranked = rank_candidates(value, candidates, observed or None, top_n=MAX_CANDIDATES)
    for candidate in ranked:
        candidate["source_workbook"] = files.get(
            candidate["candidate_reference_value"]
        )

    warnings = _identifier_warnings(
        spec, reference, value, compatible, conflicting
    )

    if ranked:
        if len(ranked) > 1:
            first, second = ranked[0], ranked[1]
            if (
                first["ranking_score"] == second["ranking_score"]
                and first["similarity_score"] == second["similarity_score"]
                and first["candidate_reference_value"]
                != second["candidate_reference_value"]
            ):
                return MatchOutcome(
                    classification=UNRESOLVED,
                    reason=(
                        "Multiple reference candidates tie on fuzzy similarity; "
                        "the suggestion is conflicting and requires human review."
                    ),
                    top_candidates=ranked,
                    warnings=warnings,
                    identity_ambiguous=True,
                )
        top = ranked[0]
        return MatchOutcome(
            classification=POSSIBLE_ALIAS,
            reason=(
                "RapidFuzz suggests an existing reference candidate. This is a "
                "provisional alias only; fuzzy similarity never establishes "
                "correctness and requires SME verification."
            ),
            suggested=top["candidate_reference_value"],
            top_candidates=ranked,
            warnings=warnings,
            reference_sheet=top["source_sheet"],
            reference_source=top["source_workbook"],
            identity_ambiguous=bool(missing_required),
            requires_sme_review=True,
        )

    reason = (
        "No compatible reference candidate exists. This is a provisional new "
        "entry and requires official research and SME review."
    )
    if missing_required:
        labels = ", ".join(
            _identity_role_label(spec, role) for role in missing_required
        )
        reason += (
            f" Identity context is also incomplete (missing {labels}); the entry "
            "cannot be validated without it."
        )
    if warnings:
        reason = (
            "No compatible reference candidate exists. Similar reference values "
            "were excluded because their identifiers or composite identity "
            "differ; research the official value before proposing a new entry."
        )
    return MatchOutcome(
        classification=POSSIBLE_NEW_ENTRY,
        reason=reason,
        warnings=warnings,
        identity_ambiguous=bool(missing_required),
        requires_official_research=True,
        requires_sme_review=True,
    )


def _match_cpu(
    spec: CategorySpec,
    bundle: ReferenceBundle,
    reference: CategoryReference,
    roles: dict[str, str],
    value: str,
) -> MatchOutcome:
    model_context = roles.get("model")
    if value and model_context and not _identifiers_compatible(value, model_context):
        return MatchOutcome(
            classification=UNRESOLVED,
            reason=(
                "The exported CPUModel and the full Model name carry different "
                "identifiers. CPUModel/Model conflicts are never auto-resolved."
            ),
            warnings=[
                _warning_row(
                    model_context,
                    _similarity(value, model_context),
                    "Full Model name conflicts with the exported CPUModel.",
                    None,
                )
            ],
            identity_ambiguous=True,
        )
    return _match_values(spec, bundle, reference, roles, value)


def _match_os(
    spec: CategorySpec,
    bundle: ReferenceBundle,
    reference: CategoryReference,
    roles: dict[str, str],
    value: str,
) -> MatchOutcome:
    distribution_text, parsed_version = parse_os_value(roles.get("distribution") or value)
    version = roles.get("version") or parsed_version
    if not version:
        return MatchOutcome(
            classification=UNRESOLVED,
            reason=(
                "No OS version token could be determined. Exact version matching "
                "requires a distribution and an explicit version."
            ),
            identity_ambiguous=True,
        )

    distribution_key = os_distribution_key(distribution_text)
    version_key = normalize_os_version(version)
    identity = (distribution_key, version_key)

    exact = [entry for entry in reference.entries if entry.value == value]
    if exact:
        return _deterministic(
            spec,
            EXACT_MATCH,
            exact[0],
            "Raw value exactly matches a configured OS reference value.",
            [],
        )

    identity_matches = {
        entry.value: entry
        for entry in reference.entries
        if entry.identity == identity
    }
    if len(identity_matches) == 1:
        entry = next(iter(identity_matches.values()))
        return _deterministic(
            spec,
            NORMALIZED_MATCH,
            entry,
            "Deterministic distribution/version normalization produces a single "
            "unambiguous OS reference match.",
            [],
        )
    if len(identity_matches) > 1:
        return MatchOutcome(
            classification=UNRESOLVED,
            reason=(
                "Multiple OS reference values share the same distribution and "
                "version; a human must disambiguate the canonical value."
            ),
            top_candidates=[
                _candidate_row(entry.value, entry, "Duplicate OS reference identity.")
                for entry in sorted(identity_matches.values(), key=lambda item: item.value)
            ],
            identity_ambiguous=True,
        )

    warnings: list[dict[str, Any]] = []
    for entry in reference.entries:
        if entry.identity[:1] != (distribution_key,):
            continue
        similarity = _similarity(value, entry.value)
        if similarity < MIN_SIMILARITY:
            continue
        warnings.append(
            _warning_row(
                entry.value,
                similarity,
                "Different OS version; versions are never treated as equivalent.",
                entry,
            )
        )
    warnings.sort(
        key=lambda warning: (
            -warning["similarity_score"],
            warning["candidate"].casefold(),
        )
    )
    warnings = warnings[:MAX_CANDIDATES]

    known_distribution = (
        os_distribution_is_known(distribution_text)
        or distribution_key in reference.distributions
    )
    if not known_distribution:
        return MatchOutcome(
            classification=UNRESOLVED,
            reason=(
                "The OS distribution is not recognized in the reference data. "
                "Unknown distributions are never auto-approved and are never "
                "cross-matched against other distributions."
            ),
            warnings=warnings,
            identity_ambiguous=True,
        )

    return MatchOutcome(
        classification=POSSIBLE_NEW_ENTRY,
        reason=(
            "The distribution is known but this exact version is not present in "
            "the reference data. This is a provisional new entry and requires "
            "SME review before any MasterList change."
        ),
        warnings=warnings,
        requires_official_research=True,
        requires_sme_review=True,
    )


def _no_reference_data(
    spec: CategorySpec,
    reference: CategoryReference | None,
) -> MatchOutcome:
    if reference is None:
        detail = f"no reference source is configured for {spec.category}"
    else:
        codes = sorted({issue.code for issue in reference.issues})
        detail = (
            f"no usable {spec.category} reference data "
            f"({', '.join(codes) if codes else 'reference_missing'})"
        )
    return MatchOutcome(
        classification=NO_REFERENCE_DATA,
        reason=(
            "Reference data is unavailable, so this value was not compared and "
            f"must not be treated as a new entry: {detail}. Configure the "
            "category reference workbook before triage."
        ),
        identity_ambiguous=True,
        requires_official_research=False,
        requires_sme_review=True,
    )


_STRATEGIES: dict[
    str,
    Callable[
        [CategorySpec, ReferenceBundle, CategoryReference, dict[str, str], str],
        MatchOutcome,
    ],
] = {
    CPU_MODEL_MATCHING: _match_cpu,
    CLOUD_INSTANCE_MATCHING: _match_values,
    OEM_SERVER_MATCHING: _match_values,
    OS_VERSION_MATCHING: _match_os,
}


def match_group(
    group: dict[str, Any],
    spec: CategorySpec,
    bundle: ReferenceBundle,
) -> MatchOutcome:
    """Classify one aggregated analyst-export value."""

    reference = bundle.get(spec.category)
    if reference is None or not reference.available:
        return _no_reference_data(spec, reference)

    strategy = _STRATEGIES.get(spec.matching_strategy)
    if strategy is None:
        return MatchOutcome(
            classification=UNRESOLVED,
            reason=(
                f"Category '{spec.category}' has no matching strategy in "
                "registry version 1."
            ),
            identity_ambiguous=True,
        )

    roles = resolve_context(spec, group.get("context") or {})
    value = str(group.get("raw_value") or "").strip()
    return strategy(spec, bundle, reference, roles, value)
