"""Headless Task 9C CLI: generate proposals from a catalog run, review, or export.

Local-only MongoDB, deterministic, evidence-backed, nothing auto-approved or
auto-published. Use ``--dry-run`` to preview without writing to MongoDB.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app.catalog_proposals import (
    export_approved_catalog_masterlist,
    generate_proposals_for_run,
    write_versioned_export_xlsx,
)
from backend.app.catalog_run_store import latest_catalog_run
from backend.app.config import get_settings
from backend.app.database.mongodb import is_local_mongodb_uri
from backend.app.masterlist_uploads import UPLOAD_BATCH_DATABASE


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Task 9C: generate evidence-backed proposals from a persisted "
            "catalog run and export approved-only versioned copies."
        )
    )
    parser.add_argument("--run-id", default=None, help="Catalog run ID (defaults to latest stored run).")
    parser.add_argument("--dry-run", action="store_true", help="Preview without writing to MongoDB.")
    parser.add_argument("--export", action="store_true", help="Build a versioned approved-only export.")
    parser.add_argument("--output", default=None, help="Optional XLSX output path for --export.")
    return parser


def main(argv: list[str] | None = None) -> None:
    from dotenv import load_dotenv
    from pymongo import MongoClient

    args = _build_parser().parse_args(argv)
    load_dotenv(PROJECT_ROOT / "backend" / ".env")
    settings = get_settings()
    if not is_local_mongodb_uri(settings.mongodb_uri):
        raise SystemExit("Task 9C is restricted to local MongoDB.")
    client = MongoClient(
        settings.mongodb_uri,
        serverSelectionTimeoutMS=settings.mongodb_server_selection_timeout_ms,
    )
    try:
        client.admin.command("ping")
        database = client[UPLOAD_BATCH_DATABASE]
        run_id = args.run_id
        if not run_id:
            latest = latest_catalog_run(database)
            if latest is None:
                raise SystemExit("No persisted catalog run found.")
            run_id = str(latest["run_id"])
        if args.export:
            exported = export_approved_catalog_masterlist(
                database,
                run_id=run_id,
                dry_run=args.dry_run,
            )
            print(f"Export ID: {exported['export_id']}")
            print(f"Version: {exported['version']}")
            print(f"Dry run: {exported['dry_run']}")
            print(f"Records: {exported['record_count']}")
            print(f"Applied approved: {exported['applied_count']}")
            print(f"Conflicts blocked: {exported['conflict_count']}")
            print(
                f"Ignored: pending={exported['pending_ignored']}, "
                f"rejected={exported['rejected_ignored']}, "
                f"needs_changes={exported['needs_changes_ignored']}"
            )
            print(f"Content SHA-256: {exported['content_hash']}")
            if args.output:
                target = Path(args.output)
                if not target.is_absolute():
                    target = PROJECT_ROOT / target
                path, file_hash = write_versioned_export_xlsx(target, exported)
                print(f"XLSX export: {path} (SHA-256: {file_hash})")
            return

        result = generate_proposals_for_run(
            database,
            run_id,
            dry_run=args.dry_run,
        )
        print(f"Run ID: {result['run_id']}")
        print(f"Dry run: {result['dry_run']}")
        print(
            f"Proposals candidate total: {result['total_candidates']} "
            f"({result['update_count']} update + {result['add_count']} add)"
        )
        print(f"Would create / created: {result['created']}, already existing: {result['existing']}")
        if result["skipped"]:
            print(f"Skipped: {len(result['skipped'])}")
            for item in result["skipped"]:
                print(f"  - {item['model']} ({item['field']}): {item['reason']}")
        for p in result["proposals"]:
            print(
                f"  - [{p['proposal_type']} | {p['proposal_label']}] "
                f"{p['sku']} ({p['model']}) {p['field']}: "
                f"{p['old_value']!r} -> {p['proposed_value']!r} "
                f"[{p['review_status']}]"
            )
    finally:
        client.close()


if __name__ == "__main__":
    main()
