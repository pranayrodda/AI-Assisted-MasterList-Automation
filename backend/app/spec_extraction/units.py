"""Deterministic value normalization and SKU token helpers for specifications."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


_TRADEMARK_RE = re.compile(r"[™®©℠]")
_WHITESPACE_RE = re.compile(r"\s+")
_PREFIX_RE = re.compile(r"^(?:up\s+to|max\.?|maximum|approx\.?)\s+", re.IGNORECASE)
_PLACEHOLDER_VALUES = {
    "",
    "n/a",
    "na",
    "n.a.",
    "-",
    "--",
    "—",
    "–",
    "unknown",
    "tbd",
    "none",
    "null",
}
_SKU_TOKEN_RE = re.compile(
    r"(?<![\w.])(\d{1,2}[a-z]\d{2,4}|\d{3,5}[a-z]{0,4})(?![\w.])"
    r"(?!\s*[- ]?(?:cores?|threads?|ghz|mhz|mb|gb|tb|watts?)\b)",
    re.IGNORECASE,
)
_NUMBER_UNIT_RE = re.compile(
    r"^\d+(?:mw|kw|w|ghz|mhz|kb|mb|gb|tb|kib|mib|gib|tib)$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ParsedAttribute:
    normalized_value: Any
    display_value: str


def clean_display_text(value: Any) -> str:
    text = str(value).replace("\xa0", " ")
    text = _TRADEMARK_RE.sub("", text)
    return _WHITESPACE_RE.sub(" ", text).strip()


def normalize_text(value: Any) -> str:
    return clean_display_text(value).casefold()


def is_placeholder_value(value: Any) -> bool:
    if value is None:
        return True
    return str(value).strip().casefold() in _PLACEHOLDER_VALUES


def extract_sku_tokens(value: Any) -> set[str]:
    if not isinstance(value, str):
        return set()
    normalized = normalize_text(value)
    tokens: set[str] = set()
    for match in _SKU_TOKEN_RE.finditer(normalized):
        token = match.group(1).casefold()
        if _NUMBER_UNIT_RE.fullmatch(token):
            continue
        tokens.add(token)
    return tokens


def parse_attribute_value(attribute: str, raw: Any) -> ParsedAttribute | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text or is_placeholder_value(text):
        return None

    if attribute in {"core_count", "thread_count"}:
        match = re.fullmatch(r"(\d{1,6})\s*(?:cores?|threads?)?", text, re.IGNORECASE)
        if not match:
            return None
        number = int(match.group(1))
        if number <= 0:
            return None
        return ParsedAttribute(number, str(number))

    if attribute in {"base_clock", "boost_clock"}:
        cleaned = _PREFIX_RE.sub("", text).strip()
        match = re.fullmatch(
            r"([0-9]+(?:\.[0-9]+)?)\s*(ghz|mhz)?",
            cleaned,
            re.IGNORECASE,
        )
        if not match:
            return None
        value = float(match.group(1))
        unit = (match.group(2) or "").casefold()
        if unit == "mhz":
            value /= 1000.0
        elif not unit and value >= 100:
            return None
        value = round(value, 6)
        if value <= 0:
            return None
        return ParsedAttribute(value, f"{value:g} GHz")

    if attribute == "l3_cache":
        cleaned = _PREFIX_RE.sub("", text).strip()
        match = re.fullmatch(
            r"([0-9]+(?:\.[0-9]+)?)\s*(kb|kib|mb|mib|gb|gib|tb|tib)?",
            cleaned,
            re.IGNORECASE,
        )
        if not match:
            return None
        value = float(match.group(1))
        unit = (match.group(2) or "mb").casefold()
        factors = {
            "kb": 1 / 1024,
            "kib": 1 / 1024,
            "mb": 1.0,
            "mib": 1.0,
            "gb": 1024.0,
            "gib": 1024.0,
            "tb": 1024.0**2,
            "tib": 1024.0**2,
        }
        megabytes = round(value * factors[unit], 6)
        if megabytes <= 0:
            return None
        return ParsedAttribute(megabytes, f"{megabytes:g} MB")

    if attribute == "tdp":
        cleaned = _PREFIX_RE.sub("", text).strip()
        match = re.fullmatch(
            r"([0-9]+(?:\.[0-9]+)?)\s*(mw|w|kw|watts?|watt)?",
            cleaned,
            re.IGNORECASE,
        )
        if not match:
            return None
        value = float(match.group(1))
        unit = (match.group(2) or "w").casefold()
        factors = {"mw": 0.001, "w": 1.0, "watt": 1.0, "watts": 1.0, "kw": 1000.0}
        watts = round(value * factors[unit], 6)
        if watts <= 0:
            return None
        return ParsedAttribute(watts, f"{watts:g} W")

    if attribute == "socket":
        cleaned = re.sub(r"^socket\s+", "", text, flags=re.IGNORECASE).strip()
        cleaned = _WHITESPACE_RE.sub(" ", cleaned)
        if not cleaned or len(cleaned) > 40:
            return None
        normalized = re.sub(r"[^a-z0-9]", "", cleaned.casefold()).upper()
        if not normalized:
            return None
        return ParsedAttribute(normalized, cleaned.upper())

    if attribute in {"product_name", "processor_model"}:
        cleaned = clean_display_text(text)
        if not cleaned or len(cleaned) > 200:
            return None
        return ParsedAttribute(cleaned.casefold(), cleaned)

    return None


__all__ = [
    "ParsedAttribute",
    "clean_display_text",
    "extract_sku_tokens",
    "is_placeholder_value",
    "normalize_text",
    "parse_attribute_value",
]
