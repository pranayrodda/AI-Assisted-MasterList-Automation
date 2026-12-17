from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.main import app
from backend.app.masterlist_suggestions import (
    CandidateValue,
    generate_suggestion_report,
    rank_candidates,
)


class ReadOnlyCollection:
    def __init__(self, documents: list[dict[str, Any]]) -> None:
        self.documents = documents
        self.find_calls: list[tuple[dict[str, Any], dict[str, int]]] = []

    def find(
        self,
        query: dict[str, Any],
        projection: dict[str, int],
    ) -> list[dict[str, Any]]:
        self.find_calls.append((query, projection))
        return self.documents


class ReadOnlyDatabase:
    def __init__(self, collection: ReadOnlyCollection) -> None:
        self.collection = collection

    def __getitem__(self, _: str) -> ReadOnlyCollection:
        return self.collection


def _reference() -> SimpleNamespace:
    processor = {
        "CPUModel": "9654P",
        "Model": "AMD EPYC 9654P",
        "CPUManufacturer": "AMD",
        "Family": "Genoa",
        "No.ofCores": "96",
    }
    return SimpleNamespace(
        benchmark_names={"hpl": {"HPL"}},
        benchmark_records=[{"benchmarkType": "HPL", "benchmarkCategory": "HPC"}],
        cpu_models={"amd epyc 9654p": {"AMD EPYC 9654P"}},
        cpu_model_records=[processor],
        instance_type_records=[],
        server_oem_records=[],
        instance_types={},
        instance_type_aliases={},
        instance_type_alias_issues={},
    )


def _patch_reference_loader(monkeypatch, reference: SimpleNamespace) -> None:
    monkeypatch.setattr(
        "backend.app.masterlist_analyzer.load_masterlist",
        lambda _: reference,
    )
    monkeypatch.setattr(
        "backend.app.masterlist_suggestions.load_masterlist",
        lambda _: reference,
    )


def test_typographical_variation_gets_reference_candidate() -> None:
    suggestions = rank_candidates(
        "AMD EPCY 9654P",
        [CandidateValue("AMD EPYC 9654P", "CPUModel", {})],
    )

    assert suggestions
    assert suggestions[0]["candidate_reference_value"] == "AMD EPYC 9654P"
    assert suggestions[0]["similarity_score"] >= 80
    assert "not confirmed" in suggestions[0]["match_explanation"] or (
        "manual verification" in suggestions[0]["match_explanation"]
    )


def test_candidate_results_are_limited_to_top_three() -> None:
    candidates = [
        CandidateValue(value, "CPUModel", {})
        for value in (
            "AMD EPYC 9654P",
            "AMD EPYC 9654P CPU",
            "AMD EPYC 9654P Server",
            "AMD EPYC 9654P Processor",
        )
    ]

    suggestions = rank_candidates("AMD EPYC 9654P", candidates)

    assert len(suggestions) <= 3


def test_whitespace_and_case_variations_score_as_normalized_candidates() -> None:
    suggestions = rank_candidates(
        "  amd   epyc 9654p ",
        [CandidateValue("AMD EPYC 9654P", "CPUModel", {})],
    )

    assert suggestions[0]["similarity_score"] == 100


def test_similar_but_different_cpu_skus_are_not_suggested() -> None:
    suggestions = rank_candidates(
        "AMD EPYC 9654",
        [CandidateValue("AMD EPYC 9655", "CPUModel", {})],
    )

    assert suggestions == []


def test_cpu_suffix_is_preserved_in_candidate_matching() -> None:
    assert rank_candidates(
        "AMD EPYC 9654P",
        [CandidateValue("AMD EPYC 9654", "CPUModel", {})],
    ) == []
    assert rank_candidates(
        "AMD EPYC 9654P",
        [CandidateValue("AMD EPYC 9654P", "CPUModel", {})],
    )[0]["candidate_reference_value"] == "AMD EPYC 9654P"


def test_cloud_instance_generation_and_size_are_preserved() -> None:
    assert rank_candidates(
        "m6i.4xlarge",
        [CandidateValue("m5i.4xlarge", "instanceType", {})],
    ) == []
    assert rank_candidates(
        "m6i.4xlarge",
        [CandidateValue("m6i.4xlarge", "instanceType", {})],
    )[0]["similarity_score"] == 100


def test_version_numbers_are_preserved() -> None:
    assert rank_candidates(
        "benchmark v2.1",
        [CandidateValue("benchmark v2.2", "Benchmark", {})],
    ) == []


def test_metadata_conflicts_reduce_ranking_and_are_flagged() -> None:
    candidate = CandidateValue(
        "AMD EPYC 9654P",
        "CPUModel",
        {"CPU manufacturer": "AMD"},
    )
    suggestion = rank_candidates(
        "AMD EPYC 9654P",
        [candidate],
        {"CPU manufacturer": {"Intel"}},
    )[0]

    assert suggestion["metadata_status"] == "conflict"
    assert suggestion["metadata_mismatches"][0]["field"] == "CPU manufacturer"
    assert suggestion["ranking_score"] < suggestion["similarity_score"]
    assert "conflicts" in suggestion["match_explanation"]


def test_instance_provider_family_and_core_metadata_are_checked() -> None:
    candidate = CandidateValue(
        "m6i.4xlarge",
        "instanceType",
        {
            "Instance provider": "AWS",
            "Instance family": "m6i",
            "Core count": "16",
        },
    )
    suggestion = rank_candidates(
        "m6i.4xlarge",
        [candidate],
        {
            "Instance provider": {"GCP"},
            "Instance family": {"m6i"},
            "Core count": {"32"},
        },
    )[0]

    assert suggestion["metadata_status"] == "conflict"
    assert {item["field"] for item in suggestion["metadata_mismatches"]} == {
        "Instance provider",
        "Core count",
    }


