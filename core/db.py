"""Read-only queries, transactional writes and disposable search indexes."""
import sqlite3
import os
import time
from pathlib import Path

from .common import Reject, canonical, now, require, sha

SCHEMA = Path(__file__).with_name("schema.sql")
SCHEMA_VERSION = 2
ENGINE_VERSION = "2.1.0"


class Lease:
    """A pre-created byte lock prevents a checkpoint writer racing an immutable reader."""
    def __init__(self, path):
        self.path, self.stream = path, None

    def acquire(self):
        if self.stream:
            return
        require(self.path.is_file(), "missing database lock, initialization/repair required")
        self.stream = self.path.open("rb")
        deadline = time.monotonic()+5
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    self.stream.seek(0)
                    msvcrt.locking(self.stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self.stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except OSError:
                if time.monotonic() >= deadline:
                    self.stream.close()
                    self.stream = None
                    raise Reject("database lock busy", "environment")
                time.sleep(.02)

    def release(self):
        if self.stream:
            if os.name == "nt":
                import msvcrt
                self.stream.seek(0)
                msvcrt.locking(self.stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.stream, fcntl.LOCK_UN)
            self.stream.close()
            self.stream = None


class Connection(sqlite3.Connection):
    lease = None
    readonly = False

    def execute(self, sql, parameters=()):
        if self.lease and not self.readonly and sql.lstrip().upper().split()[0] not in ("SELECT", "PRAGMA", "EXPLAIN"):
            self.lease.acquire()
        return super().execute(sql, parameters)

    def executescript(self, sql):
        if self.lease and not self.readonly:
            self.lease.acquire()
        return super().executescript(sql)

    def commit(self):
        super().commit()
        if self.lease and not self.readonly:
            self.lease.release()

    def rollback(self):
        super().rollback()
        if self.lease and not self.readonly:
            self.lease.release()

    def close(self):
        try:
            super().close()
        finally:
            if self.lease:
                self.lease.release()


def connect(path, readonly=False, run_id=None):
    path = Path(path).absolute()
    lease = Lease(Path(str(path) + ".lock"))
    lease.acquire()
    uri = path.as_uri() + "?mode=ro"
    if readonly:
        # A WAL-mode database with no sidecars can otherwise create -wal/-shm on read.
        # immutable is safe only for a checkpointed file; never ignore a live WAL.
        wal = Path(str(path) + "-wal")
        if wal.exists() and wal.stat().st_size > 32:
            lease.release()
            raise Reject("live WAL requires writer checkpoint before side-effect-free query", "read_unavailable")
        uri += "&immutable=1"
    try:
        db = sqlite3.connect(uri if readonly else str(path), uri=readonly, timeout=5, factory=Connection)
    except Exception:
        lease.release()
        raise
    db.lease, db.readonly = lease, readonly
    db.row_factory = sqlite3.Row
    db.create_function("current_run_id", 0, lambda: run_id)
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA busy_timeout=5000")
    if readonly:
        db.execute("PRAGMA query_only=ON")
    else:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=FULL")
        lease.release()
    return db


def rows(db, sql, args=()):
    return [dict(r) for r in db.execute(sql, args)]


def one(db, sql, args=()):
    r = db.execute(sql, args).fetchone()
    return dict(r) if r else None


def insert(db, table, **values):
    columns = ",".join(values)
    db.execute("INSERT INTO " + table + "(" + columns + ") VALUES(" +
               ",".join("?" for _ in values) + ")", tuple(values.values()))


def initialize(path, project_id):
    require(not Path(path).exists(), "database already exists")
    Path(str(path) + ".lock").write_bytes(b"0")
    db = connect(path)
    try:
        db.executescript(SCHEMA.read_text(encoding="utf8"))
        insert(db, "project_state", singleton=1, project_id=project_id,
               schema_version=SCHEMA_VERSION, engine_version=ENGINE_VERSION, state_rev=0)
        # Published definitions cannot receive new rows after their creating run closes.
        for table in ("plan_items", "task_edges", "task_rules", "criteria", "criterion_rules"):
            db.executescript("CREATE TRIGGER seal_" + table + " BEFORE INSERT ON " + table + " BEGIN "
                "SELECT CASE WHEN NOT EXISTS(SELECT 1 FROM plan_versions p JOIN runs r "
                "ON r.run_id=p.created_run WHERE p.version_id=NEW.plan_version "
                "AND r.state='running' AND r.run_id=current_run_id()) "
                "THEN RAISE(ABORT,'plan sealed') END; END;")
        db.executescript("""
        CREATE TRIGGER acceptance_human BEFORE INSERT ON acceptances BEGIN
          SELECT CASE WHEN NOT EXISTS(SELECT 1 FROM reviews r WHERE r.review_id=NEW.review_id
            AND r.subject_digest=NEW.subject_digest AND r.plan_version=NEW.plan_version
            AND (NEW.task_id IS NOT NULL OR r.trust_class='verified_human'))
            THEN RAISE(ABORT,'unverified acceptance') END;
        END;
        """)
        db.commit()
        setup_search(db)
    finally:
        db.close()


def search_capability():
    with sqlite3.connect(":memory:") as probe:
        try:
            probe.execute("CREATE VIRTUAL TABLE f USING fts5(t,tokenize='trigram')")
            return "trigram"
        except sqlite3.OperationalError:
            return "like_aliases"


def setup_search(db):
    mode = search_capability()
    # Index contents are independent from business facts and fully rebuildable.
    if mode == "trigram":
        for table, key, fields in [("inputs", "input_id", ["raw_text"]),
                ("rule_revisions", "rowid", ["keyword", "aliases_json", "scope_json", "content"]),
                ("events", "event_id", ["detail_json"])]:
            name = table + "_fts"
            db.execute("CREATE VIRTUAL TABLE " + name + " USING fts5(object_id UNINDEXED," +
                       ",".join(fields) + ",tokenize='trigram')")
            cols = ",".join(fields)
            db.execute("INSERT INTO " + name + " SELECT " + key + "," + cols + " FROM " + table)
            db.executescript("CREATE TRIGGER search_" + table + " AFTER INSERT ON " + table +
                 " BEGIN INSERT INTO " + name + " VALUES(NEW." + key + "," +
                 ",".join("NEW." + f for f in fields) + "); END;")
    db.commit()


def search(db, query):
    require(isinstance(query, str) and query.strip(), "empty query")
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    has_fts = "inputs_fts" in tables and len(query) >= 3
    escaped = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    result = {}
    specs = [("inputs", ["raw_text", "source_ref"]),
             ("rule_revisions", ["keyword", "aliases_json", "scope_json", "content"]),
             ("events", ["detail_json", "reply_summary"])]
    for table, fields in specs:
        result[table] = rows(db, "SELECT * FROM " + table + " WHERE " +
            " OR ".join(f + " LIKE ? ESCAPE '\\'" for f in fields) + " LIMIT 30",
            [escaped] * len(fields))
        if has_fts:
            hits = rows(db, "SELECT object_id FROM " + table + "_fts WHERE " + table +
                        "_fts MATCH ? LIMIT 30", ('"' + query.replace('"', '""') + '"',))
            key = {"inputs": "input_id", "rule_revisions": "rowid", "events": "event_id"}[table]
            for hit in hits:
                item = one(db, "SELECT * FROM " + table + " WHERE " + key + "=?", (hit["object_id"],))
                if item and item not in result[table]:
                    result[table].append(item)
    return dict(search_mode="mixed" if has_fts else "like_aliases", hits=result,
                disclaimer="未命中不代表无相关规则")
