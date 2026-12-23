"""Per-entry verification readiness classification for uploaded MasterList rows.

The allowlist (``validate_source_url``) and extractor registry
(``registered_extractors``/``get_extractor``) are the source of truth for what
can be verified. Nothing here hardcodes domains or list types, and nothing here
mutates stored entries, snapshots, proposals, or decisions.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from .config import Settings
from .source_fetching import SourceFetchError, validate_source_url
from .spec_extraction import get_extractor, supported_list_types


NOT_VERIFIABLE_REASONS = (
    "no_source_url",
    "unsupported_list_type",
    "domain_not_allowlisted",
    "no_extractor_for_source",
)
# Reasons other than no_source_url/unsupported_list_type are all caused by a
# present-but-unusable URL (invalid, blocked host, non-allowlisted, homepage).
# The public breakdown exposes the single domain_not_allowlisted bucket.

PROCESSED_VERIFICATION_STATUSES_EXCLUDED = {"", "pending", "unknown", "unprocessed"}


def entry_identity(entry: dict[str, Any]) -> str:
    """Match the entry identifier used when proposals store results."""
    if entry.get("_id") is not None:
        return str(entry["_id"])
    return f"{entry.get('batch_id')}:{entry.get('row_number')}"


def _has_explicit_verification_result(entry: dict[str, Any]) -> bool:
    status = entry.get("verification_status")
    if isinstance(status, str):
        normalized = status.strip().casefold()
        if normalized and normalized not in PROCESSED_VERIFICATION_STATUSES_EXCLUDED:
            return True
    elif status is not None:
        return True
    for key in ("verification_result", "comparison_result"):
        value = entry.get(key)
        if value not in (None, "", {}, [], False):
            return True
    return False


def compute_verification_breakdown(
    entries: Iterable[dict[str, Any]],
    settings: Settings,
    *,
    processed_entry_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Classify every entry into exactly one verification bucket.

    Buckets:
    - ``verified_or_processed``: has a stored verification/comparison result.
    - ``verifiable_pending``: supported list type, present source URL,
      allowlisted domain, registered extractor, and no result yet.
    - ``not_verifiable``: otherwise, broken down by one of
      ``NOT_VERIFIABLE_REASONS``.
    """
    processed_ids = processed_entry_ids or set()
    supported_types = set(supported_list_types())
    reasons = {reason: 0 for reason in NOT_VERIFIABLE_REASONS}
    total = 0
    verified_or_processed = 0
    verifiable_pending = 0
    not_verifiable = 0

    for entry in entries:
        total += 1
        entry_id = entry_identity(entry)
        if entry_id in processed_ids or _has_explicit_verification_result(entry):
            verified_or_processed += 1
            continue

        list_type = entry.get("list_type")
        if list_type not in supported_types:
            reasons["unsupported_list_type"] += 1
            not_verifiable += 1
            continue

        raw_url = entry.get("source_url")
        if not isinstance(raw_url, str) or not raw_url.strip():
            reasons["no_source_url"] += 1
            not_verifiable += 1
            continue

        try:
            validated = validate_source_url(
                raw_url,
                settings.official_source_domains,
            )
        except SourceFetchError:
            reasons["domain_not_allowlisted"] += 1
            not_verifiable += 1
            continue

        if get_extractor(validated.domain, list_type) is None:
            reasons["no_extractor_for_source"] += 1
            not_verifiable += 1
            continue

        verifiable_pending += 1

    if (
        verifiable_pending + verified_or_processed + not_verifiable != total
        or sum(reasons.values()) != not_verifiable
    ):
        raise RuntimeError("verification_breakdown_invariant_failed")

    return {
        "total_entries": total,
        "verifiable_pending": verifiable_pending,
        "verified_or_processed": verified_or_processed,
        "not_verifiable": not_verifiable,
        "not_verifiable_reasons": reasons,
    }


def legacy_pending_verification_count(entries: Iterable[dict[str, Any]]) -> int:
    """Legacy dashboard metric: raw verification_status == "pending" rows.

    Deprecated. Every uploaded entry starts with verification_status "pending"
    and analysis does not mutate entry status, so this is effectively the
    uploaded row count rather than an action queue. Use ``verifiable_pending``
    from ``compute_verification_breakdown`` instead.
    """
    return sum(
        1
        for entry in entries
        if (entry.get("verification_status") or "unknown") == "pending"
    )


__all__ = [
    "NOT_VERIFIABLE_REASONS",
    "compute_verification_breakdown",
    "entry_identity",
    "legacy_pending_verification_count",
]
