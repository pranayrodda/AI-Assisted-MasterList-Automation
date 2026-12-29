"""AWS EC2 instanceType adapter using the official AWS Price List Bulk API.

Streams regional AmazonEC2 ``index.csv`` over HTTPS without loading 300 MB+
files into memory, enforces the existing official-domain allowlist, public
DNS IP pinning, per-domain rate limiting, redirect validation, and bounded
scanning, and requires NO AWS IAM credentials.

Semantic guardrails:
- Exact 21-column ``MasterList_v3_instanceType`` schema preserved.
- ``Family`` is NEVER populated from AWS ``Instance Family`` ("General purpose").
- ``No.ofCores`` is NEVER populated from AWS ``vCPU`` count.
- ``CPUMaxMHz`` is ONLY populated from explicit max-boost wording ("Up to X GHz"),
  never sustained/all-core frequencies.
- ``Architecture`` normalizes ``arm64`` / ``x86-64`` only from explicit evidence.
- ``CPUModel`` uses exact SKU extraction only (never inferred from family).
- Enrichment from the CPU MasterList requires an exact, unambiguous ``CPUModel``
  match; otherwise the row is marked ``SME_REQUIRED``.
"""

from __future__ import annotations

import csv
import hashlib
import http.client
import io
import json
import re
import ssl
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, TextIO
from urllib.parse import urljoin, urlsplit

from pymongo.database import Database

from .config import Settings
from .masterlist_upload_store import UPLOAD_ENTRIES_COLLECTION
from .source_fetching import (
    MAX_REDIRECTS,
    SourceFetchError,
    _PinnedHTTPSConnection,
    _REDIRECT_STATUSES,
    _validate_public_addresses,
    resolve_public_addresses,
    validate_source_url,
)
from .spec_extraction.units import clean_display_text, normalize_text


LIST_TYPE_INSTANCE = "Cloud instance"
CATEGORY_INSTANCE_TYPE = "instanceType"
AWS_REPORT_VERSION = "aws-ec2-pricelist-v1"
DEFAULT_AWS_PRICING_HOST = "pricing.us-east-1.amazonaws.com"

INSTANCE_TYPE_COLUMNS: tuple[str, ...] = (
    "instanceType",
    "CPUModel",
    "CloudProvider",
    "Family",
    "Architecture",
    "SMTSupport",
    "No.ofCores",
    "CPUMaxMHz",
    "L3Cache",
    "Model",
    "Microarchitecture",
    "Technology",
    "CPUManufacturer",
    "LaunchDate",
    "L1dCache",
    "L1iCache",
    "L2Cache",
    "MemoryChannels",
    "SystemMemoryType",
    "CPUSocket",
    "Source URL",
)

# Fields that may be enriched ONLY via an exact, unambiguous CPUModel match.
CPU_ENRICHABLE_COLUMNS: tuple[str, ...] = (
    "Family",
    "SMTSupport",
    "No.ofCores",
    "CPUMaxMHz",
    "L3Cache",
    "Microarchitecture",
    "Technology",
    "LaunchDate",
    "L1dCache",
    "L1iCache",
    "L2Cache",
    "MemoryChannels",
    "SystemMemoryType",
    "CPUSocket",
)

_SKU_EXPLICIT_RE = re.compile(
    r"\b(?:EPYC|Xeon(?:\s+(?:Platinum|Gold|Silver|Bronze))?)\s+"
    r"([0-9][A-Za-z0-9]{2,5})\b",
    re.IGNORECASE,
)
_MAX_BOOST_GHZ_RE = re.compile(
    r"up\s+to\s+([0-9]+(?:\.[0-9]+)?)\s*(GHz|MHz)",
    re.IGNORECASE,
)
_RATE_LOCK = threading.Lock()
_LAST_HOST_REQUEST: dict[str, float] = {}


