"""Headless Task 9A run: source registry, AMD catalog discovery, XLSX report.

Deterministic and read-only with respect to uploaded reference lists: no LLM,
no production data writes, and nothing is auto-published.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app.catalog_comparison import (
    RECALL_GAP_REASONS,
    compare_catalog_products,
    load_amd_cpu_reference_entries,
)
from backend.app.catalog_discovery import (
    collect_product_evidence,
    discover_catalogs,
    make_fetcher,
    parse_catalog_urls,
)
from backend.app.catalog_report import write_catalog_report
from backend.app.catalog_run_store import (
    ensure_catalog_run_indexes,
    persist_catalog_run,
)
from backend.app.config import Settings, get_settings
from backend.app.database.mongodb import is_local_mongodb_uri
from backend.app.masterlist_uploads import UPLOAD_BATCH_DATABASE
from backend.app.source_fetching import OfficialSourceFetcher
from backend.app.source_registry import (
    ensure_source_registry_indexes,
    seed_source_registry,
    summarize_source_registry,
)


DEFAULT_OUTPUT = PROJECT_ROOT / "reports" / "catalog_change_report.xlsx"


def run_catalog_report(
    *,
    catalog_urls: list[str] | None = None,
    output_path: str | Path | None = None,
    refresh: bool = False,
    limit_products: int | None = None,
    user_agent: str | None = None,
    database: Any | None = None,
    settings: Settings | None = None,
    fetcher: OfficialSourceFetcher | None = None,
) -> dict[str, Any]:
    """Run registry seeding, catalog discovery, comparison, and XLSX writing."""
    settings = settings or get_settings()
    started_at = datetime.now(timezone.utc)
    if not is_local_mongodb_uri(settings.mongodb_uri):
        raise ValueError(
            "Task 9A catalog discovery is restricted to local MongoDB."
        )
    own_client: Any | None = None
    if database is None:
        from pymongo import MongoClient

        own_client = MongoClient(
            settings.mongodb_uri,
            serverSelectionTimeoutMS=(
                settings.mongodb_server_selection_timeout_ms
            ),
        )
        own_client.admin.command("ping")
        database = own_client[UPLOAD_BATCH_DATABASE]
    try:
        urls = (
            parse_catalog_urls(",".join(catalog_urls))
            if catalog_urls
            else parse_catalog_urls(settings.amd_epyc_catalog_urls)
        )
        ensure_source_registry_indexes(database)
        seed_source_registry(database, settings)
        active_fetcher = fetcher or make_fetcher(
            settings,
            user_agent=user_agent,
        )
        discovery = discover_catalogs(
            database,
            settings,
            urls,
            fetcher=active_fetcher,
            refresh=refresh,
        )
        evidence = collect_product_evidence(
            database,
            settings,
            discovery.products,
            fetcher=active_fetcher,
            refresh=refresh,
            limit=limit_products,
        )
        reference_entries = load_amd_cpu_reference_entries(database)
        comparison = compare_catalog_products(
            evidence,
            reference_entries,
            catalog_failures=discovery.failures,
        )
        registry_summary = summarize_source_registry(database)
        summary: dict[str, Any] = dict(comparison.metrics)
        # Fetch/reuse counters vary between runs and are intentionally kept
        # out of the report summary so identical snapshots always produce an
        # identical report hash.
        summary.update(
            {
                "catalog_urls_configured": len(urls),
                "catalog_failures": len(discovery.failures),
                "catalog_failure_details": "; ".join(
                    f"{item['catalog_url']} ({item['error_category']})"
                    for item in discovery.failures
                ),
                "source_registry_total": registry_summary["total"],
                "source_registry_allowlisted": registry_summary[
                    "allowlisted"
                ],
                "source_registry_blocked": registry_summary["blocked"],
                "source_registry_by_kind": ", ".join(
                    f"{kind}={count}"
                    for kind, count in registry_summary[
                        "by_kind"
                    ].items()
                ),
                "source_registry_by_list_type": ", ".join(
                    f"{list_type}={count}"
                    for list_type, count in registry_summary[
                        "by_list_type"
                    ].items()
                ),
            }
        )
        target = (
            Path(output_path)
            if output_path is not None
            else DEFAULT_OUTPUT
        )
        if not target.is_absolute():
            target = PROJECT_ROOT / target
        path, content_hash = write_catalog_report(
            target,
            comparison.findings,
            summary,
            comparison.recall_gaps,
        )
        finished_at = datetime.now(timezone.utc)
        run_config = {
            "catalog_urls": [str(url) for url in urls],
            "refresh": bool(refresh),
            "limit_products": limit_products,
            "user_agent": str(
                getattr(
                    active_fetcher,
                    "user_agent",
                    user_agent or settings.catalog_user_agent,
                )
            ),
        }
        report_bytes = Path(path).read_bytes()
        ensure_catalog_run_indexes(database)
        persisted = persist_catalog_run(
            database,
            run_id=comparison.metrics["run_id"],
            started_at=started_at,
            finished_at=finished_at,
            metrics=comparison.metrics,
            config=run_config,
            report_sha256=content_hash,
            report_path=str(path),
            findings=comparison.findings,
            recall_gaps=comparison.recall_gaps,
            report_xlsx=report_bytes,
        )
        return {
            "metrics": comparison.metrics,
            "findings": comparison.findings,
            "recall_gaps": comparison.recall_gaps,
            "summary": summary,
            "report_path": str(path),
            "report_sha256": content_hash,
            "discovery_failures": discovery.failures,
            "discovery_stats": {
                "snapshots_fetched": discovery.snapshots_fetched,
                "snapshots_reused": discovery.snapshots_reused,
            },
            "registry_summary": registry_summary,
            "run": persisted,
            "run_config": run_config,
        }
    finally:
        if own_client is not None:
            own_client.close()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Run deterministic AMD EPYC catalog discovery and write an XLSX "
            "change report. Read-only for reference lists; nothing is "
            "auto-published."
        )
    )
    parser.add_argument(
        "--catalog-url",
        action="append",
        default=None,
        help=(
            "AMD EPYC catalog URL. Repeatable and/or comma-separated. "
            "Defaults to AMD_EPYC_CATALOG_URLS from configuration."
        ),
    )
    parser.add_argument(
        "--output",
        default=None,
        help=(
            "Output XLSX path (default: reports/catalog_change_report.xlsx "
            "under the project root)."
        ),
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Refetch catalog and product pages instead of reusing snapshots.",
    )
    parser.add_argument(
        "--limit-products",
        type=int,
        default=None,
        help="Optional cap on discovered products processed (debugging).",
    )
    parser.add_argument(
        "--user-agent",
        default=None,
        help=(
            "Optional User-Agent override for fetches (defaults to the "
            "configured CATALOG_USER_AGENT, an honest tool identifier)."
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    from dotenv import load_dotenv

    args = _build_parser().parse_args(argv)
    load_dotenv(PROJECT_ROOT / "backend" / ".env")
    result = run_catalog_report(
        catalog_urls=args.catalog_url,
        output_path=args.output,
        refresh=args.refresh,
        limit_products=args.limit_products,
        user_agent=args.user_agent,
    )
    metrics = result["metrics"]
    summary = result["summary"]
    print("Task 9A catalog change report")
    print(f"Report file: {result['report_path']}")
    print(f"Report SHA-256: {result['report_sha256']}")
    print(f"Run ID: {metrics['run_id']}")
    print(f"Products discovered: {metrics['products_discovered']}")
    print(f"Matched to existing: {metrics['matched_to_existing']}")
    print(
        "Existing verified (findings): "
        f"{metrics['existing_verified']}"
    )
    print(
        "Existing changed (findings): "
        f"{metrics['existing_changed']}"
    )
    print(
        "New product proposals: "
        f"{metrics['new_product_proposals']}"
    )
    print(f"Unverifiable (findings): {metrics['unverifiable']}")
    print(
        "Recall against existing amd.com CPU entries: "
        f"{metrics['recall_display']}"
    )
    print(f"Catalog failures: {summary['catalog_failures']}")
    gap_total = metrics.get("recall_gaps", 0)
    gap_breakdown = ", ".join(
        f"{reason}={metrics.get(f'recall_gap_{reason}', 0)}"
        for reason in RECALL_GAP_REASONS
    )
    print(f"Recall gaps: {gap_total} ({gap_breakdown})")
    stats = result.get("discovery_stats") or {}
    print(
        "Catalog snapshots: "
        f"fetched={stats.get('snapshots_fetched', 0)}, "
        f"reused={stats.get('snapshots_reused', 0)}"
    )
    print(
        "Source registry: "
        f"{summary['source_registry_total']} sources "
        f"({summary['source_registry_allowlisted']} allowlisted, "
        f"{summary['source_registry_blocked']} blocked)"
    )
    run_persisted = result.get("run")
    if run_persisted is not None:
        stored_label = (
            "stored (idempotent)"
            if run_persisted.get("inserted")
            else "already stored; no duplicate created"
        )
        print(f"Run stored: {stored_label}")
    failures = result.get("discovery_failures") or []
    if failures:
        print(f"Fetch failures: {len(failures)}")
        for item in failures:
            print(
                f"  - {item['catalog_url']} "
                f"({item['error_category']})"
            )


if __name__ == "__main__":
    main()
