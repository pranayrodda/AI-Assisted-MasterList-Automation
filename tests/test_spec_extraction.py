from __future__ import annotations

from datetime import datetime, timezone

import pytest

from backend.app.spec_comparison import (
    STATUS_CANNOT_VERIFY,
    STATUS_FORMAT_DIFFERENCE,
    STATUS_IDENTITY_MISMATCH,
    STATUS_PROPOSED_CHANGE,
    STATUS_VERIFIED,
    compare_field,
    evaluate_identity,
)
from backend.app.spec_extraction import (
    AmdCpuExtractor,
    AttributeEvidence,
    ExtractionResult,
    SnapshotDocument,
    SpecificationExtractor,
    get_extractor,
    registered_extractors,
    run_extractor,
    validate_attribute_evidence,
)
from backend.app.spec_extraction.units import extract_sku_tokens, parse_attribute_value


AMD_9654_PAGE = "\n".join(
    [
        "AMD EPYC™ 9654",
        "Product Family",
        "AMD EPYC™ 9004 Series",
        "Product Line",
        "AMD EPYC™ 9654",
        "# of CPU Cores",
        "96",
        "# of Threads",
        "192",
        "Max. Boost Clock",
        "Up to 3.7GHz",
        "Base Clock",
        "2.4GHz",
        "L3 Cache",
        "384MB",
        "Default TDP",
        "360W",
        "Socket",
        "SP5",
    ]
)
SNAPSHOT_URL = "https://www.amd.com/en/products/processors/server/epyc/9004/amd-epyc-9654"


def _snapshot(text: str = AMD_9654_PAGE) -> SnapshotDocument:
    return SnapshotDocument(
        snapshot_id="snapshot-1",
        canonical_url=SNAPSHOT_URL,
        cleaned_page_text=text,
        content_hash="hash-1",
        fetched_at=datetime(2026, 12, 22, tzinfo=timezone.utc),
        snapshot_parser_version="html-text-v1",
    )


def _extract(text: str = AMD_9654_PAGE) -> ExtractionResult:
    return run_extractor(AmdCpuExtractor(), _snapshot(text))


def test_amd_cpu_extraction_finds_supported_attributes_with_evidence() -> None:
    snapshot = _snapshot()
    result = run_extractor(AmdCpuExtractor(), snapshot)

    assert set(result.attributes) == {
        "product_name",
        "processor_model",
        "core_count",
        "thread_count",
        "base_clock",
        "boost_clock",
        "l3_cache",
        "tdp",
        "socket",
    }
    expected = {
        "product_name": ("AMD EPYC 9654", "amd epyc 9654"),
        "processor_model": ("AMD EPYC 9654", "amd epyc 9654"),
    }
    for attribute, (display, normalized) in expected.items():
        evidence = result.attributes[attribute]
        assert evidence.verified is True
        assert evidence.display_value == display
        assert evidence.normalized_value == normalized

    expected_units = {
        "core_count": (96, "96"),
        "thread_count": (192, "192"),
        "base_clock": (2.4, "2.4 GHz"),
        "boost_clock": (3.7, "3.7 GHz"),
        "l3_cache": (384.0, "384 MB"),
        "tdp": (360.0, "360 W"),
        "socket": ("SP5", "SP5"),
    }
    for attribute, (normalized, display) in expected_units.items():
        evidence = result.attributes[attribute]
        assert evidence.verified is True
        assert evidence.normalized_value == normalized
        assert evidence.display_value == display
        assert evidence.value is not None
        assert evidence.supporting_text is not None
        assert evidence.supporting_text in snapshot.cleaned_page_text
        assert evidence.value in evidence.supporting_text
        assert evidence.extraction_method
        assert evidence.parser_version == "amd-cpu-text-v1"
        assert evidence.snapshot_id == "snapshot-1"
        assert evidence.source_url == SNAPSHOT_URL
        assert isinstance(evidence.extraction_timestamp, datetime)
        assert evidence.extraction_timestamp.tzinfo == timezone.utc

    assert result.attributes["tdp"].supporting_text == "Default TDP\n360W"
    assert result.attributes["boost_clock"].value == "Up to 3.7GHz"


def test_missing_attributes_are_not_invented() -> None:
    text = "\n".join(
        [
            "AMD EPYC™ 9654",
            "Product Line",
            "AMD EPYC™ 9654",
            "# of CPU Cores",
            "96",
        ]
    )
    result = _extract(text)

    assert result.attributes["core_count"].verified is True
    for attribute in (
        "thread_count",
        "base_clock",
        "boost_clock",
        "l3_cache",
        "tdp",
        "socket",
    ):
        evidence = result.attributes[attribute]
        assert evidence.verified is False
        assert evidence.reason == "attribute_not_found"
        assert evidence.value is None
        assert evidence.supporting_text is None
        assert evidence.display_value is None


