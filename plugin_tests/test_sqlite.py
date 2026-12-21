"""Plugin storage tests using disposable databases and independent stdio clients."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from apr_core.review_store import MIGRATIONS, ReviewStore, StoreError
from export_reviews import records
from standalone import Standalone
from storage import open_standalone
from test_protocol import Server


TASK = dict(request_id="same", title="Review", goal="Goal", category="coding",
            success_criteria=["done"], result="Done")


class SQLiteTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.directory = self.home / "standalone"
        self.db = self.directory / "reviews.db"

    def client(self):
        client = Server(str(self.home))
        self.addCleanup(client.close)
        client.initialize()
        return client

    def test_competing_clients_and_crash_recovery(self):
        clients = [self.client() for _ in range(4)]
        with ThreadPoolExecutor(max_workers=4) as pool:
            replies = list(pool.map(lambda c: c.call("review_task", TASK), clients))
            ids = {r["structuredContent"]["task_id"] for r in replies}
            self.assertEqual(len(ids), 1)
            def submit(i):
                meta = replies[i]["_meta"]
                answer = dict(revision=meta["card"]["revision"], goal_met="yes",
                              ratings={"run_overall": i + 1})
                return clients[i].call("submit_review", dict(ticket=meta["ticket"], submission=answer))
            results = list(pool.map(submit, range(4)))
            winners = [i + 1 for i, result in enumerate(results) if not result["isError"]]
            self.assertEqual(len(winners), 1)
        for client in clients:
            client.proc.kill()
            client.proc.wait(timeout=5)
        with ReviewStore.open(self.directory) as store:
            conn = store._conn
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertEqual(conn.execute("PRAGMA synchronous").fetchone()[0], 2)
            self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            row = store.tasks.get_task(ids.pop())
            self.assertEqual(row["review"]["ratings"]["overall"], winners[0])
            self.assertEqual(len(row["evidence"]), 1)
            self.assertEqual(self.directory.stat().st_mode & 0o777, 0o700)
            for path in self.directory.iterdir():
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_one_call_rollback_and_retry(self):
        backend = Standalone(self.directory)
        self.addCleanup(backend.store.close)
        start = TASK.copy()
        finish = dict(result=start.pop("result"), event_id="same")
        with patch.object(backend.tasks, "finish_task", side_effect=sqlite3.OperationalError("full")):
            with self.assertRaises(sqlite3.OperationalError):
                backend.record_delivery(start, finish)
        self.assertEqual(backend.list_tasks(), [])
        task, first = backend.record_delivery(start, finish)
        self.assertTrue(first)
        replay, first = backend.record_delivery(start, finish)
        self.assertFalse(first)
        self.assertEqual(replay, task)

    def test_migration_rollback_then_upgrade(self):
        self.directory.mkdir(mode=0o700)
        conn = sqlite3.connect(self.db)
        conn.executescript(MIGRATIONS[0][1])
        conn.execute("INSERT INTO schema_migrations VALUES (1,'old')")
        snapshot = json.dumps(dict(task="Earlier work", result="Saved"))
        rating = json.dumps(dict(completion="yes", ratings={"overall": 4}))
        conn.execute("INSERT INTO jobs VALUES ('old','local',?,1,'saved',?,?,'then','then')",
                     (snapshot, snapshot, rating))
        conn.commit()
        conn.close()
        before = list(records(self.directory))
        self.assertEqual(before[0]["review"]["ratings"], {"run_overall": 4})
        with patch("apr_core.review_store.MIGRATIONS", MIGRATIONS + [(5, "invalid sql")]):
            with self.assertRaises(StoreError):
                ReviewStore.open(self.directory)
        conn = sqlite3.connect(self.db)
        self.assertEqual(conn.execute("SELECT version FROM schema_migrations").fetchall(), [(1,)])
        conn.close()
        for _ in range(2):
            with ReviewStore.open(self.directory) as store:
                self.assertEqual(store.migration_versions(), [1, 2, 3, 4])
                self.assertEqual(store.tasks.get_task("legacy:old")["review"]["ratings"]["overall"], 4)
                self.assertEqual(store._conn.execute("SELECT count(*) FROM task_reviews").fetchone()[0], 1)

        self.assertEqual(list(records(self.directory)), before)
        with ReviewStore.open(self.directory) as store:
            store._conn.execute("UPDATE jobs SET review_id='unprojected'")
        self.assertEqual({r["task_id"] for r in records(self.directory)},
                         {"legacy:old", "legacy:unprojected"})

    def test_reject_unsafe_paths_without_changing_permissions(self):
        target = self.home / "unrelated"
        target.write_text("preserve")
        target.chmod(0o644)
        self.directory.mkdir(mode=0o700)
        for name in ("init.lock", "reviews.db", "reviews.db-wal", "reviews.db-shm", "reviews.db-journal"):
            path = self.directory / name
            for link in (path.symlink_to, path.hardlink_to):
                link(target)
                with self.assertRaises(StoreError):
                    ReviewStore.open(self.directory)
                path.unlink()
                self.assertEqual(target.stat().st_mode & 0o777, 0o644)
                self.assertEqual(target.read_text(), "preserve")
        self.directory.chmod(0o755)
        with self.assertRaises(StoreError):
            ReviewStore.open(self.directory)
        self.assertEqual(self.directory.stat().st_mode & 0o777, 0o755)

    def test_missing_custom_history_and_relative_path(self):
        with patch.dict(os.environ, {}, clear=True), patch("storage.preferences", return_value={
                "data_dir": str(self.directory)}):
            with self.assertRaises(ValueError):
                open_standalone()
        with self.assertRaises(StoreError):
            ReviewStore.open("relative")
        self.assertFalse(self.db.exists())

    def test_future_schema_is_not_written(self):
        with ReviewStore.open(self.directory) as store:
            store._conn.execute("INSERT INTO schema_migrations VALUES(99,'future')")
        with self.assertRaises(StoreError):
            ReviewStore.open(self.directory)

    def test_stale_card_after_other_client_finishes(self):
        reviewer, writer = self.client(), self.client()
        meta = reviewer.call("review_task", TASK)["_meta"]
        key = meta["card"]["task_id"]
        writer.call("finish_task", dict(task_id=key, event_id="later", result="later"))
        reply = reviewer.call("submit_review", dict(ticket=meta["ticket"], submission=dict(skip=True)))
        self.assertTrue(reply["isError"])
        self.assertFalse(list(records(self.directory)))

    def test_lock_timeout_then_retry(self):
        import fcntl
        self.directory.mkdir(mode=0o700)
        with (self.directory / "init.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with self.assertRaises(StoreError):
                ReviewStore.open(self.directory, init_lock_timeout=0.02)
        with ReviewStore.open(self.directory, init_lock_timeout=0.02) as store:
            self.assertEqual(store.tasks.list_tasks(), [])

    def test_failed_save_rolls_back_both_copies_and_retries(self):
        backend = Standalone(self.directory)
        self.addCleanup(backend.store.close)
        start = TASK.copy()
        finish = dict(result=start.pop("result"), event_id="done")
        task, _ = backend.record_delivery(start, finish)
        conn = backend.store._conn
        conn.execute("CREATE TEMP TRIGGER fail_save BEFORE UPDATE ON task_records "
                     "BEGIN SELECT RAISE(ABORT,'interrupted'); END")
        answer = dict(revision=2, goal_met="yes", ratings=dict(run_overall=4))
        with self.assertRaises(sqlite3.IntegrityError):
            backend.submit(task["task_id"], answer, expected_revision=2)
        self.assertFalse(conn.in_transaction)
        self.assertIsNone(backend.get(task["task_id"])["review"])
        self.assertEqual(conn.execute("SELECT count(*) FROM task_reviews").fetchone()[0], 0)
        conn.execute("DROP TRIGGER fail_save")
        saved = backend.submit(task["task_id"], answer, expected_revision=2)
        self.assertEqual(saved["review"]["ratings"], answer["ratings"])

    def test_malformed_and_oversize_messages_do_not_break_next_request(self):
        client = self.client()
        for raw in ("{broken", "x" * (12 * 1024 * 1024 + 10)):
            client.proc.stdin.write(raw + "\n")
            client.proc.stdin.flush()
            self.assertIn("error", json.loads(client.proc.stdout.readline()))
            self.assertEqual(client.request("ping")["result"], {})
        self.assertFalse(self.db.exists())

    def test_retry_never_adds_measurements_to_opted_out_review(self):
        from server import App
        with patch.dict(os.environ, APR_INLINE_HOME=str(self.home)):
            app = App()
            app.handle("initialize", dict(clientInfo=dict(name="codex-mcp-client")))
            self.assertFalse(app.call("review_task", dict(TASK, completed_turns=0))["isError"])
            self.addCleanup(app.backend.close)
            with patch("server.measure") as collect:
                self.assertFalse(app.call("review_task", TASK)["isError"])
                collect.assert_not_called()
