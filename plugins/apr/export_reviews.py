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
from apr_core.review_store import DATABASE, INIT_LOCK_NAME, check_database, check_schema
from apr_core.task_store import project
from contracts import SCORES
from storage import data_directory


def records(directory):
    """One consistent read snapshot. No schema creation, backfill or telemetry reads."""
    db = check_database(directory, DATABASE)
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        conn.execute("BEGIN")
        check_schema(conn)
        conn.row_factory = sqlite3.Row
        if conn.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Missing task or delivery")
        # A new delivery can supersede a skipped one. Until a human rates it,
        # export only the last delivery that actually received feedback.
        for row in conn.execute("""
            SELECT t.task_id, t.request_id, t.baseline, t.created_at, t.review, d.payload,
                   CASE WHEN t.review IS NULL THEN s.revision ELSE t.revision END AS revision,
                   CASE WHEN t.review IS NULL THEN s.recorded_at ELSE t.updated_at END AS updated_at,
                   (SELECT count(*) FROM skips WHERE task_id=t.task_id) AS skip_count
            FROM tasks t
            LEFT JOIN skips s ON s.task_id=t.task_id AND t.review IS NULL
                AND s.revision=(SELECT max(revision) FROM skips WHERE task_id=t.task_id)
            JOIN deliveries d ON d.task_id=t.task_id AND d.event_id=coalesce(s.event_id,t.current_event)
            WHERE t.review IS NOT NULL OR s.event_id IS NOT NULL
            ORDER BY t.task_id
        """):
            yield project(row)


def export(out, *, omnimarket=False):
    """Publish a complete file exclusively. Never infer a missing human score."""
    if omnimarket:
        from omnimarket.models.agent_performance_review.model_agent_performance_review_records import (
            ModelAgentPerformanceReviewExportLine as ExportLine,
        )
        from pydantic import ValidationError

    written = excluded = 0
    directory = data_directory()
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
                    row.update(schema_version="apr.eval.v1", store="standalone",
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
    parser.add_argument("--store", choices=("standalone", "native"), default="standalone")
    parser.add_argument("--omnimarket", action="store_true", help="Only OmniMarket v1 compatible rows")
    args = parser.parse_args()
    try:
        if args.out.name.startswith((DATABASE, "agent_performance_review.sqlite", INIT_LOCK_NAME)):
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
        written, excluded = export(args.out, omnimarket=args.omnimarket)
    except ImportError:
        parser.error("Use an interpreter with the OmniMarket APR models installed.")
    except FileExistsError:
        parser.error("Choose a new output file.")
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        parser.error("Check the selected store, database integrity, output path and permissions.")
    print(f"Wrote {written} records. Excluded {excluded} incompatible records.")


if __name__ == "__main__":
    main()
