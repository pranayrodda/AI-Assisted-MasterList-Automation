from __future__ import annotations

import json
import re
import zipfile
import zlib
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from xml.etree import ElementTree

from .synthetic_data.data_dictionary import (
    read_worksheet_names_from_bytes,
    read_worksheet_rows_from_bytes,
)


MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_XLSX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
MAX_XLSX_MEMBERS = 1000
MAX_COLUMN_COUNT = 512
MAX_IDENTIFIER_COUNT = 5000
MAX_SOURCE_URL_COUNT = 1000
MAX_METADATA_VALUE_LENGTH = 2048
MAX_VALIDATION_ERRORS = 1000
UPLOAD_BATCH_DATABASE = "masterlist_automation_poc"
UPLOAD_BATCH_COLLECTION = "masterlist_upload_batches"

_LIST_TYPES = {
    "cpu": "CPU",
    "cpumodel": "CPU",
    "processor": "CPU",
    "processors": "CPU",
    "cloudinstance": "Cloud instance",
    "instance": "Cloud instance",
    "instancetype": "Cloud instance",
    "oemserver": "OEM server",
    "server": "OEM server",
    "serveroem": "OEM server",
    "gpu": "GPU",
    "gpumodel": "GPU",
    "os": "OS",
    "osdata": "OS",
    "operatingsystem": "OS",
    "operatingsystems": "OS",
}

_REQUIRED_HEADER_GROUPS: dict[str, dict[str, tuple[str, ...]]] = {
    "CPU": {
        "CPUModel": ("cpumodel",),
        "Family": ("family",),
        "Model": ("model",),
        "CPUManufacturer": ("cpumanufacturer",),
    },
    "Cloud instance": {
        "instanceType": ("instancetype",),
        "CPUModel": ("cpumodel",),
        "CloudProvider": ("cloudprovider",),
        "Family": ("family",),
    },
    "OEM server": {
        "Manufacturer": ("manufacturer",),
        "Model": ("model",),
    },
    "GPU": {
        "GPUModel": ("gpumodel", "model"),
        "Manufacturer": ("gpumanufacturer", "manufacturer", "vendor"),
    },
    "OS": {
        "CanonicalValue": (
            "canonicalvalueenum",
            "canonicalvalue",
            "oscanonicalvalue",
        ),
    },
}

_PRODUCT_IDENTIFIER_GROUPS = {
    "CPU": (("cpumodel",),),
    "Cloud instance": (("instancetype",),),
    "OEM server": (("model",),),
    "GPU": (("gpumodel", "model"),),
    "OS": (("canonicalvalueenum", "canonicalvalue", "oscanonicalvalue"),),
}
_SOURCE_URL_HEADERS = {
    "sourceurl",
    "officialurl",
    "producturl",
    "url",
}


@dataclass
class ParsedMasterList:
    list_type: str | None = None
    row_count: int = 0
    column_names: list[str] = field(default_factory=list)
    product_identifiers: list[str] = field(default_factory=list)
    source_urls: list[str] = field(default_factory=list)
    validation_errors: list[str] = field(default_factory=list)
    rows: list[dict[str, Any]] = field(default_factory=list)


def normalize_header(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.casefold())


