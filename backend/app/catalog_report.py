"""Deterministic XLSX change report for Task 9A catalog discovery."""

from __future__ import annotations

import re
import zipfile
from datetime import datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from typing import Any

from .export_service import _create_workbook, _xlsx_cell_value


FINDINGS_SHEET = "Change Report"
SUMMARY_SHEET = "Summary"
RECALL_GAPS_SHEET = "Recall Gaps"
REPORT_HEADERS = (
    "category",
    "list type",
    "model",
    "field",
    "old value",
    "new value",
    "source URL",
    "evidence snippet",
    "snapshot hash",
    "run id",
    "reason",
    "candidate suggestions",
)
_SUMMARY_KEYS = (
    "run_id",
    "report_version",
    "products_discovered",
    "matched_to_existing",
    "existing_verified",
    "existing_changed",
    "new_product_proposals",
    "unverifiable",
    "unverifiable_products",
    "findings",
    "reference_entries_total",
    "reference_entries_matched",
    "recall",
    "recall_display",
    "recall_gaps",
    "recall_gap_not_in_configured_catalogs",
    "recall_gap_possible_naming_mismatch",
    "recall_gap_catalog_fetch_failed",
)
RECALL_GAP_HEADERS = (
    "list type",
    "model",
    "source URL",
    "batch id",
    "row number",
    "reason",
    "candidate suggestion",
    "run id",
)
_FIXED_TIMESTAMP = datetime(2000, 1, 1)
_FIXED_CORE_TIMESTAMP = b"2000-01-01T00:00:00Z"
_FIXED_ZIP_TIME = (1980, 1, 1, 0, 0, 0)
# openpyxl may emit the dcterms namespace under any prefix (e.g. ns2:),
# so match created/modified regardless of the prefix in use.
_CREATED_RE = re.compile(
    rb"(<(?P<prefix>[A-Za-z0-9_.-]+):created\b[^>]*>)([^<]*)(</(?P=prefix):created>)"
)
_MODIFIED_RE = re.compile(
    rb"(<(?P<prefix>[A-Za-z0-9_.-]+):modified\b[^>]*>)([^<]*)(</(?P=prefix):modified>)"
)


def _candidate_text(row: dict[str, Any]) -> str:
    suggestions = row.get("candidate_suggestions")
    if isinstance(suggestions, (list, tuple)):
        return "; ".join(str(item) for item in suggestions)
    return str(suggestions or "")


def _write_findings(worksheet: Any, findings: list[dict[str, Any]]) -> None:
    worksheet.append(list(REPORT_HEADERS))
    for row in findings:
        worksheet.append(
            [
                _xlsx_cell_value(row.get("category")),
                _xlsx_cell_value(row.get("list_type")),
                _xlsx_cell_value(row.get("model")),
                _xlsx_cell_value(row.get("field")),
                _xlsx_cell_value(row.get("old_value")),
                _xlsx_cell_value(row.get("new_value")),
                _xlsx_cell_value(row.get("source_url")),
                _xlsx_cell_value(row.get("evidence_snippet")),
                _xlsx_cell_value(row.get("snapshot_hash")),
                _xlsx_cell_value(row.get("run_id")),
                _xlsx_cell_value(row.get("reason")),
                _xlsx_cell_value(_candidate_text(row)),
            ]
        )
    for column, width in {
        "A": 20,
        "B": 10,
        "C": 26,
        "D": 18,
        "E": 18,
        "F": 22,
        "G": 70,
        "H": 44,
        "I": 66,
        "J": 20,
        "K": 42,
        "L": 44,
    }.items():
        worksheet.column_dimensions[column].width = width


def _write_recall_gaps(
    worksheet: Any,
    recall_gaps: list[dict[str, Any]],
) -> None:
    worksheet.append(list(RECALL_GAP_HEADERS))
    for row in recall_gaps:
        worksheet.append(
            [
                _xlsx_cell_value(row.get("list_type")),
                _xlsx_cell_value(row.get("model")),
                _xlsx_cell_value(row.get("source_url")),
                _xlsx_cell_value(row.get("batch_id")),
                _xlsx_cell_value(row.get("row_number")),
                _xlsx_cell_value(row.get("reason")),
                _xlsx_cell_value(row.get("candidate_suggestion")),
                _xlsx_cell_value(row.get("run_id")),
            ]
        )
    for column, width in {
        "A": 10,
        "B": 26,
        "C": 70,
        "D": 24,
        "E": 12,
        "F": 32,
        "G": 40,
        "H": 20,
    }.items():
        worksheet.column_dimensions[column].width = width


