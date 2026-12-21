"""Persist the plugin's v1 fields once. Deliveries are immutable event receipts."""
from contextlib import contextmanager
import json
import secrets
from datetime import datetime, timezone

from telemetry import Measurements
from contracts import ANSWER, FINISH, SKIP, START, validate
from .task_schema import reject_credentials


def _now():
    return datetime.now(timezone.utc).isoformat()


def _encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


# A later delivery can be acknowledged without moving the reference that the
# reviewer rated. Both the card and the export use this same projection.
SELECT_TASK = """
SELECT t.*, d.payload, (SELECT count(*) FROM skips s WHERE s.task_id=t.task_id) AS skip_count
FROM tasks t LEFT JOIN deliveries d
ON d.task_id=t.task_id AND d.event_id=t.current_event
"""


def project(row):
    baseline = json.loads(row["baseline"])
    delivery = json.loads(row["payload"]) if row["payload"] else {}
    review = json.loads(row["review"]) if row["review"] else None
    if review:
        status = "reviewed"
    elif delivery:
        status = "interrupted" if delivery["interrupted"] else "awaiting_review"
    else:
        status = "in_progress"
    return dict(**baseline, request_id=row["request_id"], task_id=row["task_id"],
                status=status, revision=row["revision"], result=delivery.get("result"),
                run_details=delivery.get("run_details"), review=review, skip_count=row["skip_count"],
                created_at=row["created_at"], updated_at=row["updated_at"])


class TaskStore:
    def __init__(self, store):
        self.store = store
        self.measurements = Measurements(store.data_dir)
        self.db = store._conn
        self.lock = store._lock

    def close(self):
        self.store.close()

    @contextmanager
    def _write(self):
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield
                self.db.execute("COMMIT")
            except BaseException:
                if self.db.in_transaction:
                    self.db.execute("ROLLBACK")
                raise

    def get(self, task_id):
        with self.lock:
            row = self.db.execute(SELECT_TASK + " WHERE t.task_id=?", (task_id,)).fetchone()
            if not row:
                raise ValueError("Unknown task")
            return project(row)

    def _start(self, args):
        validate(START, args)
        reject_credentials(args)
        data = dict(args)
        request = data.pop("request_id")
        data.setdefault("runtime", None)
        data.setdefault("baseline_missing", False)
        data.setdefault("baseline_source", "agent-reported")
        data.setdefault("parent_task_id", None)
        baseline = _encode(data)
        existing = self.db.execute("SELECT task_id, baseline FROM tasks WHERE request_id=?",
                                   (request,)).fetchone()
        if existing:
            if existing["baseline"] != baseline:
                raise ValueError("Conflicting request ID")
            return existing["task_id"]
        if data["parent_task_id"]:
            self.get(data["parent_task_id"])
        key = "task_" + secrets.token_urlsafe(18)
        now = _now()
        self.db.execute("INSERT INTO tasks(task_id,request_id,baseline,created_at,updated_at) "
                        "VALUES(?,?,?,?,?)", (key, request, baseline, now, now))
        return key

    def start(self, args):
        with self._write():
            return self.get(self._start(args))

    def _finish(self, args):
        validate(FINISH, args)
        reject_credentials(args)
        key, event = args["task_id"], args["event_id"]
        payload = _encode(dict(result=args["result"], interrupted=args.get("interrupted", False),
                               run_details=args.get("run_details")))
        current = self.get(key)
        previous = self.db.execute("SELECT payload FROM deliveries WHERE task_id=? AND event_id=?",
                                   (key, event)).fetchone()
        if previous:
            if previous["payload"] != payload:
                raise ValueError("Conflicting delivery ID")
            return current, False
        now = _now()
        self.db.execute("INSERT INTO deliveries(task_id,event_id,payload,created_at) VALUES(?,?,?,?)",
                        (key, event, payload, now))
        if not current["review"]:
            self.db.execute("UPDATE tasks SET current_event=?, revision=revision+1, updated_at=? "
                            "WHERE task_id=?", (event, now, key))
        return self.get(key), current["status"] == "in_progress"

    def finish(self, args):
        with self._write():
            task, _ = self._finish(args)
            return task

    def record_delivery(self, start, finish):
        with self._write():
            key = self._start(start)
            return self._finish(dict(finish, task_id=key))

    def submit(self, task_id, submission, *, expected_revision):
        skip = submission.get("skip") is True
        validate(SKIP if skip else ANSWER, submission)
        with self._write():
            task = self.get(task_id)
            if (task["status"] not in ("awaiting_review", "interrupted")
                    or task["revision"] != expected_revision
                    or submission.get("revision", expected_revision) != expected_revision):
                raise ValueError("Review state changed")
            now = _now()
            if skip:
                self.db.execute("INSERT INTO skips(task_id,event_id,revision,recorded_at) "
                                "SELECT task_id,current_event,revision,? FROM tasks WHERE task_id=?",
                                (now, task_id))
                self.db.execute("UPDATE tasks SET revision=revision+1, updated_at=? WHERE task_id=?",
                                (now, task_id))
            else:
                reasons = submission.get("failure_reasons", [])
                if (submission["goal_met"] == "no") != bool(reasons):
                    raise ValueError("Reasons must match the verdict")
                review = dict(goal_met=submission["goal_met"], failure_reasons=reasons,
                              ratings=submission["ratings"], recorded_at=now)
                self.db.execute("UPDATE tasks SET review=?, updated_at=? WHERE task_id=?",
                                (_encode(review), now, task_id))
            return self.get(task_id)