def canonical_list_type(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    key = normalize_header(value)
    return _LIST_TYPES.get(key)


def safe_upload_filename(filename: str | None) -> str:
    normalized = (filename or "upload").replace("\\", "/")
    return (PurePosixPath(normalized).name or "upload")[:255]


def product_key_for_row(list_type: str, row: dict[str, Any]) -> str | None:
    for group in _PRODUCT_IDENTIFIER_GROUPS[list_type]:
        for alias in group:
            for key, value in row.items():
                if normalize_header(str(key)) == alias and _valid_cell_value(value):
                    return str(value)
    return None


def source_url_for_row(row: dict[str, Any]) -> str | None:
    for key, value in row.items():
        if (
            normalize_header(str(key)) in _SOURCE_URL_HEADERS
            and isinstance(value, str)
            and value.strip()
        ):
            return value
    return None


def _xlsx_package_error(content: bytes) -> str | None:
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            members = archive.infolist()
            if len(members) > MAX_XLSX_MEMBERS:
                return "xlsx_contains_too_many_entries"
            if sum(member.file_size for member in members) > MAX_XLSX_UNCOMPRESSED_BYTES:
                return "xlsx_expands_beyond_allowed_size"
            required = {
                "xl/workbook.xml",
                "xl/_rels/workbook.xml.rels",
            }
            if not required.issubset(archive.namelist()):
                return "invalid_xlsx_structure"
            for name in required:
                if b"<!DOCTYPE" in archive.read(name).upper():
                    return "invalid_xlsx_structure"
    except (
        OSError,
        RuntimeError,
        NotImplementedError,
        zipfile.BadZipFile,
        ElementTree.ParseError,
        KeyError,
        zlib.error,
    ):
        return "invalid_xlsx_structure"
    return None


def _infer_type_from_headers(headers: list[str]) -> str | None:
    normalized = {normalize_header(header) for header in headers if header}
    candidates = []
    for list_type, groups in _REQUIRED_HEADER_GROUPS.items():
        if all(any(alias in normalized for alias in aliases) for aliases in groups.values()):
            candidates.append(list_type)
    return candidates[0] if len(candidates) == 1 else None


def _resolve_xlsx_sheet(
    content: bytes,
    sheet_names: list[str],
    requested_type: str | None,
) -> tuple[str | None, str | None]:
    named_types = [
        (sheet_name, canonical_list_type(sheet_name))
        for sheet_name in sheet_names
        if canonical_list_type(sheet_name) is not None
    ]
    distinct_named_types = {list_type for _, list_type in named_types}
    if len(distinct_named_types) > 1:
        return None, "multiple_masterlist_types_in_workbook"

    if requested_type:
        matching_names = [
            sheet_name
            for sheet_name, list_type in named_types
            if list_type == requested_type
        ]
        if len(matching_names) == 1:
            return matching_names[0], None
        if len(matching_names) > 1:
            return None, "multiple_sheets_for_masterlist_type"
        if named_types:
            return None, "masterlist_type_mismatch"
        if len(sheet_names) == 1:
            return sheet_names[0], None

    elif named_types:
        if len(named_types) == 1:
            return named_types[0][0], None
        return None, "multiple_sheets_for_masterlist_type"

    inferred: list[tuple[str, str]] = []
    try:
        for sheet_name in sheet_names:
            rows = read_worksheet_rows_from_bytes(content, sheet_name)
            if not rows:
                continue
            list_type = _infer_type_from_headers(rows[0])
            if list_type:
                inferred.append((sheet_name, list_type))
    except (
        OSError,
        RuntimeError,
        NotImplementedError,
        zipfile.BadZipFile,
        ElementTree.ParseError,
        KeyError,
        ValueError,
        IndexError,
        zlib.error,
    ):
        return None, "invalid_xlsx_structure"

    if requested_type:
        matches = [name for name, list_type in inferred if list_type == requested_type]
        if len(matches) == 1:
            return matches[0], None
        if len(matches) > 1:
            return None, "multiple_sheets_for_masterlist_type"
        return None, "masterlist_type_not_found"

    distinct_inferred_types = {list_type for _, list_type in inferred}
    if len(distinct_inferred_types) > 1:
        return None, "multiple_masterlist_types_in_workbook"
    if len(inferred) == 1:
        return inferred[0][0], None
    if len(sheet_names) == 1:
        return sheet_names[0], None
    return None, "masterlist_type_not_found"


def _valid_cell_value(value: Any) -> bool:
    return (
        isinstance(value, str)
        and bool(value.strip())
    ) or (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
    )


def _safe_source_url(value: Any) -> tuple[str | None, bool]:
    if not isinstance(value, str) or not value.strip():
        return None, False
    try:
        parsed = urlsplit(value.strip())
        if (
            parsed.scheme.casefold() not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            return None, True
        safe_url = urlunsplit(
            (parsed.scheme, parsed.netloc, parsed.path, "", "")
        )
    except ValueError:
        return None, True
    return safe_url, False


def _validate_rows(
    result: ParsedMasterList,
    rows: list[dict[str, Any]],
    columns: list[str],
) -> None:
    result.row_count = len(rows)

    def add_error(error: str) -> None:
        if len(result.validation_errors) < MAX_VALIDATION_ERRORS:
            result.validation_errors.append(error)
        elif len(result.validation_errors) == MAX_VALIDATION_ERRORS:
            result.validation_errors.append("additional_validation_errors_omitted")

    result.column_names = [
        column[:MAX_METADATA_VALUE_LENGTH]
        for column in columns[:MAX_COLUMN_COUNT]
    ]
    if len(columns) > MAX_COLUMN_COUNT:
        add_error("too_many_columns")
    if any(len(column) > MAX_METADATA_VALUE_LENGTH for column in columns):
        add_error("column_name_too_long")
    if not rows:
        add_error("no_data_rows")
        return

    groups = _REQUIRED_HEADER_GROUPS[result.list_type or ""]
    normalized_columns = [normalize_header(column) for column in columns]
    if len(normalized_columns) != len(set(normalized_columns)):
        add_error("duplicate_column_names")

    for canonical_name, aliases in groups.items():
        if not any(alias in normalized_columns for alias in aliases):
            add_error(f"missing_required_column:{canonical_name}")

    identifier_groups = _PRODUCT_IDENTIFIER_GROUPS[result.list_type or ""]
    identifiers: list[str] = []
    source_urls: list[str] = []
    seen_identifiers: set[str] = set()
    seen_urls: set[str] = set()
    for row_number, row in enumerate(rows, start=2):
        normalized_row = {
            normalize_header(str(key)): value
            for key, value in row.items()
            if isinstance(key, str)
        }
        for canonical_name, aliases in groups.items():
            value = next(
                (normalized_row[alias] for alias in aliases if alias in normalized_row),
                None,
            )
            if not _valid_cell_value(value):
                add_error(f"missing_required_value:row_{row_number}:{canonical_name}")
        for aliases in identifier_groups:
            value = next(
                (normalized_row[alias] for alias in aliases if alias in normalized_row),
                None,
            )
            if _valid_cell_value(value):
                identifier = str(value).strip()
                if len(identifier) > MAX_METADATA_VALUE_LENGTH:
                    add_error(f"product_identifier_too_long:row_{row_number}")
                elif (
                    identifier not in seen_identifiers
                    and len(identifiers) < MAX_IDENTIFIER_COUNT
                ):
                    seen_identifiers.add(identifier)
                    identifiers.append(identifier)
                elif identifier not in seen_identifiers:
                    add_error("too_many_product_identifiers")
        for header, value in normalized_row.items():
            if header not in _SOURCE_URL_HEADERS or not isinstance(value, str) or not value.strip():
                continue
            safe_url, invalid_url = _safe_source_url(value)
            if invalid_url:
                add_error(f"invalid_source_url:row_{row_number}")
            elif safe_url:
                if len(safe_url) > MAX_METADATA_VALUE_LENGTH:
                    add_error(f"source_url_too_long:row_{row_number}")
                elif safe_url not in seen_urls:
                    if len(source_urls) < MAX_SOURCE_URL_COUNT:
                        seen_urls.add(safe_url)
                        source_urls.append(safe_url)
                    else:
                        add_error("too_many_source_urls")
    result.product_identifiers = identifiers
    result.source_urls = source_urls


def _rows_from_xlsx(content: bytes, sheet_name: str) -> tuple[list[dict[str, Any]], list[str]]:
    raw_rows = read_worksheet_rows_from_bytes(
        content,
        sheet_name,
        strip_values=False,
    )
    if not raw_rows:
        return [], []
    headers = [str(value) for value in raw_rows[0]]
    columns = [header for header in headers if header.strip()]
    if not columns:
        return [], []
    rows: list[dict[str, Any]] = []
    for raw_row in raw_rows[1:]:
        rows.append(
            {
                header: raw_row[index] if index < len(raw_row) else ""
                for index, header in enumerate(headers)
                if header.strip()
            }
        )
    return rows, columns


def parse_masterlist_upload(
    filename: str,
    content: bytes,
    requested_list_type: str | None = None,
) -> ParsedMasterList:
    result = ParsedMasterList()
    suffix = PurePosixPath(filename.replace("\\", "/")).suffix.casefold()
    if suffix not in {".xlsx", ".json"}:
        result.validation_errors.append("unsupported_file_extension")
        return result
    if len(content) > MAX_UPLOAD_BYTES:
        result.validation_errors.append("file_too_large")
        return result
    if not content:
        result.validation_errors.append("empty_file")
        return result

    requested_type = None
    if requested_list_type is not None:
        requested_type = canonical_list_type(requested_list_type)
        if requested_type is None:
            result.validation_errors.append("unsupported_masterlist_type")
            return result

    if suffix == ".json":
        try:
            payload = json.loads(content)
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
            result.validation_errors.append("malformed_json")
            return result
        if not isinstance(payload, dict):
            result.validation_errors.append("json_root_must_be_an_object")
            return result
        raw_payload_type = payload.get("list_type", payload.get("type"))
        payload_type = canonical_list_type(raw_payload_type)
        if raw_payload_type is not None and payload_type is None:
            result.validation_errors.append("unsupported_masterlist_type")
            return result
        if requested_type and payload_type and requested_type != payload_type:
            result.validation_errors.append("masterlist_type_mismatch")
            return result
        result.list_type = requested_type or payload_type
        if result.list_type is None:
            result.validation_errors.append("missing_or_unsupported_list_type")
        rows = payload.get("rows")
        if not isinstance(rows, list):
            result.validation_errors.append("json_rows_must_be_an_array")
            return result
        if any(not isinstance(row, dict) for row in rows):
            result.validation_errors.append("json_rows_must_be_objects")
            return result
        columns: list[str] = []
        seen_columns: set[str] = set()
        for row in rows:
            for key in row:
                if isinstance(key, str) and key not in seen_columns:
                    seen_columns.add(key)
                    columns.append(key)
        result.rows = list(rows)
        if result.list_type is not None:
            _validate_rows(result, rows, columns)
        else:
            result.row_count = len(rows)
            result.column_names = columns
            result.rows = rows
        return result

    package_error = _xlsx_package_error(content)
    if package_error:
        result.validation_errors.append(package_error)
        return result
    try:
        sheet_names = read_worksheet_names_from_bytes(content)
    except (
        OSError,
        RuntimeError,
        NotImplementedError,
        zipfile.BadZipFile,
        ElementTree.ParseError,
        KeyError,
        zlib.error,
    ):
        result.validation_errors.append("invalid_xlsx_structure")
        return result
    if not sheet_names:
        result.validation_errors.append("xlsx_has_no_worksheets")
        return result

    sheet_name, selection_error = _resolve_xlsx_sheet(
        content,
        sheet_names,
        requested_type,
    )
    if selection_error:
        result.validation_errors.append(selection_error)
        return result
    if sheet_name is None:
        result.validation_errors.append("masterlist_type_not_found")
        return result
    result.list_type = requested_type or canonical_list_type(sheet_name)
    try:
        rows, columns = _rows_from_xlsx(content, sheet_name)
    except (
        OSError,
        RuntimeError,
        NotImplementedError,
        zipfile.BadZipFile,
        ElementTree.ParseError,
        KeyError,
        ValueError,
        IndexError,
        zlib.error,
    ):
        result.validation_errors.append("invalid_xlsx_structure")
        return result
    if result.list_type is None:
        result.list_type = _infer_type_from_headers(columns)
    if result.list_type is None:
        result.validation_errors.append("missing_or_unsupported_list_type")
        result.row_count = len(rows)
        result.column_names = columns
        result.rows = rows
        return result
    result.rows = rows
    _validate_rows(result, rows, columns)
    return result