def test_no_suitable_candidate_is_returned_for_low_similarity() -> None:
    assert rank_candidates(
        "unknown platform",
        [CandidateValue("AMD EPYC 9654P", "CPUModel", {})],
    ) == []
    assert rank_candidates(
        "TPC-C",
        [CandidateValue("TPC-DS", "Benchmark", {})],
    ) == []


def test_report_marks_value_with_no_reasonable_candidate(
    monkeypatch,
    tmp_path: Path,
) -> None:
    workbook = tmp_path / "MasterList.xlsx"
    workbook.touch()
    _patch_reference_loader(monkeypatch, _reference())
    collection = ReadOnlyCollection([{"benchmark_name": "completely unrelated"}])

    report = generate_suggestion_report(
        ReadOnlyDatabase(collection),
        "benchmark_executions",
        "benchmark_name",
        masterlist_path=workbook,
    )

    assert report["values"][0]["suggestion_status"] == "NO_SUITABLE_CANDIDATE"
    assert report["values"][0]["candidates"] == []


def test_missing_reference_returns_pending_without_suggestions(
    tmp_path: Path,
) -> None:
    collection = ReadOnlyCollection([{"benchmark_name": "HPL"}])
    report = generate_suggestion_report(
        ReadOnlyDatabase(collection),
        "benchmark_executions",
        "benchmark_name",
        masterlist_path=tmp_path / "missing.xlsx",
    )

    assert report["reference_status"] == "pending"
    assert report["suggestion_status"] == "REFERENCE_DATA_UNAVAILABLE"
    assert report["values"] == []


def test_suggestions_use_only_unmatched_or_ambiguous_gap_values_and_are_read_only(
    monkeypatch,
    tmp_path: Path,
) -> None:
    workbook = tmp_path / "MasterList.xlsx"
    workbook.touch()
    _patch_reference_loader(monkeypatch, _reference())
    collection = ReadOnlyCollection(
        [
            {
                "platform_profile": {
                    "Chassis": [
                        {
                            "Systems": [
                                {
                                    "Processor": {
                                        "Model": "AMD EPCY 9654P",
                                        "Manufacturer": "AMD",
                                        "Characteristics": {"CPUFamily": "Genoa"},
                                        "TotalCores": 96,
                                    }
                                }
                            ]
                        }
                    ]
                }
            },
            {
                "platform_profile": {
                    "Chassis": [
                        {
                            "Systems": [
                                {
                                    "Processor": {
                                        "Model": "AMD EPYC 9654P",
                                        "Manufacturer": "AMD",
                                        "Characteristics": {"CPUFamily": "Genoa"},
                                        "TotalCores": 96,
                                    }
                                }
                            ]
                        }
                    ]
                }
            },
        ]
    )

    report = generate_suggestion_report(
        ReadOnlyDatabase(collection),
        "platform_profiles",
        "platform_profile.Chassis.Systems.Processor.Model",
        masterlist_path=workbook,
    )

    assert report["processed_value_count"] == 1
    assert len(report["values"]) == 1
    value = report["values"][0]
    assert value["match_status"] == "UNMATCHED"
    assert value["suggestion_status"] == "SUGGESTED"
    candidate = value["candidates"][0]
    assert candidate["candidate_reference_value"] == "AMD EPYC 9654P"
    assert candidate["source_workbook"] == "MasterList.xlsx"
    assert candidate["source_sheet"] == "CPUModel"
    assert candidate["reference_approval_status"] == "not_recorded_in_workbook"
    assert candidate["metadata_status"] == "consistent"
    assert len(collection.find_calls) == 2
    # The fake collection exposes only find(), so no write operation is available.


def test_api_validates_allowlist_and_limit(monkeypatch) -> None:
    monkeypatch.setattr(
        "backend.app.main.get_mongo_client",
        lambda: (_ for _ in ()).throw(AssertionError("unexpected DB access")),
    )
    with TestClient(app) as client:
        invalid_collection = client.get(
            "/masterlist/suggestions",
            params={"collection": "synthetic_defect_ground_truth", "field_path": "x"},
        )
        invalid_limit = client.get(
            "/masterlist/suggestions",
            params={
                "collection": "benchmark_executions",
                "field_path": "benchmark_name",
                "limit": 0,
            },
        )

    assert invalid_collection.status_code == 422
    assert invalid_limit.status_code == 422


def test_api_returns_candidate_summary_from_local_synthetic_source(
    monkeypatch,
    tmp_path: Path,
) -> None:
    workbook = tmp_path / "MasterList.xlsx"
    workbook.touch()
    _patch_reference_loader(monkeypatch, _reference())
    collection = ReadOnlyCollection([{"benchmark_name": "HPLX"}])
    database = ReadOnlyDatabase(collection)

    class Client:
        def __getitem__(self, name: str) -> ReadOnlyDatabase:
            assert name == "compute_benchmark_dw_synthetic"
            return database

    monkeypatch.setattr("backend.app.main.get_mongo_client", lambda: Client())
    monkeypatch.setattr(
        "backend.app.main.get_settings",
        lambda: Settings(
            mongodb_uri="mongodb://127.0.0.1:27017",
            mongodb_source_database="compute_benchmark_dw_synthetic",
            masterlist_path=str(workbook),
        ),
    )

    with TestClient(app) as client:
        response = client.get(
            "/masterlist/suggestions",
            params={
                "collection": "benchmark_executions",
                "field_path": "benchmark_name",
            },
        )

    assert response.status_code == 200
    assert response.json()["suggestion_status"] == "COMPLETE"
    assert collection.find_calls
