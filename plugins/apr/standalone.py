"""Translate OmniMarket task and review fields into the standalone APR store."""

from apr_core.review_store import ReviewStore


class Standalone:
    def __init__(self, directory):
        self.store = ReviewStore.open(directory, init_lock_timeout=5)
        self.tasks = self.store.tasks

    def list_tasks(self):
        return self.tasks.list_tasks()

    @staticmethod
    def _start(args):
        harness = dict(mode="existing", name="APR", version="1",
                       roles=[], loops=[], rules=[], tools=[], context_categories=[])
        return {**args, "runtime": args.get("runtime") or "", "model": "", "harness": harness}

    @staticmethod
    def _finish(args):
        details = args.get("run_details")
        return dict(event_id=args["event_id"], result=args["result"],
                    interrupted=args.get("interrupted", False),
                    verification={"run_details": details} if details else None)

    def start(self, args):
        return self.tasks.start_task(self._start(args))

    def finish(self, args):
        return self.tasks.finish_task(args["task_id"], **self._finish(args))

    def record_delivery(self, start, finish):
        return self.tasks.record_delivery(self._start(start), self._finish(finish))

    def get(self, task_id):
        # Do not invoke dynamic desktop resource collection when opening a saved task.
        row = self.tasks.get_task(task_id)
        if not row:
            raise ValueError("Unknown task")
        return self.project(row)

    @staticmethod
    def project(row):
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
        if submission.get("revision", expected_revision) != expected_revision:
            raise ValueError("Review state changed")
        if submission.get("skip"):
            self.tasks.skip_review(task_id, expected_revision)
        else:
            ratings = dict(submission["ratings"])
            ratings["overall"] = ratings.pop("run_overall")
            self.tasks.save_review(task_id, dict(revision=submission["revision"],
                                    completion=submission["goal_met"], ratings=ratings,
                                    gap_reasons=submission.get("failure_reasons", [])))
        return self.get(task_id)
