"""Pluggable specification extraction contracts, registry, and evidence validation."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, ClassVar


SUPPORTED_ATTRIBUTES = (
    "product_name",
    "processor_model",
    "core_count",
    "thread_count",
    "base_clock",
    "boost_clock",
    "l3_cache",
    "tdp",
    "socket",
)


@dataclass(frozen=True)
class SnapshotDocument:
    snapshot_id: str
    canonical_url: str
    cleaned_page_text: str
    final_url: str | None = None
    content_hash: str | None = None
    fetched_at: datetime | None = None
    snapshot_parser_version: str | None = None

    @classmethod
    def from_document(cls, document: dict[str, Any]) -> "SnapshotDocument":
        return cls(
            snapshot_id=str(document.get("snapshot_id", "")),
            canonical_url=str(
                document.get("canonical_url") or document.get("final_url") or ""
            ),
            cleaned_page_text=str(document.get("cleaned_page_text") or ""),
            final_url=document.get("final_url"),
            content_hash=document.get("content_hash"),
            fetched_at=document.get("fetched_at"),
            snapshot_parser_version=document.get("parser_version"),
        )


@dataclass
class AttributeEvidence:
    value: str | None = None
    normalized_value: Any = None
    display_value: str | None = None
    supporting_text: str | None = None
    extraction_method: str | None = None
    extraction_timestamp: datetime | None = None
    source_url: str | None = None
    snapshot_id: str | None = None
    parser_version: str | None = None
    verified: bool = True
    reason: str | None = None

    def to_dict(self, attribute: str) -> dict[str, Any]:
        return {
            "attribute": attribute,
            "value": self.value,
            "normalized_value": self.normalized_value,
            "display_value": self.display_value,
            "supporting_text": self.supporting_text,
            "extraction_method": self.extraction_method,
            "extraction_timestamp": self.extraction_timestamp,
            "source_url": self.source_url,
            "snapshot_id": self.snapshot_id,
            "parser_version": self.parser_version,
            "verified": self.verified,
            "reason": self.reason,
        }


@dataclass
class ExtractionResult:
    extractor_name: str
    parser_version: str
    attributes: dict[str, AttributeEvidence] = field(default_factory=dict)


class SpecificationExtractor(ABC):
    name: ClassVar[str] = "base"
    parser_version: ClassVar[str] = "v1"
    domains: ClassVar[tuple[str, ...]] = ()
    list_types: ClassVar[tuple[str, ...]] = ("CPU",)

    def supports(self, domain: str, list_type: str | None) -> bool:
        normalized_domain = (domain or "").strip().rstrip(".").casefold()
        if not normalized_domain or list_type not in self.list_types:
            return False
        return any(
            normalized_domain == allowed.casefold()
            or normalized_domain.endswith(f".{allowed.casefold()}")
            for allowed in self.domains
        )

    @abstractmethod
    def extract(self, snapshot: SnapshotDocument) -> ExtractionResult:
        raise NotImplementedError


_REGISTERED_EXTRACTORS: list[SpecificationExtractor] = []


def register_extractor(extractor: SpecificationExtractor) -> None:
    if any(existing.name == extractor.name for existing in _REGISTERED_EXTRACTORS):
        return
    _REGISTERED_EXTRACTORS.append(extractor)


def registered_extractors() -> tuple[SpecificationExtractor, ...]:
    return tuple(_REGISTERED_EXTRACTORS)


def get_extractor(
    domain: str,
    list_type: str | None,
) -> SpecificationExtractor | None:
    for extractor in _REGISTERED_EXTRACTORS:
        if extractor.supports(domain, list_type):
            return extractor
    return None


def supported_list_types() -> tuple[str, ...]:
    """List types supported by at least one registered extractor."""
    return tuple(
        sorted(
            {
                list_type
                for extractor in _REGISTERED_EXTRACTORS
                for list_type in extractor.list_types
            }
        )
    )


def validate_attribute_evidence(
    snapshot_text: str,
    evidence: AttributeEvidence,
) -> tuple[bool, str | None]:
    if not isinstance(evidence.supporting_text, str) or not evidence.supporting_text.strip():
        return False, "missing_supporting_text"
    if evidence.supporting_text not in snapshot_text:
        return False, "supporting_text_not_in_snapshot"
    if not isinstance(evidence.value, str) or not evidence.value.strip():
        return False, "missing_value"
    if evidence.value not in evidence.supporting_text:
        return False, "value_not_in_supporting_text"
    if not evidence.extraction_method:
        return False, "missing_extraction_method"
    return True, None


def run_extractor(
    extractor: SpecificationExtractor,
    snapshot: SnapshotDocument,
    extracted_at: datetime | None = None,
) -> ExtractionResult:
    raw_result = extractor.extract(snapshot)
    timestamp = extracted_at or datetime.now(timezone.utc)
    attributes: dict[str, AttributeEvidence] = {}
    for attribute in SUPPORTED_ATTRIBUTES:
        evidence = raw_result.attributes.get(attribute)
        if evidence is None:
            evidence = AttributeEvidence(
                verified=False,
                reason="attribute_not_found",
            )
        evidence.source_url = snapshot.canonical_url or None
        evidence.snapshot_id = snapshot.snapshot_id
        evidence.parser_version = extractor.parser_version
        evidence.extraction_timestamp = timestamp
        if evidence.verified:
            valid, reason = validate_attribute_evidence(
                snapshot.cleaned_page_text,
                evidence,
            )
            if not valid:
                evidence.verified = False
                evidence.reason = reason
                evidence.value = None
                evidence.normalized_value = None
                evidence.display_value = None
                evidence.supporting_text = None
        attributes[attribute] = evidence
    return ExtractionResult(
        extractor_name=extractor.name,
        parser_version=extractor.parser_version,
        attributes=attributes,
    )


__all__ = [
    "SUPPORTED_ATTRIBUTES",
    "AttributeEvidence",
    "ExtractionResult",
    "SnapshotDocument",
    "SpecificationExtractor",
    "get_extractor",
    "register_extractor",
    "registered_extractors",
    "run_extractor",
    "supported_list_types",
    "validate_attribute_evidence",
]
