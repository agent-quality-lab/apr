"""Explicit, local JSONL export of plugin history. Never exposed as an MCP tool."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from apr_core.review_store import check_database, history_version
from apr_core.task_store import legacy_tasks
from contracts import SCORES
from standalone import Standalone
from storage import store_paths


FIELDS = ("task_id", "request_id", "title", "goal", "success_criteria", "category",
          "runtime", "baseline_source", "baseline_missing", "parent_task_id",
          "status", "revision", "result", "run_details", "review", "created_at", "updated_at")


def records(directory):
    """One consistent read snapshot. No schema creation, backfill or telemetry reads."""
    db = check_database(directory, "reviews.db")
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        conn.execute("BEGIN")
        version = history_version(conn)
        conn.row_factory = sqlite3.Row
        has_tasks = version >= 4
        for task in legacy_tasks(conn, has_tasks=has_tasks):
            if not task["review"]:
                raise ValueError("Missing legacy review")
            yield project(task, task["task_id"], 0)
        if not has_tasks:
            return
        if conn.execute("PRAGMA foreign_key_check(task_reviews)").fetchone():
            raise ValueError("Orphaned review")
        for key, request, raw, rating in conn.execute(
            "SELECT t.task_id, t.request_id, t.task_json, r.review_json FROM task_records t "
            "LEFT JOIN task_reviews r USING(task_id) ORDER BY t.task_id"
        ):
            task = json.loads(raw)
            if (key != task["task_id"] or task["review"] != (json.loads(rating) if rating else None)
                    or (task["status"] == "reviewed") != bool(rating)):
                raise ValueError("Inconsistent review")
            skips = sum(e.get("source") == "user-stated" and e.get("kind") == "milestone"
                        and e.get("event_id", "").startswith("skip:")
                        and e.get("data") == {"review_skipped": True, "rubric_version": "v1"}
                        for e in task["evidence"])
            if not rating and not skips:
                continue
            yield project(task, request, skips)


def project(task, request, skips):
    task = Standalone.project(task)
    row = {field: task.get(field) for field in FIELDS}
    row.update(request_id=request, skip_count=skips)
    return row


def export(out, source, *, omnimarket=False):
    """Publish a complete file exclusively. Never infer a missing human score."""
    if omnimarket:
        from omnimarket.models.agent_performance_review.model_agent_performance_review_records import (
            ModelAgentPerformanceReviewExportLine as ExportLine,
        )
        from pydantic import ValidationError

    written = excluded = 0
    directory = store_paths()[source]
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        stage = Path(tmp) / "reviews.jsonl"
        with stage.open("x", encoding="utf-8") as stream:
            os.fchmod(stream.fileno(), 0o600)
            for row in records(directory):
                if omnimarket:
                    try:
                        line = ExportLine.model_validate(row).model_dump_json()
                    except ValidationError:
                        excluded += 1
                        continue
                else:
                    scores = (row["review"] or {}).get("ratings", {})
                    row.update(schema_version="apr.eval.v1", store=source,
                               missing_ratings=[k for k in SCORES if k not in scores])
                    line = json.dumps(row, ensure_ascii=False, allow_nan=False)
                stream.write(line + "\n")
                written += 1
            stream.flush()
            os.fsync(stream.fileno())
        os.link(stage, out)
    return written, excluded


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--store", choices=("public", "trial", "native"), required=True)
    parser.add_argument("--omnimarket", action="store_true", help="Only OmniMarket v1 compatible rows")
    args = parser.parse_args()
    try:
        if args.out.name.startswith(("reviews.db", "agent_performance_review.sqlite", "init.lock")):
            parser.error("Choose a separate export file.")
        if args.store == "native":
            from native import Native, native_directory
            from omnimarket.models.agent_performance_review.model_agent_performance_review_error import (
                AgentPerformanceReviewError,
            )
            directory = native_directory()
            check_database(directory, "agent_performance_review.sqlite")
            try:
                Native(directory).export(args.out)
            except AgentPerformanceReviewError:
                parser.error("OmniMarket could not export the selected native store.")
            print("Exported native OmniMarket v1 records.")
            return
        written, excluded = export(args.out, args.store, omnimarket=args.omnimarket)
    except ImportError:
        parser.error("Use an interpreter with the OmniMarket APR models installed.")
    except FileExistsError:
        parser.error("Choose a new output file.")
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        parser.error("Check the selected store, database integrity, output path and permissions.")
    print(f"Wrote {written} records. Excluded {excluded} incompatible records.")


if __name__ == "__main__":
    main()
