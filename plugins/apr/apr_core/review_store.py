"""Private SQLite storage for the APR plugin, including prior schema versions."""
import errno
import fcntl
import json
import os
import sqlite3
import stat
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

MIGRATION_1 = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    review_id TEXT PRIMARY KEY,
    job_token TEXT UNIQUE NOT NULL,
    snapshot TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'pending',
    saved_snapshot TEXT,
    saved_full TEXT,
    saved_at TEXT,
    updated_at TEXT NOT NULL
);
"""

MIGRATION_2 = """
CREATE TABLE IF NOT EXISTS import_provenance (
    source_digest TEXT NOT NULL,
    review_id TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    imported_at TEXT NOT NULL,
    PRIMARY KEY (source_digest, review_id)
);
"""

MIGRATION_3 = """
CREATE TABLE IF NOT EXISTS runtime_bindings (
    runtime TEXT NOT NULL,
    installation_key TEXT NOT NULL,
    native_chat_key TEXT NOT NULL,
    identity_source TEXT NOT NULL,
    review_id TEXT NOT NULL UNIQUE REFERENCES jobs(review_id),
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    start_source TEXT NOT NULL,
    adapter_version TEXT NOT NULL,
    PRIMARY KEY (runtime, installation_key, native_chat_key)
);
CREATE TABLE IF NOT EXISTS runtime_events (
    event_key TEXT PRIMARY KEY,
    review_id TEXT NOT NULL REFERENCES jobs(review_id),
    turn_key TEXT,
    kind TEXT NOT NULL,
    observed_at_utc TEXT NOT NULL,
    observed_monotonic_ns INTEGER NOT NULL,
    clock_epoch TEXT,
    model_slug TEXT,
    safe_tool_category TEXT,
    tool_key TEXT,
    source TEXT,
    adapter_version TEXT NOT NULL,
    schema_version INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS runtime_events_review_turn
    ON runtime_events(review_id, turn_key, kind);
CREATE TABLE IF NOT EXISTS runtime_turns (
    review_id TEXT NOT NULL REFERENCES jobs(review_id),
    turn_key TEXT NOT NULL,
    first_observed_at TEXT,
    terminal_observed_at TEXT,
    terminal_kind TEXT,
    first_model TEXT,
    last_model TEXT,
    coverage TEXT NOT NULL,
    PRIMARY KEY (review_id, turn_key)
);
CREATE TABLE IF NOT EXISTS runtime_metadata (
    key TEXT PRIMARY KEY,
    value BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS runtime_gaps (
    review_id TEXT NOT NULL REFERENCES jobs(review_id),
    gap_key TEXT NOT NULL,
    count INTEGER NOT NULL DEFAULT 1,
    last_seen_at TEXT NOT NULL,
    PRIMARY KEY (review_id, gap_key)
);
CREATE TABLE IF NOT EXISTS runtime_rating_evidence (
    review_id TEXT PRIMARY KEY REFERENCES jobs(review_id),
    captured_at TEXT NOT NULL,
    event_count INTEGER NOT NULL,
    projection_json TEXT NOT NULL
);
"""

MIGRATION_4 = """
CREATE TABLE IF NOT EXISTS task_records (
    task_id TEXT PRIMARY KEY,
    request_id TEXT UNIQUE NOT NULL,
    task_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS task_events (
    task_id TEXT NOT NULL REFERENCES task_records(task_id),
    event_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    source TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (task_id, event_id)
);
CREATE TABLE IF NOT EXISTS task_reviews (
    task_id TEXT PRIMARY KEY REFERENCES task_records(task_id),
    review_json TEXT NOT NULL,
    recorded_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS task_share_previews (
    preview_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES task_records(task_id),
    payload_json TEXT NOT NULL,
    digest TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS task_setup (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    mode TEXT NOT NULL,
    runtime TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS task_records_status ON task_records(json_extract(task_json, '$.status'));
"""

MIGRATIONS = [(1, MIGRATION_1), (2, MIGRATION_2), (3, MIGRATION_3),
              (4, MIGRATION_4)]

class StoreError(Exception):
    pass


def resolve_data_dir(explicit=None):
    override = explicit or os.environ.get("APR_DATA_DIR")
    if override:
        return Path(override).expanduser()
    if sys_platform() == "darwin":
        return Path.home() / "Library" / "Application Support" / "Agent Performance Review"
    xdg = os.environ.get("XDG_DATA_HOME")
    if xdg:
        return Path(xdg) / "agent-performance-review"
    return Path.home() / ".local" / "share" / "agent-performance-review"


def sys_platform():
    import sys
    return sys.platform


def ensure_private_dir(path):
    """Never change permissions on an unrelated user-selected directory."""
    path = Path(path)
    if not path.is_absolute() or path.is_symlink() or ".." in path.parts:
        raise StoreError("Expected a dedicated absolute APR directory")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077 or path.resolve() == Path.home().resolve()):
        raise StoreError("APR needs an owner-only directory")


#: Per-data-directory advisory lock serializing store bootstrap (pre-open
#: sidefile checks, SQLite connect/mode setup, migrations, file securing)
#: and close (checkpoint, close, sidefile securing) across processes and
#: threads. Held only at those boundaries, never for normal operations.
#: Owner-only regular file; symlinks are refused, never followed.
INIT_LOCK_NAME = "init.lock"


def _init_lock_path(data_dir):
    return os.path.join(str(data_dir), INIT_LOCK_NAME)


def _acquire_init_lock(data_dir, timeout=None):
    """Create the owner-only init lock and take an exclusive flock.

    Returns the open fd; the caller must pass it to _release_init_lock.
    Raises StoreError on symlinks, non-regular files, or lock failures.
    """
    path = _init_lock_path(data_dir)
    if os.path.islink(path):
        raise StoreError(f"refusing symlinked init lock: {path}")
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, os.O_CREAT | os.O_RDWR | nofollow, 0o600)
    except OSError as exc:
        if exc.errno == errno.ELOOP or os.path.islink(path):
            raise StoreError(
                f"refusing symlinked init lock: {path}") from exc
        raise StoreError(f"cannot open init lock {path}: {exc}") from exc
    try:
        try:
            info = os.fstat(fd)
        except OSError as exc:
            raise StoreError(
                f"cannot inspect init lock {path}: {exc}") from exc
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
            raise StoreError("Unsafe init lock")
        try:
            os.fchmod(fd, 0o600)
        except OSError as exc:
            raise StoreError(
                f"cannot secure init lock {path}: {exc}") from exc
        if timeout is None:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
            except OSError as exc:
                raise StoreError(
                    f"cannot serialize store initialization: {exc}") from exc
        else:
            deadline = time.monotonic() + timeout
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise StoreError("store initialization lock timed out")
                    time.sleep(min(0.01, max(0, deadline - time.monotonic())))
                except OSError as exc:
                    raise StoreError(
                        f"cannot serialize store initialization: {exc}") from exc
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        raise
    return fd


def _release_init_lock(fd):
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def _chmod_private_nofollow(path):
    """Set mode 0600 by path without opening the file.

    Uses follow_symlinks=False where the platform supports it, so an exact
    path that is (or has become) a symlink is never followed. Plain by-path
    chmod never opens a file descriptor, so SQLite's POSIX process locks on
    the database and sidefiles are left intact.
    """
    if os.chmod in getattr(os, "supports_follow_symlinks", set()):
        os.chmod(path, 0o600, follow_symlinks=False)
    else:
        os.chmod(path, 0o600)


def _secure_db_candidate(candidate):
    """Enforce 0600 on one existing database sidecar without following links.

    Never opens the candidate: opening and closing an extra file descriptor
    on reviews.db/-shm releases this process's POSIX locks held by SQLite
    (SQLite howtocorrupt.html section 2.2), silently dropping the database
    lock even while another connection in this process still uses it. Only
    lstat/islink validation and by-path chmod are used here; the init.lock
    descriptor is a separate file and is unaffected.

    A candidate that disappears between the existence check and securing
    (SQLite checkpoint/commit cleanup racing a concurrent bootstrap) is a
    legitimate absence, not an error. Permission failures still raise
    StoreError, and symlinks/non-regular files are always refused.
    """
    try:
        info = os.lstat(candidate)
        mode = info.st_mode
    except FileNotFoundError:
        return
    except OSError as exc:
        raise StoreError(
            f"cannot secure database file {candidate}: {exc}") from exc
    if stat.S_ISLNK(mode) or os.path.islink(candidate):
        raise StoreError(
            f"refusing symlinked database file: {candidate}")
    if not stat.S_ISREG(mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
        raise StoreError(
            f"database path is not a regular file: {candidate}")
    try:
        if stat.S_IMODE(mode) != 0o600:
            _chmod_private_nofollow(candidate)
    except FileNotFoundError:
        return
    except OSError as exc:
        if os.path.islink(candidate):
            raise StoreError(
                f"refusing symlinked database file: {candidate}") from exc
        raise StoreError(
            f"cannot secure database file {candidate}: {exc}") from exc
    # A swap between validation and chmod must not pass silently: a symlink
    # (or non-regular file) observed after securing is still refused.
    try:
        after = os.lstat(candidate)
        post = after.st_mode
    except FileNotFoundError:
        return
    except OSError as exc:
        raise StoreError(
            f"cannot secure database file {candidate}: {exc}") from exc
    if stat.S_ISLNK(post) or os.path.islink(candidate):
        raise StoreError(
            f"refusing symlinked database file: {candidate}")
    if not os.path.samestat(info, after) or stat.S_IMODE(post) != 0o600 or after.st_nlink != 1:
        raise StoreError(
            f"database path is not a regular file: {candidate}")


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ReviewStore:
    #: SQLite sidecar files SQLite may create beside the database.
    DB_SUFFIXES = ("", "-wal", "-shm", "-journal")

    def __init__(self, data_dir, busy_timeout_ms=10000, init_lock_timeout=None):
        self.data_dir = Path(data_dir)
        self.db_path = str(self.data_dir / "reviews.db")
        self._lock = threading.RLock()
        self._conn = None
        if (isinstance(busy_timeout_ms, bool) or not isinstance(busy_timeout_ms, int)
                or busy_timeout_ms < 1 or busy_timeout_ms > 10000):
            raise StoreError("invalid SQLite busy timeout")
        self.busy_timeout_ms = busy_timeout_ms
        self.init_lock_timeout = init_lock_timeout
        ensure_private_dir(self.data_dir)
        # Serialize the whole bootstrap across processes and threads: the
        # pre-open sidefile checks, SQLite connect/mode setup, migrations,
        # and file securing must not interleave with another cold open or
        # a concurrent close. The lock is held only here (and briefly in
        # close), never for normal long-lived operations. Lock order is
        # always init-lock outer, per-instance lock inner.
        lock_fd = _acquire_init_lock(self.data_dir, init_lock_timeout)
        try:
            if os.path.islink(self.data_dir):
                raise StoreError(
                    f"refusing symlinked data directory: {self.data_dir}")
            # Fail closed BEFORE any SQLite open: connecting first would let
            # SQLite read or create files through a symlinked target, and
            # would apply PRAGMAs/migrations before the file check runs.
            self._check_db_files_preopen()
            new_db = not os.path.exists(self.db_path)
            if new_db and any(os.path.exists(self.db_path + s) for s in self.DB_SUFFIXES if s):
                raise StoreError("Orphaned SQLite sidecars")
            try:
                self._conn = sqlite3.connect(
                    self.db_path, check_same_thread=False,
                    isolation_level=None, timeout=busy_timeout_ms / 1000)
            except sqlite3.Error as exc:
                raise StoreError(
                    f"cannot open database {self.db_path}: {exc}") from exc
            try:
                # Do not initialize an unrelated or newer database in place.
                if self._conn.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone():
                    history_version(self._conn)
                if self._conn.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
                    raise StoreError("APR needs SQLite WAL support")
                self._conn.execute("PRAGMA foreign_keys=ON")
                self._conn.execute(f"PRAGMA busy_timeout={busy_timeout_ms}")
                self._conn.execute("PRAGMA synchronous=FULL")
            except (sqlite3.Error, StoreError, ValueError) as exc:
                try:
                    self._conn.close()
                except sqlite3.Error:
                    pass
                self._conn = None
                raise StoreError(
                    f"cannot initialize database {self.db_path}: {exc}"
                ) from exc
            self._conn.row_factory = sqlite3.Row
            if new_db:
                try:
                    _chmod_private_nofollow(self.db_path)
                except OSError as exc:
                    try:
                        self._conn.close()
                    except sqlite3.Error:
                        pass
                    self._conn = None
                    raise StoreError(
                        f"cannot secure new database {self.db_path}: {exc}"
                    ) from exc
                if os.path.islink(self.db_path):
                    try:
                        self._conn.close()
                    except sqlite3.Error:
                        pass
                    self._conn = None
                    raise StoreError(
                        f"refusing symlinked database file: {self.db_path}")
            try:
                self.apply_migrations()
                from .task_store import TaskStore
                self.tasks = TaskStore(self)
                self._secure_db_files()
            except Exception:
                try:
                    self._conn.close()
                except sqlite3.Error:
                    pass
                self._conn = None
                raise
        finally:
            _release_init_lock(lock_fd)

    def _check_db_files_preopen(self):
        """Validate every existing database sidecar before SQLite opens any.

        Refuses symlinks and non-regular files, and enforces 0600 on what
        already exists, so no SQLite call ever touches an unsafe target.
        Only exact-path `islink` checks are used: a data directory that
        merely lives under an aliased parent (e.g. macOS /tmp) is unaffected.
        A sidecar that vanishes between the check and securing (SQLite
        cleanup racing a concurrent bootstrap) is a legitimate absence.
        """
        for suffix in self.DB_SUFFIXES:
            _secure_db_candidate(self.db_path + suffix)

    @classmethod
    def open(cls, data_dir=None, busy_timeout_ms=10000, init_lock_timeout=None):
        return cls(resolve_data_dir(data_dir), busy_timeout_ms, init_lock_timeout)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()

    def _secure_db_files(self):
        for suffix in self.DB_SUFFIXES:
            _secure_db_candidate(self.db_path + suffix)

    def close(self):
        # Coordinate with concurrent bootstraps: checkpoint, connection
        # close, and sidefile securing run under the same per-directory
        # init lock taken outer, per-instance lock inner (the same order
        # as __init__), so a racing cold open cannot observe a
        # half-checkpointed store. Normal operations never take this lock.
        # If the directory or lock is gone, still close the connection
        # rather than leaking it behind a lock error.
        try:
            lock_fd = _acquire_init_lock(self.data_dir, self.init_lock_timeout)
        except StoreError:
            if self.init_lock_timeout is not None:
                with self._lock:
                    if self._conn is not None:
                        try: self._conn.close()
                        finally: self._conn = None
                raise
            lock_fd = None
        try:
            with self._lock:
                if self._conn is None:
                    if lock_fd is not None:
                        self._secure_db_files()
                    return
                try:
                    self._conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
                except sqlite3.Error:
                    pass
                try:
                    self._conn.close()
                finally:
                    self._conn = None
                if lock_fd is not None:
                    self._secure_db_files()
        finally:
            if lock_fd is not None:
                _release_init_lock(lock_fd)

    # -- migrations -----------------------------------------------------
    def migration_versions(self):
        table = self._conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
            " AND name = 'schema_migrations'").fetchone()
        if table is None:
            return []
        rows = self._conn.execute(
            "SELECT version FROM schema_migrations ORDER BY version").fetchall()
        return [row[0] for row in rows]

    def apply_migrations(self):
        # Version read, DDL, and version registration run inside one
        # BEGIN IMMEDIATE write transaction using individual statements:
        # executescript() would implicitly commit each statement under
        # isolation_level=None, breaking atomicity. The write lock serializes
        # concurrent first opens: the loser blocks at BEGIN, then reads the
        # winner's committed versions and converges instead of inserting
        # duplicate rows.
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
            except sqlite3.Error as exc:
                raise StoreError(
                    f"cannot lock database for migrations: {exc}") from exc
            try:
                existing = set(self.migration_versions())
                for version, sql in MIGRATIONS:
                    if version in existing:
                        continue
                    for statement in (
                            part.strip() for part in sql.split(";")):
                        if statement:
                            self._conn.execute(statement)
                    try:
                        self._conn.execute(
                            "INSERT INTO schema_migrations"
                            " (version, applied_at) VALUES (?, ?)",
                            (version, now_iso()))
                    except sqlite3.IntegrityError as exc:
                        # A concurrent first open committed first; converge
                        # on the winner's schema instead of crashing.
                        existing = set(self.migration_versions())
                        if version in existing:
                            continue
                        raise StoreError(
                            f"migration {version} conflicts with concurrent"
                            f" schema change: {exc}") from exc
                    existing.add(version)
                self._conn.execute("COMMIT")
            except StoreError:
                try:
                    self._conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            except sqlite3.Error as exc:
                try:
                    self._conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise StoreError(
                    f"migration failed; rolled back: {exc}") from exc
            except Exception:
                try:
                    self._conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise


def check_database(directory, filename):
    if not directory.is_absolute() or ".." in directory.parts or directory.is_symlink():
        raise ValueError("Unsafe path")
    info = directory.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Private directory required")
    db = directory / filename
    for suffix in ReviewStore.DB_SUFFIXES:
        try:
            info = Path(str(db) + suffix).lstat()
        except FileNotFoundError:
            if suffix:
                continue
            raise
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            raise ValueError("Unsafe database")
    return db


def history_version(conn):
    """Validate an existing history before selecting, upgrading or exporting it."""
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {"jobs", "schema_migrations"} <= tables:
        raise ValueError("Not an APR history")
    versions = [row[0] for row in conn.execute("SELECT version FROM schema_migrations ORDER BY version")]
    if not versions or versions != [v for v, _ in MIGRATIONS[:len(versions)]]:
        raise ValueError("Unsupported APR schema")
    if 4 in versions and not {"task_records", "task_events", "task_reviews"} <= tables:
        raise ValueError("Incomplete APR database")
    return versions[-1]