@dataclass(frozen=True)
class AwsExtractionResult:
    source_url: str
    retrieved_at: str
    rows_scanned: int
    instances: list[dict[str, str]]
    evidence_by_instance: dict[str, dict[str, dict[str, Any]]]
    identity_status: dict[str, str]
    findings: list[dict[str, Any]]
    metrics: dict[str, Any]
    run_id: str
    recall_gaps: list[dict[str, Any]] = field(default_factory=list)


def default_aws_ec2_csv_url(region: str = "us-east-1") -> str:
    safe_region = re.sub(r"[^a-z0-9-]", "", (region or "us-east-1").casefold()) or "us-east-1"
    return f"https://{DEFAULT_AWS_PRICING_HOST}/offers/v1.0/aws/AmazonEC2/current/{safe_region}/index.csv"


def extract_explicit_cpu_sku(physical_processor: str) -> str:
    """Return exact SKU token only when AWS literally names it; never infer."""
    text = clean_display_text(physical_processor or "")
    if not text:
        return ""
    # Reject generic family descriptions like "Intel Xeon Scalable (Sapphire Rapids)"
    match = _SKU_EXPLICIT_RE.search(text)
    if not match:
        return ""
    candidate = match.group(1).upper()
    # Must contain at least one digit to be a SKU token.
    if not any(ch.isdigit() for ch in candidate):
        return ""
    return candidate


def extract_max_boost_mhz(clock_speed: str) -> str:
    """Return MHz ONLY when AWS explicitly states max boost ("Up to X GHz").

    Sustained/all-core clock strings like "2.5 GHz" return "" to avoid
    conflating sustained clock with maximum boost frequency.
    """
    match = _MAX_BOOST_GHZ_RE.search(clock_speed or "")
    if not match:
        return ""
    value = float(match.group(1))
    if match.group(2).casefold() == "ghz":
        value *= 1000.0
    mhz = int(round(value))
    return str(mhz) if mhz > 0 else ""


def extract_manufacturer(physical_processor: str) -> str:
    low = (physical_processor or "").casefold()
    if "amd" in low:
        return "AMD"
    if "intel" in low:
        return "Intel"
    if "graviton" in low or "aws" in low:
        return "Amazon"
    return ""


def normalize_aws_architecture(processor_arch: str, physical_processor: str) -> str:
    """Normalize arm64 / x86-64 only from explicit source evidence."""
    arch_low = (processor_arch or "").casefold()
    proc_low = (physical_processor or "").casefold()
    if "arm64" in arch_low or "aarch64" in arch_low:
        return "arm64"
    if "64-bit" in arch_low:
        if "graviton" in proc_low or "arm" in proc_low:
            return "arm64"
        if "amd" in proc_low or "intel" in proc_low:
            return "x86-64"
    return ""


def _parse_csv_stream(
    stream: TextIO,
    *,
    max_rows_scanned: int,
    max_instances: int,
) -> tuple[list[dict[str, str]], int]:
    """Stream AWS Price List CSV rows with bounded scan and deduplication.

    Skips AWS's 5 metadata preamble lines if the first line is not the CSV
    header containing ``Instance Type``.
    """
    first_pos_lines: list[str] = []
    header_line: str | None = None
    for _ in range(10):
        line = stream.readline()
        if not line:
            break
        if "Instance Type" in line and "Product Family" in line:
            header_line = line
            break
        first_pos_lines.append(line)
    if header_line is None:
        return [], 0

    def _row_iter() -> Iterable[str]:
        yield header_line
        for line in stream:
            yield line

    reader = csv.DictReader(_row_iter())
    collected: dict[str, dict[str, str]] = {}
    scanned = 0
    for raw_row in reader:
        scanned += 1
        if scanned > max_rows_scanned:
            break
        if (raw_row.get("Product Family") or "").strip() != "Compute Instance":
            continue
        it = (raw_row.get("Instance Type") or "").strip()
        if not it:
            continue
        key = it.casefold()
        if key in collected:
            continue
        tenancy = (raw_row.get("Tenancy") or "").strip()
        if tenancy and tenancy != "Shared":
            continue
        collected[key] = {k: (v or "").strip() for k, v in raw_row.items() if k}
        if len(collected) >= max_instances:
            break
    rows = [collected[k] for k in sorted(collected)]
    return rows, scanned


