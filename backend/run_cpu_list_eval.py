"""Headless Task 9D CLI: build AMD CPU list from stored snapshots and evaluate."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app.catalog_discovery import parse_catalog_urls
from backend.app.config import get_settings
from backend.app.cpu_list_builder import (
    EVALUATED_COLUMNS,
    build_and_evaluate_cpu_list,
    write_cpu_list_evaluation_xlsx,
)
from backend.app.database.mongodb import is_local_mongodb_uri
from backend.app.masterlist_uploads import UPLOAD_BATCH_DATABASE


DEFAULT_OUTPUT = PROJECT_ROOT / "reports" / "cpu_list_evaluation.xlsx"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Task 9D: build AMD CPU rows from stored official snapshots "
            "(no network calls) and evaluate against MasterList_v3_CPUModel."
        )
    )
    parser.add_argument(
        "--catalog-url",
        action="append",
        default=None,
        help="Filter to specific stored catalog URLs (repeatable / comma-separated).",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="Optional XLSX output path (default: reports/cpu_list_evaluation.xlsx).",
    )
    parser.add_argument(
        "--no-write",
        action="store_true",
        help="Print metrics without writing the XLSX report.",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    from dotenv import load_dotenv
    from pymongo import MongoClient

    args = _build_parser().parse_args(argv)
    load_dotenv(PROJECT_ROOT / "backend" / ".env")
    settings = get_settings()
    if not is_local_mongodb_uri(settings.mongodb_uri):
        raise SystemExit("Task 9D is restricted to local MongoDB.")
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
            else None
        )
        evaluation = build_and_evaluate_cpu_list(database, catalog_urls=urls)
        print(f"Build ID: {evaluation['build_id']}")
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
        if not args.no_write:
            target = Path(args.output) if args.output else DEFAULT_OUTPUT
            if not target.is_absolute():
                target = PROJECT_ROOT / target
            path, digest = write_cpu_list_evaluation_xlsx(target, evaluation)
            print(f"Report file: {path}")
            print(f"Report SHA-256: {digest}")
    finally:
        client.close()


if __name__ == "__main__":
    main()