def _write_summary(worksheet: Any, summary: dict[str, Any]) -> None:
    worksheet.append(["Task 9A Catalog Change Report"])
    worksheet.append(["Key", "Value"])
    written: set[str] = set()
    for key in _SUMMARY_KEYS:
        if key not in summary:
            continue
        written.add(key)
        worksheet.append([key, _xlsx_cell_value(summary.get(key))])
    for key in sorted(set(summary) - written):
        worksheet.append([key, _xlsx_cell_value(summary.get(key))])
    worksheet.append([])
    worksheet.append(
        [
            "note",
            "Deterministic, evidence-based report. new_product rows are "
            "proposals only; nothing is auto-published and uploaded "
            "reference lists are never modified.",
        ]
    )
    worksheet.column_dimensions["A"].width = 46
    worksheet.column_dimensions["B"].width = 96


def _normalize_xlsx_bytes(content: bytes) -> bytes:
    """Make XLSX zip metadata and core timestamps deterministic."""
    source = zipfile.ZipFile(BytesIO(content), "r")
    output = BytesIO()
    try:
        with zipfile.ZipFile(
            output,
            "w",
            compression=zipfile.ZIP_DEFLATED,
        ) as target:
            for name in sorted(source.namelist()):
                data = source.read(name)
                if name == "docProps/core.xml":
                    data = _CREATED_RE.sub(
                        lambda match: match.group(1) + _FIXED_CORE_TIMESTAMP + match.group(4),
                        data,
                    )
                    data = _MODIFIED_RE.sub(
                        lambda match: match.group(1) + _FIXED_CORE_TIMESTAMP + match.group(4),
                        data,
                    )
                info = zipfile.ZipInfo(name, date_time=_FIXED_ZIP_TIME)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.create_system = 3
                info.external_attr = 0o600 << 16
                target.writestr(info, data)
    finally:
        source.close()
    return output.getvalue()


def build_catalog_report_xlsx(
    findings: list[dict[str, Any]],
    summary: dict[str, Any],
    recall_gaps: list[dict[str, Any]] | None = None,
) -> bytes:
    """Build a byte-deterministic XLSX change report."""
    workbook = _create_workbook()
    workbook.properties.creator = "AMD MasterList Automation"
    workbook.properties.created = _FIXED_TIMESTAMP
    workbook.properties.modified = _FIXED_TIMESTAMP
    findings_sheet = workbook.active
    findings_sheet.title = FINDINGS_SHEET
    _write_findings(findings_sheet, findings)
    summary_sheet = workbook.create_sheet(title=SUMMARY_SHEET)
    _write_summary(summary_sheet, summary)
    gaps_sheet = workbook.create_sheet(title=RECALL_GAPS_SHEET)
    _write_recall_gaps(gaps_sheet, list(recall_gaps or []))
    buffer = BytesIO()
    workbook.save(buffer)
    return _normalize_xlsx_bytes(buffer.getvalue())


def report_sha256(content: bytes) -> str:
    return sha256(content).hexdigest()


def write_catalog_report(
    output_path: str | Path,
    findings: list[dict[str, Any]],
    summary: dict[str, Any],
    recall_gaps: list[dict[str, Any]] | None = None,
) -> tuple[Path, str]:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    content = build_catalog_report_xlsx(
        findings,
        summary,
        recall_gaps,
    )
    path.write_bytes(content)
    return path, report_sha256(content)


__all__ = [
    "FINDINGS_SHEET",
    "RECALL_GAP_HEADERS",
    "RECALL_GAPS_SHEET",
    "REPORT_HEADERS",
    "SUMMARY_SHEET",
    "build_catalog_report_xlsx",
    "report_sha256",
    "write_catalog_report",
]
