"""Versioned, field-scoped junk/placeholder rules for MasterList discovery.

Rules are deterministic and exact: a value is junk only when its whitespace-
collapsed, case-folded form equals a configured placeholder exactly. Substring
matching is deliberately not supported so legitimate product names such as
"Unknown Soldier" or "N/A Edition" are never rejected.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

JUNK_RULES_VERSION = "2"

# Discovery classifications shared by matching, storage and reporting.
EXACT_MATCH = "EXACT_MATCH"
NORMALIZED_MATCH = "NORMALIZED_MATCH"
POSSIBLE_ALIAS = "POSSIBLE_ALIAS"
POSSIBLE_NEW_ENTRY = "POSSIBLE_NEW_ENTRY"
JUNK_OR_PLACEHOLDER = "JUNK_OR_PLACEHOLDER"
UNRESOLVED = "UNRESOLVED"
NO_REFERENCE_DATA = "NO_REFERENCE_DATA"

CLASSIFICATIONS = (
    EXACT_MATCH,
    NORMALIZED_MATCH,
    POSSIBLE_ALIAS,
    POSSIBLE_NEW_ENTRY,
    JUNK_OR_PLACEHOLDER,
    UNRESOLVED,
    NO_REFERENCE_DATA,
)


def scope_key(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip()).casefold()


def _value_key(value: str) -> str:
    return scope_key(value)


@dataclass(frozen=True)
class JunkRule:
    """A single placeholder rule scoped to categories and/or field names."""

    rule_id: str
    scopes: tuple[str, ...]
    value: str
    description: str

    def applies_to(self, category: str | None, field_name: str | None) -> bool:
        scope_keys = {scope_key(category or "")}
        if field_name:
            scope_keys.add(scope_key(field_name))
        return any(
            scope == "*" or scope_key(scope) in scope_keys for scope in self.scopes
        )


DEFAULT_JUNK_RULES: tuple[JunkRule, ...] = (
    JunkRule(
        "empty_value",
        ("*",),
        "",
        "Empty or whitespace-only value",
    ),
    JunkRule(
        "not_available",
        ("*",),
        "n/a",
        "Not-applicable placeholder",
    ),
    JunkRule(
        "na_abbreviation",
        ("*",),
        "na",
        "Not-applicable abbreviation",
    ),
    JunkRule(
        "unknown_placeholder",
        ("*",),
        "unknown",
        "Unknown placeholder",
    ),
    JunkRule(
        "null_placeholder",
        ("*",),
        "null",
        "Null placeholder",
    ),
    JunkRule(
        "oem_unfilled_placeholder",
        ("*",),
        "to be filled by o.e.m.",
        "Unfilled OEM placeholder",
    ),
    JunkRule(
        "default_string_placeholder",
        ("*",),
        "default string",
        "Default BIOS/OEM string",
    ),
    JunkRule(
        "oem_models_not_listed_placeholder",
        ("ServerOEM", "ServerModel", "Model"),
        "models not publicly listed",
        "OEM placeholder for unlisted server models",
    ),
)


def applicable_rules(
    category: str | None,
    field_name: str | None,
    rules: Iterable[JunkRule] = DEFAULT_JUNK_RULES,
) -> list[JunkRule]:
    return [rule for rule in rules if rule.applies_to(category, field_name)]


def match_junk_rule(
    value: str | None,
    category: str | None,
    field_name: str | None,
    rules: Iterable[JunkRule] = DEFAULT_JUNK_RULES,
) -> dict[str, str] | None:
    """Return the matching rule metadata, or None when the value is not junk."""

    key = _value_key(value or "")
    for rule in applicable_rules(category, field_name, rules):
        if rule.value == key:
            return {
                "rule_id": rule.rule_id,
                "version": JUNK_RULES_VERSION,
                "description": rule.description,
            }
    return None
