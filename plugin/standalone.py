"""Translate OmniMarket task and review fields into the standalone APR store."""
import secrets
import sys
from pathlib import Path

core = Path(__file__).resolve().parent / "apr_core"
sys.path.insert(0, str(core if core.is_dir() else Path(__file__).resolve().parent.parent))
from review_store import ReviewStore
from task_schema import validate_evidence


class Standalone:
    def __init__(self, directory):
        self.store = ReviewStore.open(directory, init_lock_timeout=5)
        self.tasks = self.store.tasks

    def list_tasks(self):
        return self.tasks.list_tasks()

    def start(self, args):
        harness = dict(mode="existing", name="APR", version="1",
                       roles=[], loops=[], rules=[], tools=[], context_categories=[])
        return self.tasks.start_task({**args, "runtime": args.get("runtime") or "",
                                      "model": "", "harness": harness})

    def finish(self, args):
        details = args.get("run_details")
        return self.tasks.finish_task(args["task_id"], args["event_id"], args["result"],
                                      args.get("interrupted", False),
                                      {"run_details": details} if details else None)

    def get(self, task_id):
        # Do not invoke dynamic desktop resource collection when opening a saved task.
        row = self.tasks.get_task(task_id, collect_resources=False)
        if not row:
            raise ValueError("Unknown task")
        review = row["review"]
        if review:
            ratings = dict(review["ratings"])
            if "overall" in ratings:
                ratings["run_overall"] = ratings.pop("overall")
            row["review"] = dict(goal_met=review["completion"], ratings=ratings,
                                 failure_reasons=review["gap_reasons"],
                                 recorded_at=review["recorded_at"])
        row["run_details"] = (row.get("verification") or {}).get("run_details")
        return row

    def submit(self, task_id, submission, *, expected_revision):
        if submission.get("skip"):
            event = validate_evidence("skip:" + secrets.token_hex(16),
                                       "milestone", "user-stated",
                                       {"review_skipped": True, "rubric_version": "v1"})
            self.tasks._append_event(task_id, event, "append_evidence", expected_revision)
        else:
            ratings = dict(submission["ratings"])
            ratings["overall"] = ratings.pop("run_overall")
            self.tasks.save_review(task_id, dict(revision=submission["revision"],
                                    completion=submission["goal_met"], ratings=ratings,
                                    gap_reasons=submission.get("failure_reasons", [])),
                                   collect_resources=False)
        return self.get(task_id)
