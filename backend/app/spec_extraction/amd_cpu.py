"""Deterministic AMD CPU product-page specification extractor."""

from __future__ import annotations

import re
from typing import Any

from .base import (
    AttributeEvidence,
    ExtractionResult,
    SnapshotDocument,
    SpecificationExtractor,
)
from .units import extract_sku_tokens, parse_attribute_value


_LABEL_ALIASES: dict[str, tuple[str, ...]] = {
    "product_name": ("Product Name", "Processor Name"),
    "processor_model": ("Product Line", "Processor Model", "SKU"),
    "core_count": (
        "# of CPU Cores",
        "Number of CPU Cores",
        "CPU Cores",
        "Cores",
        "Core Count",
    ),
    "thread_count": (
        "# of Threads",
        "Number of Threads",
        "Threads",
        "Thread Count",
    ),
    "base_clock": (
        "Base Clock",
        "Base Frequency",
        "CPU Base Clock",
        "Base Clock Frequency",
    ),
    "boost_clock": (
        "Max. Boost Clock",
        "Max Boost Clock",
        "Boost Clock",
        "Max Boost Frequency",
    ),
    "l3_cache": ("L3 Cache", "L3 Cache Size", "Total L3 Cache"),
    "tdp": ("Default TDP", "TDP", "TDP (W)", "Default TDP (W)"),
    "socket": ("Socket", "CPU Socket", "Socket Type", "Platform"),
}

_INLINE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...]


def _normalize_label(value: str) -> str:
    return re.sub(r"[^a-z0-9#]+", " ", value.casefold()).strip()


def _alias_regex(alias: str) -> str:
    tokens = re.findall(r"[A-Za-z0-9#]+", alias)
    return r"[\s()./_-]*".join(re.escape(token) for token in tokens)


def _build_inline_patterns() -> tuple[tuple[str, re.Pattern[str]], ...]:
    patterns: list[tuple[int, str, re.Pattern[str]]] = []
    for attribute, aliases in _LABEL_ALIASES.items():
        for alias in aliases:
            pattern = re.compile(
                rf"^\s*{_alias_regex(alias)}(?:\s*:\s*|\s+)(?!count\b)(.+?)\s*$",
                re.IGNORECASE,
            )
            patterns.append((len(alias), attribute, pattern))
    patterns.sort(key=lambda item: item[0], reverse=True)
    return tuple((attribute, pattern) for _, attribute, pattern in patterns)


_INLINE_PATTERNS = _build_inline_patterns()
_EXACT_LABELS = {
    _normalize_label(alias): attribute
    for attribute, aliases in _LABEL_ALIASES.items()
    for alias in aliases
}


def _collect_label_candidates(lines: list[str]) -> list[dict[str, str]]:
    candidates: list[dict[str, str]] = []
    for index, raw_line in enumerate(lines):
        stripped_line = raw_line.strip()
        if not stripped_line:
            continue
        exact_attribute = _EXACT_LABELS.get(_normalize_label(stripped_line))
        if exact_attribute is not None:
            value_index = next(
                (
                    next_index
                    for next_index in range(index + 1, len(lines))
                    if lines[next_index].strip()
                ),
                None,
            )
            if value_index is not None:
                supporting_text = "\n".join(lines[index : value_index + 1])
                candidates.append(
                    {
                        "attribute": exact_attribute,
                        "value": lines[value_index].strip(),
                        "supporting_text": supporting_text,
                        "extraction_method": "text_label_next_line_v1",
                    }
                )
            continue
        for attribute, pattern in _INLINE_PATTERNS:
            match = pattern.match(raw_line)
            if not match:
                continue
            value = match.group(1).strip()
            if value:
                candidates.append(
                    {
                        "attribute": attribute,
                        "value": value,
                        "supporting_text": raw_line,
                        "extraction_method": "text_label_inline_v1",
                    }
                )
            break
    return candidates


