"""Backup and publish a verified, conservative import of v1 records."""
import json
import os
import shutil
import sqlite3
import tempfile
import uuid
from pathlib import Path

from . import db as store, plans, projector
from .common import canonical, now, require, sha
from .db import insert, one, rows
from .engine import Engine


def migrate(root, source, backup_dir):
    root, source = Path(root).resolve(), Path(source).absolute().resolve()
    target = root / ".hpp"
    require(not target.exists(), "target exists; migration refuses to overwrite")
    require(source.is_file(), "source missing")
    old_roots = [root / ".harness/flow.db", root / "harness-project-plan/state/flow.db"]
    require(sum(p.exists() for p in old_roots) < 2, "two legacy baselines, resolve ownership")
    backup_dir = Path(backup_dir).resolve()
    require(backup_dir != source and backup_dir != target and target not in backup_dir.parents,
            "backup must not overwrite source or create migration target")
    with sqlite3.connect(source.as_uri() + "?mode=ro", uri=True) as old:
        old.row_factory = sqlite3.Row
        require(old.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "source database corrupt")
        tables = {r[0] for r in old.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        require(tables <= {"log", "user_inputs", "journal"} and "log" in tables, "unknown source schema")
        require([r[1] for r in old.execute("PRAGMA table_info(log)")] == ["version", "id", "state", "action", "evidence", "stamp"], "unknown legacy log schema")
        logs = rows(old, "SELECT rowid,* FROM log ORDER BY rowid")
        originals = rows(old, "SELECT * FROM user_inputs") if "user_inputs" in tables else []
        journal = rows(old, "SELECT * FROM journal") if "journal" in tables else []
        for row in logs:
            json.loads(row["evidence"])
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup = backup_dir / ("hpp-v1-" + uuid.uuid4().hex + ".db")
        with sqlite3.connect(backup) as copy:
            old.backup(copy)
            require(copy.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "backup corrupt")
    source_digest = sha(dict(logs=logs, inputs=originals, journal=journal))
    temp = Path(tempfile.mkdtemp(prefix=".hpp-migrate-", dir=str(root)))
    staging = temp / ".hpp"
    staging.mkdir()
    (staging / "evidence").mkdir()
    engine = None
    try:
        store.initialize(staging / "state.db", "P" + uuid.uuid4().hex)
        engine = Engine(temp, run_id="MIG" + uuid.uuid4().hex)
        engine.db = store.connect(staging / "state.db", run_id=engine.run)
        d = engine.db
        d.execute("BEGIN IMMEDIATE")
        insert(d, "runs", run_id=engine.run, turn_id="migration", actor_id="migration", actor_origin="migration",
               started_at=now(), state="running", request_id=engine.run, request_digest=source_digest)
        for u in originals:
            insert(d, "inputs", input_id=u["id"], raw_text=u["body"], source_ref=u["source"],
                   raw_sha256=sha(u["body"].encode("utf8")), redacted=int(u["redacted"]), status="captured", capture_run=engine.run,
                   created_at=u["recorded"])
        for row in logs:
            engine.event("legacy_event", data=dict(source_rowid=row["rowid"], original=row, verification="historical_unverified"))
            if row["state"] == "approved":
                old = json.loads(row["evidence"])
                definitions, refs = [], []
                for rid, content in old.get("requirements", {}).items():
                    key = "legacy-" + str(row["rowid"]) + "-" + rid
                    plans.rules(engine, {"rules": [dict(rule_id=key, rule_rev=1, keyword=rid, content=content,
                        source_type="INFERRED", sources=[], confirm_source="legacy approved snapshot; user origin unverified")]})
                    refs.append([key, 1])
                if not refs:
                    key = "legacy-goal-" + str(row["rowid"])
                    plans.rules(engine, {"rules": [dict(rule_id=key, rule_rev=1, content="Legacy goal requires renewed validation", source_type="INFERRED",
                        confirm_source="legacy snapshot", sources=[])]})
                    refs = [[key, 1]]
                edges = []
                previous_gate = None
                for si, stage in enumerate(old["stages"]):
                    parent = "legacy-stage-" + str(si)
                    definitions.append(dict(id=parent, kind="plan", title=stage["goal"], objective=stage["goal"]))
                    for t in [*stage["tasks"], stage["gate"]]:
                        gate = t is stage["gate"]
                        criterion = dict(id="legacy-check", description=t["accept"], expected={"legacy": True},
                            kind="command" if "cmd" in t else "human", watch=t.get("watch") or ["legacy-artifact-requires-mapping"], rules=refs)
                        if "cmd" in t:
                            criterion["command"] = t["cmd"]
                        definitions.append(dict(id=t["id"], parent_id=parent, kind="gate" if gate else "task",
                            title=t.get("action", t["accept"]), objective=t["accept"], rules=refs, criteria=[criterion]))
                        for field, kind in [("start", "order_only"), ("integrate", "verify_dep")]:
                            edges.extend(dict(dependent=t["id"], prerequisite=x, type=kind) for x in t.get(field, []))
                        if previous_gate:
                            edges.append(dict(dependent=t["id"], prerequisite=previous_gate, type="order_only"))
                    edges.extend(dict(dependent=stage["gate"]["id"], prerequisite=x["id"], type="verify_dep") for x in stage["tasks"])
                    previous_gate = stage["gate"]["id"]
                plans.approve(engine, dict(version_id="legacy-" + old["version"], goal=old.get("contract", {}).get("purpose", "Legacy plan; verify original goal"),
                    non_goals=["No inherited human acceptance"], items=definitions, edges=edges), str(row["action"] or "legacy source unspecified"))
        for j in journal:
            require(one(d, "SELECT 1 FROM inputs WHERE input_id=?", (j["input_id"],)), "legacy journal references missing input")
            engine.event("legacy_journal", input_ref=j["input_id"], summary=j["summary"], data={"original": j})
        insert(d, "migrations", migration_id=engine.run, source_schema="v1", target_schema=2, source_digest=source_digest,
               backup_path=str(backup), backup_digest=sha(backup.read_bytes()), engine_version=store.ENGINE_VERSION, result="verified_import", completed_at=now())
        d.execute("UPDATE runs SET state='committed',finished_at=?,result_json=? WHERE run_id=?", (now(), canonical({"imported": True}), engine.run))
        engine.commit_phase()
        require(not d.execute("PRAGMA foreign_key_check").fetchall(), "migration reference failure")
        require(d.execute("SELECT count(*) FROM inputs").fetchone()[0] == len(originals), "input count mismatch")
        require(d.execute("SELECT count(*) FROM events WHERE event_type='legacy_event'").fetchone()[0] == len(logs), "history count mismatch")
        for u in originals:
            require(one(d, "SELECT raw_sha256 FROM inputs WHERE input_id=?", (u["id"],))["raw_sha256"] == sha(u["body"].encode("utf8")), "input content mismatch")
        projector.render(d, temp)
        d.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        engine.close()
        engine = None
        os.replace(staging, target)
        return dict(migrated=True, backup=str(backup), source_digest=source_digest, inputs=len(originals), events=len(logs),
                    verification="historical evidence retained, all tasks require revalidation")
    finally:
        if engine:
            engine.close()
        require(temp.resolve().parent == root and temp.name.startswith(".hpp-migrate-"), "unexpected migration cleanup path")
        shutil.rmtree(temp)
