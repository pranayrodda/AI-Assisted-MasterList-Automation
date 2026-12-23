"""XLSX discovery report generation for multi-category discovery (Task 8A.1).

The report is generated from the stored discovery job; the uploaded analyst file
and every configured reference workbook are never modified.
"""

from __future__ import annotations

from io import BytesIO
from typing import Any

from .discovery_rules import (
    JUNK_RULES_VERSION,
    NO_REFERENCE_DATA,
    POSSIBLE_ALIAS,
    POSSIBLE_NEW_ENTRY,
    UNRESOLVED,
)
from .export_service import _create_workbook, _xlsx_cell_value
from .masterlist_discovery import DiscoveryError

SUMMARY_SHEET = "Summary"
RESULTS_SHEET = "Discovery Results"
PRIORITIES_SHEET = "Unmatched Priorities"

_RESULT_HEADERS = [
    "MasterList category",
    "Field name",
    "Original value",
    "Frequency",
    "Normalized value",
    "Match classification",
    "Suggested canonical value",
    "Candidate references",
    "Similarity scores",
    "Identifier mismatch warning",
    "Context used",
    "Reference source",
    "Reference approval status",
    "Requires official research",
    "Requires SME review",
    "Reason",
]

_CATEGORY_SUMMARY_HEADERS = [
    "Category",
    "Exact",
    "Normalized",
    "Possible alias",
    "Possible new entry",
    "Junk/placeholder",
    "Unresolved",
    "No reference data",
]

_NEXT_ACTIONS = {
    POSSIBLE_ALIAS: (
        "Verify the suggested alias against the official vendor specification, "
        "then approve or reject it through SME review."
    ),
    POSSIBLE_NEW_ENTRY: (
        "Research official vendor documentation for a canonical value; only "
        "after SME approval may a new MasterList entry be proposed (Task 8B)."
    ),
    UNRESOLVED: (
        "Resolve conflicting or insufficient candidate evidence manually before "
        "any MasterList change."
    ),
    NO_REFERENCE_DATA: (
        "Configure the category reference workbook and re-run discovery; this "
        "value was not compared and is not a verified new entry."
    ),
}


def _candidate_reference_text(row: dict[str, Any]) -> str:
    parts = []
    for candidate in row.get("top_candidates") or []:
        value = candidate.get("candidate_reference_value") or ""
        sheet = candidate.get("source_sheet")
        parts.append(f"{value} ({sheet})" if sheet else value)
    return "; ".join(parts)


def _similarity_text(row: dict[str, Any]) -> str:
    return "; ".join(
        str(candidate.get("similarity_score"))
        for candidate in row.get("top_candidates") or []
    )


def _context_text(row: dict[str, Any]) -> str:
    return "; ".join(
        f"{item.get('field')}={item.get('value')}"
        for item in row.get("context_used") or []
        if item.get("field")
    )


def _identifier_warning_text(row: dict[str, Any]) -> str:
    parts = []
    for warning in row.get("identifier_mismatch_warnings") or []:
        candidate = warning.get("candidate") or ""
        score = warning.get("similarity_score")
        parts.append(f"{candidate} ({score}): {warning.get('reason', '')}")
    return "; ".join(parts)


def _frequency_value(row: dict[str, Any]) -> Any:
    frequency = row.get("frequency")
    if row.get("frequency_assumed"):
        return f"{frequency} (assumed)"
    return frequency


def _write_summary(worksheet: Any, job: dict[str, Any]) -> None:
    counts = job.get("classification_counts") or {}
    summary = job.get("input_summary") or {}
    reference = job.get("reference") or {}
    category_summary = job.get("category_summary") or {}
    registry = job.get("category_registry") or {}
    input_format = job.get("input_format")
    worksheet.append(["MasterList Discovery & Triage (Task 8A.1)"])
    worksheet.append(["Discovery ID", job.get("discovery_id")])
    worksheet.append(["Status", job.get("status")])
    worksheet.append(["Created at", job.get("created_at")])
    worksheet.append(["Input file", job.get("filename")])
    worksheet.append(
        [
            "Input format",
            "Format A (field_name/raw_value/frequency/context + context columns)"
            if input_format == "format_a"
            else "Format B (single distinct-value column)",
        ]
    )
    worksheet.append(["MasterList category", job.get("category")])
    worksheet.append(["Field name", job.get("field_name")])
    worksheet.append(["Category registry version", registry.get("version")])
    worksheet.append(["Reference workbook", reference.get("workbook")])
    worksheet.append(["Reference source", reference.get("source")])
    worksheet.append(["Reference status", reference.get("status")])
    worksheet.append(
        ["Reference files", ", ".join(reference.get("source_files") or [])]
    )
    worksheet.append(
        ["Reference approval status", reference.get("approval_status")]
    )
    worksheet.append(
        ["Junk rules version", job.get("junk_rules_version", JUNK_RULES_VERSION)]
    )
    worksheet.append([])
    worksheet.append(["Total input rows", summary.get("total_input_rows")])
    worksheet.append(
        ["Total distinct values", summary.get("distinct_value_count")]
    )
    worksheet.append(
        ["Duplicate input rows aggregated", summary.get("duplicate_input_row_count")]
    )
    worksheet.append(
        ["Rows with assumed frequency", summary.get("assumed_frequency_row_count")]
    )
    worksheet.append([])
    worksheet.append(["Exact matches", counts.get("EXACT_MATCH", 0)])
    worksheet.append(["Normalized matches", counts.get("NORMALIZED_MATCH", 0)])
    worksheet.append(["Possible aliases", counts.get("POSSIBLE_ALIAS", 0)])
    worksheet.append(
        ["Possible new entries", counts.get("POSSIBLE_NEW_ENTRY", 0)]
    )
    worksheet.append(["Junk/placeholders", counts.get("JUNK_OR_PLACEHOLDER", 0)])
    worksheet.append(["Unresolved", counts.get("UNRESOLVED", 0)])
    worksheet.append(["No reference data", counts.get("NO_REFERENCE_DATA", 0)])
    worksheet.append([])
    worksheet.append(
        ["Total affected record frequency", job.get("total_affected_frequency")]
    )
    worksheet.append([])
    worksheet.append(["Category-wise discovery counts"])
    worksheet.append(_CATEGORY_SUMMARY_HEADERS)
    for category in sorted(category_summary):
        counts_by_category = category_summary.get(category) or {}
        worksheet.append(
            [
                category,
                counts_by_category.get("EXACT_MATCH", 0),
                counts_by_category.get("NORMALIZED_MATCH", 0),
                counts_by_category.get("POSSIBLE_ALIAS", 0),
                counts_by_category.get("POSSIBLE_NEW_ENTRY", 0),
                counts_by_category.get("JUNK_OR_PLACEHOLDER", 0),
                counts_by_category.get("UNRESOLVED", 0),
                counts_by_category.get("NO_REFERENCE_DATA", 0),
            ]
        )
    worksheet.append([])
    worksheet.append(
        [
            "Note",
            "Exact and normalized matches are deterministic. Aliases and new "
            "entries are provisional. No AI/LLM or official website research "
            "was performed in Task 8A.1, and no reference value is verified.",
        ]
    )
    worksheet.column_dimensions["A"].width = 40
    worksheet.column_dimensions["B"].width = 90