def test_conflicting_values_are_rejected() -> None:
    text = "\n".join(
        [
            "AMD EPYC 9654",
            "Product Line",
            "AMD EPYC 9654",
            "Base Clock",
            "2.4GHz",
            "Base Clock",
            "3.1GHz",
        ]
    )
    result = _extract(text)

    assert result.attributes["base_clock"].verified is False
    assert result.attributes["base_clock"].reason == "conflicting_values"


def test_fabricated_evidence_is_rejected() -> None:
    snapshot = _snapshot()
    fabricated_support = AttributeEvidence(
        value="128",
        normalized_value=128,
        display_value="128",
        supporting_text="Not on the page",
        extraction_method="fabricated",
    )
    valid, reason = validate_attribute_evidence(
        snapshot.cleaned_page_text,
        fabricated_support,
    )
    assert valid is False
    assert reason == "supporting_text_not_in_snapshot"

    unsupported_value = AttributeEvidence(
        value="128",
        normalized_value=128,
        display_value="128",
        supporting_text="AMD EPYC™ 9654\n# of CPU Cores\n96",
        extraction_method="fabricated",
    )
    valid, reason = validate_attribute_evidence(
        snapshot.cleaned_page_text,
        unsupported_value,
    )
    assert valid is False
    assert reason == "value_not_in_supporting_text"

    class FabricatedExtractor(SpecificationExtractor):
        name = "fabricated"
        parser_version = "fabricated-v1"
        domains = ("amd.com",)

        def extract(self, snapshot_document: SnapshotDocument) -> ExtractionResult:
            return ExtractionResult(
                extractor_name=self.name,
                parser_version=self.parser_version,
                attributes={
                    "core_count": AttributeEvidence(
                        value="128",
                        normalized_value=128,
                        display_value="128",
                        supporting_text="# of CPU Cores\n96",
                        extraction_method="fabricated",
                    )
                },
            )

    result = run_extractor(FabricatedExtractor(), snapshot)
    evidence = result.attributes["core_count"]
    assert evidence.verified is False
    assert evidence.reason == "value_not_in_supporting_text"
    assert evidence.value is None
    assert evidence.supporting_text is None


def test_extractor_registry_is_pluggable_and_cpu_amd_scoped() -> None:
    extractor = get_extractor("amd.com", "CPU")
    assert extractor is not None
    assert extractor.name == "amd_cpu"
    assert get_extractor("www.amd.com", "CPU") is extractor
    assert get_extractor("intel.com", "CPU") is None
    assert get_extractor("amd.com", "GPU") is None
    assert "amd_cpu" in {item.name for item in registered_extractors()}

    class FutureIntelExtractor(SpecificationExtractor):
        name = "future_intel"
        parser_version = "intel-v1"
        domains = ("intel.com",)

        def extract(self, snapshot: SnapshotDocument) -> ExtractionResult:
            return ExtractionResult(self.name, self.parser_version, {})

    future = FutureIntelExtractor()
    assert future.supports("intel.com", "CPU") is True
    assert future.supports("www.intel.com", "CPU") is True
    assert future.supports("amd.com", "CPU") is False


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("AMD EPYC 9654", {"9654"}),
        ("AMD EPYC 9654P", {"9654p"}),
        ("AMD EPYC 9684X", {"9684x"}),
        ("AMD EPYC 72F3", {"72f3"}),
        ("AMD EPYC 7F52", {"7f52"}),
        ("AMD EPYC 72F3 64-Core Processor", {"72f3"}),
        ("AMD EPYC 9654 96-Core Processor", {"9654"}),
        ("AMD EPYC 9754 128-Core Processor", {"9754"}),
        ("EPYC 9654 / EPYC 9754", {"9654", "9754"}),
    ],
)
def test_sku_tokens_preserve_suffixes_and_ignore_specs(
    text: str,
    expected: set[str],
) -> None:
    assert extract_sku_tokens(text) == expected


@pytest.mark.parametrize(
    ("attribute", "raw", "expected_normalized", "expected_display"),
    [
        ("core_count", "96", 96, "96"),
        ("core_count", "96 Cores", 96, "96"),
        ("thread_count", "192 Threads", 192, "192"),
        ("base_clock", "2.4GHz", 2.4, "2.4 GHz"),
        ("base_clock", "2400 MHz", 2.4, "2.4 GHz"),
        ("boost_clock", "Up to 3.7 GHz", 3.7, "3.7 GHz"),
        ("l3_cache", "384MB", 384.0, "384 MB"),
        ("l3_cache", "0.375 GB", 384.0, "384 MB"),
        ("l3_cache", "393216 KB", 384.0, "384 MB"),
        ("tdp", "360W", 360.0, "360 W"),
        ("tdp", "0.36 kW", 360.0, "360 W"),
        ("socket", "Socket SP5", "SP5", "SP5"),
        ("socket", "sp5", "SP5", "SP5"),
    ],
)
def test_units_are_normalized_safely(
    attribute: str,
    raw: str,
    expected_normalized: object,
    expected_display: str,
) -> None:
    parsed = parse_attribute_value(attribute, raw)
    assert parsed is not None
    assert parsed.normalized_value == expected_normalized
    assert parsed.display_value == expected_display