def _load_cpu_enrichment_index(database: Database) -> dict[str, list[dict[str, Any]]]:
    """Index CPU MasterList reference entries by exact normalized CPUModel SKU."""
    index: dict[str, list[dict[str, Any]]] = {}
    for doc in database[UPLOAD_ENTRIES_COLLECTION].find({"list_type": "CPU"}):
        fields = doc.get("original_fields") or {}
        sku = str(fields.get("CPUModel") or doc.get("product_key") or "").strip()
        if not sku:
            continue
        index.setdefault(sku.casefold(), []).append(fields)
    return index


def load_aws_instancetype_reference_entries(database: Database) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for doc in database[UPLOAD_ENTRIES_COLLECTION].find({"list_type": LIST_TYPE_INSTANCE}):
        fields = doc.get("original_fields") or {}
        if str(fields.get("CloudProvider") or "").strip().casefold() != "aws":
            continue
        entries.append(dict(doc))
    entries.sort(
        key=lambda e: (
            str((e.get("original_fields") or {}).get("instanceType") or "").casefold(),
            int(e.get("row_number") or 0),
        )
    )
    return entries


def extract_instance_rows_from_csv_rows(
    aws_rows: list[dict[str, str]],
    *,
    source_url: str,
    retrieved_at: str,
    cpu_index: dict[str, list[dict[str, Any]]] | None = None,
) -> tuple[list[dict[str, str]], dict[str, dict[str, dict[str, Any]]], dict[str, str]]:
    """Map streamed AWS CSV rows into exact 21-column MasterList schema."""
    instances: list[dict[str, str]] = []
    evidence_by_it: dict[str, dict[str, dict[str, Any]]] = {}
    identity_status: dict[str, str] = {}
    cpu_lookup = cpu_index or {}

    for aws in aws_rows:
        it = (aws.get("Instance Type") or "").strip()
        if not it:
            continue
        row_hash = hashlib.sha256(
            json.dumps(aws, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        raw_proc = (aws.get("Physical Processor") or "").strip()
        raw_clk = (aws.get("Clock Speed") or "").strip()
        raw_arch = (aws.get("Processor Architecture") or "").strip()
        raw_vcpu = (aws.get("vCPU") or "").strip()
        raw_fam = (aws.get("Instance Family") or "").strip()

        sku = extract_explicit_cpu_sku(raw_proc)
        mfr = extract_manufacturer(raw_proc)
        arch = normalize_aws_architecture(raw_arch, raw_proc)
        boost_mhz = extract_max_boost_mhz(raw_clk)

        row: dict[str, str] = {col: "" for col in INSTANCE_TYPE_COLUMNS}
        ev: dict[str, dict[str, Any]] = {}

        def record(col: str, val: str, source_type: str, field_name: str, raw_val: str, url: str, note: str = "") -> None:
            row[col] = val
            ev[col] = {
                "value": val,
                "source_type": source_type,
                "aws_field": field_name,
                "raw_value": raw_val,
                "source_url": url,
                "retrieved_at": retrieved_at,
                "row_sha256": row_hash,
                "note": note,
            }

        record("instanceType", it, "aws_price_list_bulk", "Instance Type", it, source_url)
        record("CloudProvider", "AWS", "aws_price_list_bulk", "OfferCode", "AmazonEC2", source_url)
        record("Source URL", source_url, "aws_price_list_bulk", "Bulk CSV URL", source_url, source_url)
        if sku:
            record("CPUModel", sku, "aws_price_list_bulk", "Physical Processor", raw_proc, source_url)
        if arch:
            record("Architecture", arch, "aws_price_list_bulk", "Processor Architecture", f"{raw_arch} | {raw_proc}", source_url)
        if mfr:
            record("CPUManufacturer", mfr, "aws_price_list_bulk", "Physical Processor", raw_proc, source_url)
        if raw_proc:
            record("Model", raw_proc, "aws_price_list_bulk", "Physical Processor", raw_proc, source_url)
        if boost_mhz:
            record("CPUMaxMHz", boost_mhz, "aws_price_list_bulk", "Clock Speed", raw_clk, source_url)
        elif raw_clk:
            ev["CPUMaxMHz"] = {
                "value": "",
                "source_type": "aws_price_list_bulk",
                "aws_field": "Clock Speed",
                "raw_value": raw_clk,
                "source_url": source_url,
                "retrieved_at": retrieved_at,
                "row_sha256": row_hash,
                "note": "sustained_or_non_boost_clock_not_mapped",
            }
        # Record explicitly why AWS Instance Family and vCPU are not mapped.
        if raw_fam:
            ev["Family"] = {
                "value": "",
                "source_type": "aws_price_list_bulk",
                "aws_field": "Instance Family",
                "raw_value": raw_fam,
                "source_url": source_url,
                "retrieved_at": retrieved_at,
                "row_sha256": row_hash,
                "note": "aws_instance_family_not_cpu_codename",
            }
        if raw_vcpu:
            ev["No.ofCores"] = {
                "value": "",
                "source_type": "aws_price_list_bulk",
                "aws_field": "vCPU",
                "raw_value": raw_vcpu,
                "source_url": source_url,
                "retrieved_at": retrieved_at,
                "row_sha256": row_hash,
                "note": "aws_vcpu_not_physical_socket_cores",
            }

        # Exact, unambiguous CPU MasterList enrichment ONLY.
        matches = cpu_lookup.get(sku.casefold(), []) if sku else []
        if sku and len(matches) == 1:
            cpu_ref = matches[0]
            cpu_url = str(cpu_ref.get("Source URL") or "")
            for col in CPU_ENRICHABLE_COLUMNS:
                if row[col]:
                    continue
                cpu_val = str(cpu_ref.get(col) or "").strip()
                if cpu_val:
                    record(
                        col,
                        cpu_val,
                        "cpu_masterlist_enrichment",
                        f"CPUModel:{sku}.{col}",
                        cpu_val,
                        cpu_url or source_url,
                        note="exact_cpu_sku_match",
                    )
            identity_status[it] = "EXACT_MATCH_ENRICHED"
        elif sku and len(matches) > 1:
            identity_status[it] = "SME_REQUIRED"
        elif sku:
            identity_status[it] = "SKU_NOT_IN_CPU_MASTERLIST"
        else:
            identity_status[it] = "SME_REQUIRED"

        instances.append(row)
        evidence_by_it[it] = ev

    instances.sort(key=lambda r: (r["instanceType"].casefold(), r["instanceType"]))
    return instances, evidence_by_it, identity_status


def compare_aws_instances(
    instances: list[dict[str, str]],
    evidence_by_it: dict[str, dict[str, dict[str, Any]]],
    identity_status: dict[str, str],
    reference_entries: list[dict[str, Any]],
    *,
    source_url: str,
) -> tuple[list[dict[str, Any]], dict[str, Any], str]:
    """Compare extracted AWS instances with existing MasterList v3 AWS rows."""
    ref_by_it: dict[str, dict[str, Any]] = {}
    for entry in reference_entries:
        orig = entry.get("original_fields") or {}
        it = str(orig.get("instanceType") or "").strip()
        if it and it.casefold() not in ref_by_it:
            ref_by_it[it.casefold()] = orig

    findings: list[dict[str, Any]] = []
    matched = 0
    new_count = 0
    changed_count = 0
    verified_count = 0
    sme_required_count = 0

    for row in instances:
        it = row["instanceType"]
        id_status = identity_status.get(it, "SME_REQUIRED")
        if id_status == "SME_REQUIRED":
            sme_required_count += 1
        row_ev = evidence_by_it.get(it, {})
        snap_hash = str((row_ev.get("instanceType") or {}).get("row_sha256") or "")
        ref = ref_by_it.get(it.casefold())
        if ref is None:
            new_count += 1
            snippet = f"Instance Type={it} | Physical Processor={row.get('Model', '')} | Architecture={row.get('Architecture', '')}"
            findings.append(
                {
                    "category": "new_product",
                    "list_type": LIST_TYPE_INSTANCE,
                    "model": it,
                    "field": "instanceType",
                    "old_value": "",
                    "new_value": it,
                    "source_url": source_url,
                    "evidence_snippet": snippet,
                    "snapshot_hash": snap_hash,
                    "run_id": "",
                    "reason": "no_exact_instance_type_in_reference_list",
                    "candidate_suggestions": [],
                }
            )
            continue

        matched += 1
        for col in INSTANCE_TYPE_COLUMNS:
            if col == "Source URL":
                continue
            bv = str(row.get(col) or "").strip()
            rv = str(ref.get(col) or "").strip()
            if not bv:
                continue
            col_ev = row_ev.get(col) or {}
            snippet = f"{col_ev.get('aws_field', col)}={col_ev.get('raw_value', bv)}"
            if not rv or normalize_text(bv) == normalize_text(rv):
                verified_count += 1
                findings.append(
                    {
                        "category": "existing_verified",
                        "list_type": LIST_TYPE_INSTANCE,
                        "model": it,
                        "field": col,
                        "old_value": rv,
                        "new_value": bv,
                        "source_url": str(col_ev.get("source_url") or source_url),
                        "evidence_snippet": snippet,
                        "snapshot_hash": snap_hash,
                        "run_id": "",
                        "reason": "values_match" if rv else "reference_blank",
                        "candidate_suggestions": [],
                    }
                )
            else:
                changed_count += 1
                findings.append(
                    {
                        "category": "existing_changed",
                        "list_type": LIST_TYPE_INSTANCE,
                        "model": it,
                        "field": col,
                        "old_value": rv,
                        "new_value": bv,
                        "source_url": str(col_ev.get("source_url") or source_url),
                        "evidence_snippet": snippet,
                        "snapshot_hash": snap_hash,
                        "run_id": "",
                        "reason": "values_differ",
                        "candidate_suggestions": [],
                    }
                )

    run_payload = json.dumps(
        {
            "version": AWS_REPORT_VERSION,
            "source_url": source_url,
            "instances": instances,
            "findings": findings,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    run_id = "aws-run-" + hashlib.sha256(run_payload).hexdigest()[:16]
    for f in findings:
        f["run_id"] = run_id

    total_ref = len(ref_by_it)
    recall = round(matched / total_ref, 6) if total_ref else None
    metrics: dict[str, Any] = {
        "run_id": run_id,
        "report_version": AWS_REPORT_VERSION,
        "products_discovered": len(instances),
        "matched_to_existing": matched,
        "existing_verified": verified_count,
        "existing_changed": changed_count,
        "new_product_proposals": new_count,
        "unverifiable": sme_required_count,
        "sme_required": sme_required_count,
        "findings": len(findings),
        "reference_entries_total": total_ref,
        "reference_entries_matched": matched,
        "recall": recall,
        "recall_display": f"{matched}/{total_ref} ({recall * 100:.2f}%)" if recall is not None else "0/0",
        "recall_gaps": max(total_ref - matched, 0),
    }
    return findings, metrics, run_id


class AwsEc2Adapter:
    """Streaming official AWS EC2 Price List Bulk CSV adapter."""

    def __init__(
        self,
        settings: Settings,
        *,
        resolver: Callable[[str, int], list[str]] = resolve_public_addresses,
        stream_opener: Callable[[str], TextIO] | None = None,
    ) -> None:
        self.settings = settings
        self.resolver = resolver
        self._stream_opener = stream_opener

    def _rate_limit(self, hostname: str) -> None:
        with _RATE_LOCK:
            now = time.monotonic()
            wait = self.settings.source_fetch_rate_limit_seconds - (
                now - _LAST_HOST_REQUEST.get(hostname, 0.0)
            )
            if wait > 0:
                time.sleep(wait)
            _LAST_HOST_REQUEST[hostname] = time.monotonic()

    def _open_csv_stream(self, url: str) -> tuple[str, TextIO, Any]:
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            validated = validate_source_url(current, self.settings.official_source_domains)
            if self._stream_opener is not None:
                return validated.canonical_url, self._stream_opener(validated.canonical_url), None
            addresses = self.resolver(validated.hostname, 443)
            _validate_public_addresses(addresses)
            self._rate_limit(validated.hostname)
            conn = _PinnedHTTPSConnection(
                validated.hostname,
                addresses[0],
                timeout=self.settings.source_fetch_timeout_seconds,
                context=ssl.create_default_context(),
            )
            try:
                path = urlsplit(validated.canonical_url).path or "/"
                conn.request(
                    "GET",
                    path,
                    headers={
                        "Host": validated.hostname,
                        "User-Agent": self.settings.catalog_user_agent,
                        "Accept": "text/csv,*/*",
                        "Accept-Encoding": "identity",
                        "Connection": "close",
                    },
                )
                resp = conn.getresponse()
                if resp.status in _REDIRECT_STATUSES:
                    loc = resp.getheader("Location")
                    conn.close()
                    if not loc:
                        raise SourceFetchError("invalid_redirect", resp.status)
                    current = urljoin(validated.canonical_url, loc)
                    continue
                if resp.status != 200:
                    status = resp.status
                    conn.close()
                    raise SourceFetchError(f"http_{status}", status)
                wrapper = io.TextIOWrapper(resp, encoding="utf-8", errors="replace", newline="")
                return validated.canonical_url, wrapper, conn
            except SourceFetchError:
                raise
            except (OSError, http.client.HTTPException, ssl.SSLError, TimeoutError):
                conn.close()
                raise SourceFetchError("network_error") from None
        raise SourceFetchError("too_many_redirects")

    def run(
        self,
        database: Database,
        *,
        source_url: str | None = None,
        max_instances: int | None = None,
        max_rows_scanned: int | None = None,
    ) -> AwsExtractionResult:
        target_url = (
            source_url
            or self.settings.aws_ec2_pricing_url
            or default_aws_ec2_csv_url(self.settings.aws_ec2_pricing_region)
        )
        retrieved_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        final_url, stream, conn = self._open_csv_stream(target_url)
        try:
            aws_rows, scanned = _parse_csv_stream(
                stream,
                max_rows_scanned=max_rows_scanned or self.settings.aws_ec2_max_rows_scanned,
                max_instances=max_instances or self.settings.aws_ec2_max_instances,
            )
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:  # noqa: BLE001
                    pass

        cpu_index = _load_cpu_enrichment_index(database)
        instances, evidence_by_it, identity_status = extract_instance_rows_from_csv_rows(
            aws_rows,
            source_url=final_url,
            retrieved_at=retrieved_at,
            cpu_index=cpu_index,
        )
        ref_entries = load_aws_instancetype_reference_entries(database)
        findings, metrics, run_id = compare_aws_instances(
            instances,
            evidence_by_it,
            identity_status,
            ref_entries,
            source_url=final_url,
        )
        metrics["rows_scanned"] = scanned
        return AwsExtractionResult(
            source_url=final_url,
            retrieved_at=retrieved_at,
            rows_scanned=scanned,
            instances=instances,
            evidence_by_instance=evidence_by_it,
            identity_status=identity_status,
            findings=findings,
            metrics=metrics,
            run_id=run_id,
        )


__all__ = [
    "AWS_REPORT_VERSION",
    "AwsEc2Adapter",
    "AwsExtractionResult",
    "CATEGORY_INSTANCE_TYPE",
    "CPU_ENRICHABLE_COLUMNS",
    "DEFAULT_AWS_PRICING_HOST",
    "INSTANCE_TYPE_COLUMNS",
    "LIST_TYPE_INSTANCE",
    "compare_aws_instances",
    "default_aws_ec2_csv_url",
    "extract_explicit_cpu_sku",
    "extract_instance_rows_from_csv_rows",
    "extract_manufacturer",
    "extract_max_boost_mhz",
    "load_aws_instancetype_reference_entries",
    "normalize_aws_architecture",
]
