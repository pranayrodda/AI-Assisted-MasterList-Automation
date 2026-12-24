"""Headless Task 9D CLI: build a MasterList directly from official vendor pages.

Usage:
    python backend/build_masterlist.py --list CPU --vendor AMD [--refresh] [--no-write]

Default mode reads stored official snapshots (no network calls). Pass
``--refresh`` to refetch catalogs and product pages using the honest configured
``CATALOG_USER_AGENT``; blocked requests are reported and never retried under
another identity.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app.catalog_discovery import (
    collect_product_evidence,
    discover_catalogs,
    make_fetcher,
    parse_catalog_urls,
)
from backend.app.config import get_settings
from backend.app.cpu_list_builder import (
    EVALUATED_COLUMNS,
    build_and_evaluate_cpu_list,
    write_cpu_list_evaluation_json,
    write_cpu_list_evaluation_xlsx,
)
from backend.app.database.mongodb import is_local_mongodb_uri
from backend.app.masterlist_uploads import UPLOAD_BATCH_DATABASE


DEFAULT_XLSX_OUTPUT = PROJECT_ROOT / "reports" / "built_cpu_amd_masterlist.xlsx"
DEFAULT_JSON_OUTPUT = PROJECT_ROOT / "reports" / "built_cpu_amd_masterlist.json"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Task 9D: build a MasterList from official vendor pages only "
            "(no LLM, no guessing) and evaluate against the reference list."
        )
    )
    parser.add_argument("--list", dest="list_type", default="CPU", help="List type (currently supported: CPU).")
    parser.add_argument("--vendor", default="AMD", help="Vendor name (currently supported: AMD).")
    parser.add_argument("--catalog-url", action="append", default=None, help="Catalog URL override (repeatable / comma-separated).")
    parser.add_argument("--refresh", action="store_true", help="Refetch official pages using honest CATALOG_USER_AGENT.")
    parser.add_argument("--user-agent", default=None, help="Optional User-Agent override (defaults to honest CATALOG_USER_AGENT).")
    parser.add_argument("--format", choices=("xlsx", "json", "both"), default="xlsx", help="Output format (default: xlsx).")
    parser.add_argument("--output", default=None, help="Output file path (used when format is xlsx or json).")
    parser.add_argument("--no-write", action="store_true", help="Print evaluation metrics without writing output files.")
    return parser


def main(argv: list[str] | None = None) -> None:
    from dotenv import load_dotenv
    from pymongo import MongoClient

    args = _build_parser().parse_args(argv)
    if args.list_type.strip().upper() != "CPU" or args.vendor.strip().upper() != "AMD":
        raise SystemExit(
            f"Unsupported target --list {args.list_type!r} --vendor {args.vendor!r}; "
            "Task 9D currently supports --list CPU --vendor AMD only."
        )

    load_dotenv(PROJECT_ROOT / "backend" / ".env")
    settings = get_settings()
    if not is_local_mongodb_uri(settings.mongodb_uri):
        raise SystemExit("Task 9D is restricted to local MongoDB.")
    active_ua = args.user_agent or settings.catalog_user_agent

    client = MongoClient(
        settings.mongodb_uri,
        serverSelectionTimeoutMS=settings.mongodb_server_selection_timeout_ms,
    )
    try:
        client.admin.command("ping")
        database = client[UPLOAD_BATCH_DATABASE]
        urls = (
            parse_catalog_urls(",".join(args.catalog_url))
            if args.catalog_url
            else parse_catalog_urls(settings.amd_epyc_catalog_urls)
        )
        refresh_failures: list[dict[str, str]] = []
        if args.refresh:
            fetcher = make_fetcher(settings, user_agent=active_ua)
            discovery = discover_catalogs(
                database,
                settings,
                urls,
                fetcher=fetcher,
                refresh=True,
            )
            refresh_failures.extend(
                {
                    "catalog_url": str(item.get("catalog_url") or ""),
                    "error_category": str(item.get("error_category") or ""),
                }
                for item in discovery.failures
            )
            collect_product_evidence(
                database,
                settings,
                discovery.products,
                fetcher=fetcher,
                refresh=True,
            )

        evaluation = build_and_evaluate_cpu_list(
            database,
            catalog_urls=urls if args.catalog_url else None,
            user_agent=active_ua,
            list_type="CPU",
            vendor="AMD",
        )
        if refresh_failures:
            evaluation["catalog_failures"] = refresh_failures

        print(f"Build ID: {evaluation['build_id']}")
        print(f"Target: list={evaluation['list_type']} vendor={evaluation['vendor']}")
        print(f"Rows built: {evaluation['rows_built']}")
        print(f"Reference rows: {evaluation['reference_rows']}")
        print(f"Matched: {evaluation['matched']}")
        print(f"Missing: {evaluation['missing_total']} ({evaluation['missing_by_reason']})")
        print(f"Extra: {evaluation['extra_total']}")
        print("Per-column agreement:")
        for col in EVALUATED_COLUMNS:
            st = evaluation["per_column_agreement"][col]
            print(
                f"  {col}: agree={st['agree']}/{st['comparable']} "
                f"({st['agreement_pct']}%), disagree={st['disagree']}, "
                f"built_missing={st['built_missing']}, ref_missing={st['ref_missing']}"
            )
        disagreements = evaluation["disagreements"]
        print(f"Disagreements ({len(disagreements)} total, showing first 20):")
        for item in disagreements[:20]:
            print(
                f"  - {item['sku']} | {item['column']}: "
                f"built={item['built_value']!r} vs ref={item['reference_value']!r}"
            )
        if refresh_failures:
            print(f"Fetch failures (never retried with another identity): {len(refresh_failures)}")
            for item in refresh_failures:
                print(f"  - {item['catalog_url']} ({item['error_category']})")

        if not args.no_write:
            if args.format in ("xlsx", "both"):
                target = Path(args.output) if args.output and args.format == "xlsx" else DEFAULT_XLSX_OUTPUT
                if not target.is_absolute():
                    target = PROJECT_ROOT / target
                path, digest = write_cpu_list_evaluation_xlsx(target, evaluation)
                print(f"XLSX report: {path} (SHA-256: {digest})")
            if args.format in ("json", "both"):
                target = Path(args.output) if args.output and args.format == "json" else DEFAULT_JSON_OUTPUT
                if not target.is_absolute():
                    target = PROJECT_ROOT / target
                path, digest = write_cpu_list_evaluation_json(target, evaluation)
                print(f"JSON report: {path} (SHA-256: {digest})")
    finally:
        client.close()


if __name__ == "__main__":
    main()
