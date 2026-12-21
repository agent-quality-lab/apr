"""Task-centric lifecycle repository backed by ReviewStore's SQLite database."""
import json
import math
import re
import secrets
from datetime import datetime, timezone

from .task_schema import (SECRET_VALUE, ValidationError, is_credential_key,
                         reject_credentials, validate_evidence,
                         validate_review_payload, validate_start)


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


class TaskStore:
    def __init__(self, review_store):
        self.store = review_store
        self.db = review_store._conn
        # Keep legacy task and rating projections in the same commit.
        self._with_transaction(self._backfill_legacy)

    def _backfill_legacy(self):
        """Project legacy ratings into clearly marked tasks with no invented baseline."""
        for task in legacy_tasks(self.db):
            key = task["task_id"]
            self.db.execute("INSERT INTO task_records"
                            " (task_id,request_id,task_json,created_at,updated_at)"
                            " VALUES(?,?,?,?,?)",
                            (key, key, _dumps(task), task["created_at"], task["updated_at"]))
            if review := task["review"]:
                self.db.execute("INSERT INTO task_reviews"
                                " (task_id,review_json,recorded_at) VALUES(?,?,?)",
                                (key, _dumps(review), review["recorded_at"] or task["updated_at"]))

    def _load(self, task_id):
        _validate_task_id(task_id)
        row = self.db.execute("SELECT task_json FROM task_records WHERE task_id=?", (task_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def _save(self, task):
        task["updated_at"] = _now()
        self.db.execute("UPDATE task_records SET task_json=?,updated_at=? WHERE task_id=?",
                        (_dumps(task), task["updated_at"], task["task_id"]))

    def _with_transaction(self, operation):
        with self.store._lock:
            # One-call reviews group start and finish under the same write lock.
            if self.db.in_transaction:
                return operation()
            self.db.execute("BEGIN IMMEDIATE")
            try:
                result = operation()
                self.db.execute("COMMIT")
                return result
            except BaseException:
                if self.db.in_transaction:
                    self.db.execute("ROLLBACK")
                raise

    def record_delivery(self, start, finish):
        def run():
            task = self.start_task(start)
            result = self.finish_task(task["task_id"], **finish)
            return result, task["status"] == "in_progress"
        return self._with_transaction(run)

    def start_task(self, args):
        clean = validate_start(args)
        now = _now()
        def run():
            row = self.db.execute("SELECT task_id,task_json FROM task_records WHERE request_id=?",
                                  (clean["request_id"],)).fetchone()
            if row:
                old = json.loads(row[1])
                original = {k: old.get(k) for k in clean}
                if _dumps(original) != _dumps(clean):
                    raise ValidationError("request_id was already used with different task data")
                return self._result(old)
            parent = clean["parent_task_id"]
            if parent and self._load(parent) is None:
                raise ValidationError("parent_task_id must reference an existing task")
            task_id = "task_" + secrets.token_urlsafe(18)
            task = {**clean, "task_id": task_id, "status": "in_progress",
                    "result": None, "revision": 1, "evidence": [],
                    "post_review_evidence": [],
                    "review": None, "resources": {}, "created_at": now,
                    "updated_at": now}
            self.db.execute("INSERT INTO task_records VALUES(?,?,?,?,?)",
                            (task_id, clean["request_id"], _dumps(task), now, now))
            return self._result(task)
        return self._with_transaction(run)

    def skip_review(self, task_id, expected_revision):
        event = validate_evidence("skip:" + secrets.token_hex(16), "milestone", "user-stated",
                                  {"review_skipped": True, "rubric_version": "v1"})

        def run():
            task = self._load(task_id)
            if (not task or task["status"] not in {"awaiting_review", "interrupted"}
                    or task["revision"] != expected_revision or task.get("review")):
                raise ValidationError("Review state changed")
            now = _now()
            payload = _dumps({**event, "operation": "append_evidence"})
            self.db.execute("INSERT INTO task_events VALUES(?,?,?,?,?,?)",
                            (task_id, event["event_id"], event["kind"], event["source"], payload, now))
            task["evidence"].append({**event, "created_at": now})
            task["revision"] += 1
            self._save(task)
        self._with_transaction(run)

    def finish_task(self, task_id, event_id, result, interrupted=False, verification=None):
        _validate_task_id(task_id)
        if not isinstance(result, (str, dict)) or (isinstance(result, str) and not result.strip()):
            raise ValidationError("result must be non-empty text or an object")
        if isinstance(interrupted, bool) is False:
            raise ValidationError("interrupted must be a boolean")
        reject_credentials(result)
        if verification is not None:
            if not isinstance(verification, dict):
                raise ValidationError("verification must be an object")
            reject_credentials(verification)
        event = validate_evidence(event_id, "milestone", "agent-reported",
                                  {"result": result, "verification": verification,
                                   "interrupted": interrupted})
        payload = _dumps({**event, "operation": "finish_task"})
        def run():
            task = self._load(task_id)
            if task is None:
                raise ValidationError("task not found")
            existing = self.db.execute(
                "SELECT payload_json FROM task_events WHERE task_id=? AND event_id=?",
                (task_id, event_id)).fetchone()
            if existing:
                _check_event_replay(existing[0], event, "finish_task", task)
                return self._result(task)
            now = _now()
            self.db.execute("INSERT INTO task_events VALUES(?,?,?,?,?,?)",
                            (task_id, event_id, "milestone", "agent-reported", payload, now))
            event["created_at"] = now
            if task.get("review") is not None:
                task.setdefault("post_review_evidence", []).append(event)
            else:
                task["evidence"].append(event)
                task["revision"] += 1
                task["result"] = result
                task["verification"] = verification
                task["status"] = "interrupted" if interrupted else "awaiting_review"
            self._save(task)
            return self._result(task)
        return self._with_transaction(run)

    def has_task(self, task_id):
        _validate_task_id(task_id)
        with self.store._lock:
            return self.db.execute("SELECT 1 FROM task_records WHERE task_id=?", (task_id,)).fetchone() is not None

    def get_task(self, task_id):
        _validate_task_id(task_id)
        with self.store._lock:
            task = self._load(task_id)
        if task:
            return self._result(task)
        return None

    def list_tasks(self, status=None):
        if status is not None and (not isinstance(status, str) or status not in {
                "in_progress", "interrupted", "awaiting_review", "reviewed"}):
            raise ValidationError("unsupported task status filter")
        with self.store._lock:
            rows = self.db.execute("SELECT task_json FROM task_records ORDER BY created_at DESC").fetchall()
            items = [self._list_summary(json.loads(row[0])) for row in rows]
            return [item for item in items if status is None or item["status"] == status]

    def save_review(self, task_id, payload):
        _validate_task_id(task_id)
        def run():
            task = self._load(task_id)
            if task is None:
                raise ValidationError("task not found")
            if task["status"] not in {"awaiting_review", "interrupted", "reviewed"}:
                raise ValidationError("task must be finished before human review")
            review = validate_review_payload(payload, task["revision"])
            existing = self.db.execute("SELECT review_json FROM task_reviews WHERE task_id=?", (task_id,)).fetchone()
            data = {k: v for k, v in review.items() if k != "revision"}
            if task.get("review") and not existing:
                raise ValidationError("Inconsistent saved rating")
            if existing:
                old = json.loads(existing[0])
                if {k: v for k, v in old.items() if k != "recorded_at"} == data:
                    return self._result(task)
                raise ValidationError("human review is already saved and cannot be overwritten")
            now = _now()
            review = {**data, "recorded_at": now}
            task["reviewed_evidence_count"] = len(task["evidence"])
            self.db.execute("INSERT INTO task_reviews VALUES(?,?,?)", (task_id, _dumps(review), now))
            task["review"] = review
            task["status"] = "reviewed"
            self._save(task)
            return self._result(task)
        return self._with_transaction(run)

    @staticmethod
    def _result(task):
        if task is None:
            return None
        return {k: v for k, v in task.items() if k != "legacy_action"}

    @staticmethod
    def _list_summary(task):
        harness = task.get("harness") or {}
        review = task.get("review")
        if review is not None:
            review = {key: review.get(key) for key in
                      ("completion", "ratings", "recorded_at")}
        resources = {}
        for index, record in enumerate(task.get("resources", {}).values()):
            source = record.get("source") if isinstance(record, dict) else None
            if not isinstance(record, dict):
                continue
            concise = {}
            for name, metric in record.items():
                if name == "source":
                    continue
                if isinstance(metric, dict) and set(metric) == {"value", "unit"}:
                    concise[name] = metric
                elif (isinstance(metric, (int, float))
                      and not isinstance(metric, bool)
                      and math.isfinite(metric) and metric >= 0):
                    # Legacy imported values have unknown units; preserve that uncertainty.
                    concise[name] = {"value": metric, "unit": ""}
            if concise:
                resources[f"resource_{index}"] = {**concise, "source": source}
        return {"task_id": task["task_id"], "title": task["title"],
                "category": task["category"], "status": task["status"],
                "runtime": task.get("runtime"), "model": task.get("model"),
                "harness": ({key: harness.get(key) for key in ("mode", "name", "version")}
                            if task.get("harness") is not None else None),
                "review": review, "resources": resources,
                "created_at": task["created_at"], "updated_at": task["updated_at"],
                "baseline_missing": task["baseline_missing"],
                "baseline_source": task.get("baseline_source", "imported"),
                "parent_task_id": task.get("parent_task_id"),
                "evidence_count": (len(task.get("evidence", []))
                                    + len(task.get("post_review_evidence", [])))}


def _validate_task_id(task_id):
    if not isinstance(task_id, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,256}", task_id):
        raise ValidationError("task_id must be a valid task identifier")


def _check_event_replay(payload, event, operation, task):
    recorded = json.loads(payload)
    recorded_operation = recorded.pop("operation", None)
    if recorded_operation is None:
        # Old finish and append calls could serialize identically. Only infer an
        # append when a finish could not have produced the row; never guess.
        finish_shaped = (recorded.get("kind") == "milestone"
                         and recorded.get("source") == "agent-reported"
                         and set(recorded.get("data", {})) ==
                         {"result", "verification", "interrupted"})
        if finish_shaped and task["status"] != "in_progress":
            raise ValidationError("legacy event operation is ambiguous; use a new event_id")
        recorded_operation = "append_evidence"
    if recorded_operation != operation or _dumps(recorded) != _dumps(event):
        raise ValidationError("event_id was already used with different evidence or operation")


def _safe_legacy(value):
    if isinstance(value, dict):
        return {k: _safe_legacy(v) for k, v in value.items()
                if isinstance(k, str) and not is_credential_key(k)}
    if isinstance(value, list):
        return [_safe_legacy(v) for v in value]
    if isinstance(value, str) and SECRET_VALUE.search(value):
        return "[redacted imported value]"
    return value


def legacy_tasks(db, *, has_tasks=True):
    """Project pre-plugin jobs identically for upgrades and read-only exports."""
    query = "SELECT * FROM jobs WHERE status='saved'"
    if has_tasks:
        query += (" AND NOT EXISTS (SELECT 1 FROM task_records "
                  "WHERE task_id='legacy:' || jobs.review_id)")
    for row in db.execute(query + " ORDER BY review_id"):
        review_id = row["review_id"]
        task_id = "legacy:" + review_id
        saved = json.loads(row["saved_full"] or "{}")
        snapshot = json.loads(row["saved_snapshot"] or row["snapshot"])
        snapshot = _safe_legacy(snapshot)
        review = None
        if saved.get("ratings"):
            review = {"completion": saved.get("completion"),
                      "ratings": saved["ratings"], "gap_reasons": saved.get("gap_reasons", []),
                      "recorded_at": row["saved_at"],
                      "legacy": True}
        status = "reviewed" if review else "awaiting_review"
        task = {"task_id": task_id, "title": snapshot.get("task") or "Legacy review",
                "category": snapshot.get("job_type", "other"),
                "goal": snapshot.get("task", ""), "success_criteria": [],
                "runtime": (snapshot.get("context") or {}).get("runtime"),
                "model": (snapshot.get("context") or {}).get("model"),
                "harness": None,
                "context": {"imported": {"context": snapshot.get("context", {}),
                                          "action": snapshot.get("action", "")}},
                "baseline_missing": True, "baseline_source": "imported",
                "parent_task_id": None, "status": status,
                "result": snapshot.get("result"), "revision": 1,
                "evidence": [{"event_id": "legacy:" + review_id,
                              "kind": "context", "source": "imported",
                              "data": {"action": snapshot.get("action", ""),
                                       "context": snapshot.get("context", {}),
                                       "resources": snapshot.get("resources", {}),
                                       "verification": snapshot.get("verification")}}],
                "post_review_evidence": [], "review": review,
                "resources": ({"legacy-import": {"source": "imported",
                                                   **snapshot.get("resources", {})}}
                              if snapshot.get("resources") else {}),
                "created_at": row["saved_at"] or row["updated_at"],
                "updated_at": row["saved_at"] or row["updated_at"],
                }
        yield task