def _write_results(worksheet: Any, results: list[dict[str, Any]]) -> None:
    worksheet.append(_RESULT_HEADERS)
    for row in results:
        worksheet.append(
            [
                _xlsx_cell_value(row.get("category")),
                _xlsx_cell_value(row.get("field_name")),
                _xlsx_cell_value(row.get("original_value")),
                _xlsx_cell_value(_frequency_value(row)),
                _xlsx_cell_value(row.get("normalized_value")),
                _xlsx_cell_value(row.get("classification")),
                _xlsx_cell_value(row.get("suggested_canonical_value")),
                _xlsx_cell_value(_candidate_reference_text(row)),
                _xlsx_cell_value(_similarity_text(row)),
                _xlsx_cell_value(_identifier_warning_text(row)),
                _xlsx_cell_value(_context_text(row)),
                _xlsx_cell_value(row.get("reference_source")),
                _xlsx_cell_value(row.get("reference_approval_status")),
                "yes" if row.get("requires_official_research") else "no",
                "yes" if row.get("requires_sme_review") else "no",
                _xlsx_cell_value(row.get("reason")),
            ]
        )
    for column, width in {
        "A": 18,
        "B": 22,
        "C": 32,
        "D": 14,
        "E": 30,
        "F": 22,
        "G": 28,
        "H": 40,
        "I": 18,
        "J": 46,
        "K": 34,
        "L": 24,
        "M": 24,
        "N": 20,
        "O": 18,
        "P": 70,
    }.items():
        worksheet.column_dimensions[column].width = width


def _write_priorities(worksheet: Any, results: list[dict[str, Any]]) -> None:
    worksheet.append(
        [
            "Unmatched value",
            "Frequency",
            "Candidate category",
            "Suggested next action",
            "Classification",
            "MasterList category",
        ]
    )
    priorities = [
        row
        for row in results
        if row.get("classification")
        in {POSSIBLE_ALIAS, POSSIBLE_NEW_ENTRY, UNRESOLVED}
    ]
    priorities.sort(
        key=lambda row: (
            -int(row.get("frequency") or 0),
            str(row.get("original_value") or "").casefold(),
        )
    )
    for row in priorities:
        worksheet.append(
            [
                _xlsx_cell_value(row.get("original_value")),
                _xlsx_cell_value(_frequency_value(row)),
                _xlsx_cell_value(row.get("field_name")),
                _NEXT_ACTIONS.get(
                    row.get("classification"),
                    "Review manually.",
                ),
                _xlsx_cell_value(row.get("classification")),
                _xlsx_cell_value(row.get("category")),
            ]
        )
    for column, width in {
        "A": 34,
        "B": 14,
        "C": 22,
        "D": 80,
        "E": 22,
        "F": 20,
    }.items():
        worksheet.column_dimensions[column].width = width


def build_discovery_report(job: dict[str, Any]) -> bytes:
    """Render the three-sheet discovery report for download."""

    try:
        workbook = _create_workbook()
        summary_sheet = workbook.active
        summary_sheet.title = SUMMARY_SHEET
        _write_summary(summary_sheet, job)
        results_sheet = workbook.create_sheet(title=RESULTS_SHEET)
        _write_results(results_sheet, job.get("results") or [])
        priorities_sheet = workbook.create_sheet(title=PRIORITIES_SHEET)
        _write_priorities(priorities_sheet, job.get("results") or [])
        buffer = BytesIO()
        workbook.save(buffer)
    except DiscoveryError:
        raise
    except Exception as exc:  # pragma: no cover - defensive report boundary
        raise DiscoveryError(
            500,
            "Discovery report could not be generated.",
        ) from exc
    return buffer.getvalue()