def test_ambiguous_unitless_clock_is_not_guessed() -> None:
    assert parse_attribute_value("base_clock", "2400") is None
    assert parse_attribute_value("base_clock", "3.7") is not None


@pytest.mark.parametrize(
    ("attribute", "original", "evidence_value", "display", "expected_status", "expected_proposed"),
    [
        ("core_count", "96", "96", "96", STATUS_VERIFIED, "96"),
        ("core_count", "96 Cores", "96", "96", STATUS_FORMAT_DIFFERENCE, "96"),
        ("base_clock", "2.4 GHz", "2.4GHz", "2.4 GHz", STATUS_FORMAT_DIFFERENCE, "2.4 GHz"),
        ("base_clock", "2400 MHz", "2.4GHz", "2.4 GHz", STATUS_FORMAT_DIFFERENCE, "2.4 GHz"),
        ("socket", "Socket SP5", "SP5", "SP5", STATUS_FORMAT_DIFFERENCE, "SP5"),
        ("core_count", "64", "96", "96", STATUS_PROPOSED_CHANGE, "96"),
        ("base_clock", "2.3GHz", "2.4GHz", "2.4 GHz", STATUS_PROPOSED_CHANGE, "2.4 GHz"),
        ("l3_cache", "256 MB", "384MB", "384 MB", STATUS_PROPOSED_CHANGE, "384 MB"),
        ("tdp", "280W", "360W", "360 W", STATUS_PROPOSED_CHANGE, "360 W"),
        ("socket", "SP6", "SP5", "SP5", STATUS_PROPOSED_CHANGE, "SP5"),
        ("core_count", "N/A", "96", "96", STATUS_CANNOT_VERIFY, None),
        ("core_count", "many", "96", "96", STATUS_CANNOT_VERIFY, None),
        ("base_clock", "2400", "2.4GHz", "2.4 GHz", STATUS_CANNOT_VERIFY, None),
    ],
)
def test_field_comparison_statuses(
    attribute: str,
    original: str,
    evidence_value: str,
    display: str,
    expected_status: str,
    expected_proposed: str | None,
) -> None:
    status, proposed, _reason = compare_field(
        attribute,
        original,
        {"value": evidence_value, "display_value": display},
    )
    assert status == expected_status
    assert proposed == expected_proposed


def test_processor_model_same_sku_with_vendor_prefix_is_format_difference() -> None:
    status, proposed, reason = compare_field(
        "processor_model",
        "EPYC 9654",
        {"value": "AMD EPYC™ 9654", "display_value": "AMD EPYC 9654"},
    )
    assert status == STATUS_FORMAT_DIFFERENCE
    assert proposed == "AMD EPYC 9654"
    assert reason == "same_sku_model_formatting"


def _extraction_document(text: str = AMD_9654_PAGE) -> dict:
    result = _extract(text)
    return {
        "extraction_id": "extraction-1",
        "snapshot_id": "snapshot-1",
        "source_url": SNAPSHOT_URL,
        "parser_version": result.parser_version,
        "extracted_at": datetime(2026, 12, 22, tzinfo=timezone.utc),
        "attributes": {
            attribute: evidence.to_dict(attribute)
            for attribute, evidence in result.attributes.items()
        },
    }


def test_identity_matching_requires_exact_sku_and_rejects_suffix_conflicts() -> None:
    extraction = _extraction_document()

    assert evaluate_identity("AMD EPYC 9654", extraction)["status"] == "verified"
    assert evaluate_identity("EPYC 9654", extraction)["status"] == "verified"
    suffixed = evaluate_identity("AMD EPYC 9654P", extraction)
    assert suffixed["status"] == "identity_mismatch"
    assert suffixed["reason"] == "sku_mismatch"
    assert suffixed["entry_sku_tokens"] == ["9654p"]
    assert suffixed["page_sku_tokens"] == ["9654"]


def test_ambiguous_page_identity_is_rejected() -> None:
    text = "\n".join(
        [
            "AMD EPYC 9654 / EPYC 9654P",
            "Product Line",
            "AMD EPYC 9654 / EPYC 9654P",
            "# of CPU Cores",
            "96",
        ]
    )
    extraction = _extraction_document(text)

    identity = evaluate_identity("AMD EPYC 9654", extraction)

    assert identity["status"] == "identity_mismatch"
    assert identity["reason"] == "ambiguous_product_identity"


def test_missing_page_identity_cannot_be_verified() -> None:
    text = "\n".join(
        [
            "# of CPU Cores",
            "96",
            "Base Clock",
            "2.4GHz",
        ]
    )
    extraction = _extraction_document(text)

    identity = evaluate_identity("AMD EPYC 9654", extraction)

    assert identity["status"] == "cannot_verify"
    assert identity["reason"] == "product_identity_missing"
    assert STATUS_IDENTITY_MISMATCH != identity["status"]