def _find_heading_candidate(lines: list[str]) -> dict[str, str] | None:
    for raw_line in lines[:40]:
        text = raw_line.strip()
        if not text or len(text) > 120:
            continue
        lowered = text.casefold()
        if "series" in lowered or "family" in lowered:
            continue
        if not any(
            keyword in lowered for keyword in ("amd", "epyc", "ryzen", "threadripper")
        ):
            continue
        if not extract_sku_tokens(text):
            continue
        return {
            "attribute": "product_name",
            "value": text,
            "supporting_text": raw_line,
            "extraction_method": "text_heading_match_v1",
        }
    return None


def _derive_candidates(
    source: list[dict[str, str]],
    *,
    attribute: str,
    extraction_method: str,
) -> list[dict[str, str]]:
    return [
        {
            "attribute": attribute,
            "value": candidate["value"],
            "supporting_text": candidate["supporting_text"],
            "extraction_method": extraction_method,
        }
        for candidate in source
    ]


def _parse_candidates(
    candidates: list[dict[str, str]],
) -> dict[str, AttributeEvidence]:
    attributes: dict[str, AttributeEvidence] = {}
    by_attribute: dict[str, list[dict[str, str]]] = {}
    for candidate in candidates:
        by_attribute.setdefault(candidate["attribute"], []).append(candidate)

    for attribute, attribute_candidates in by_attribute.items():
        parsed_candidates: list[tuple[dict[str, str], Any]] = []
        for candidate in attribute_candidates:
            parsed = parse_attribute_value(attribute, candidate["value"])
            if parsed is not None:
                parsed_candidates.append((candidate, parsed))
        if not parsed_candidates:
            attributes[attribute] = AttributeEvidence(
                verified=False,
                reason="unparseable_value",
                extraction_method=attribute_candidates[0]["extraction_method"],
            )
            continue
        distinct_values = {
            (parsed.normalized_value, parsed.display_value)
            for _, parsed in parsed_candidates
        }
        if len(distinct_values) > 1:
            attributes[attribute] = AttributeEvidence(
                verified=False,
                reason="conflicting_values",
                extraction_method=parsed_candidates[0][0]["extraction_method"],
            )
            continue
        candidate, parsed = parsed_candidates[0]
        attributes[attribute] = AttributeEvidence(
            value=candidate["value"],
            normalized_value=parsed.normalized_value,
            display_value=parsed.display_value,
            supporting_text=candidate["supporting_text"],
            extraction_method=candidate["extraction_method"],
            verified=True,
        )
    return attributes


class AmdCpuExtractor(SpecificationExtractor):
    name = "amd_cpu"
    parser_version = "amd-cpu-text-v1"
    domains = ("amd.com",)
    list_types = ("CPU",)

    def extract(self, snapshot: SnapshotDocument) -> ExtractionResult:
        lines = snapshot.cleaned_page_text.splitlines()
        candidates = _collect_label_candidates(lines)
        attributes_with_candidates = {candidate["attribute"] for candidate in candidates}

        product_candidates = [
            candidate
            for candidate in candidates
            if candidate["attribute"] == "product_name"
        ]
        model_candidates = [
            candidate
            for candidate in candidates
            if candidate["attribute"] == "processor_model"
        ]
        if not product_candidates:
            if model_candidates:
                candidates.extend(
                    _derive_candidates(
                        model_candidates,
                        attribute="product_name",
                        extraction_method="derived_from_product_line_v1",
                    )
                )
            else:
                heading = _find_heading_candidate(lines)
                if heading is not None:
                    candidates.append(heading)
        if not model_candidates and not (
            "processor_model" in attributes_with_candidates
        ):
            name_candidates = [
                candidate
                for candidate in candidates
                if candidate["attribute"] == "product_name"
            ]
            if name_candidates:
                candidates.extend(
                    _derive_candidates(
                        name_candidates,
                        attribute="processor_model",
                        extraction_method="derived_from_product_name_v1",
                    )
                )

        attributes = _parse_candidates(candidates)
        return ExtractionResult(
            extractor_name=self.name,
            parser_version=self.parser_version,
            attributes=attributes,
        )


__all__ = ["AmdCpuExtractor"]
