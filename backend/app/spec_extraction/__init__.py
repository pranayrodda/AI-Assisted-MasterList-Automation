"""Pluggable official-source specification extractors."""

from .amd_cpu import AmdCpuExtractor
from .base import (
    SUPPORTED_ATTRIBUTES,
    AttributeEvidence,
    ExtractionResult,
    SnapshotDocument,
    SpecificationExtractor,
    get_extractor,
    register_extractor,
    registered_extractors,
    run_extractor,
    supported_list_types,
    validate_attribute_evidence,
)

register_extractor(AmdCpuExtractor())

__all__ = [
    "SUPPORTED_ATTRIBUTES",
    "AmdCpuExtractor",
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
