"""Run frozen checks without holding a database write lock."""
import json
import os
import signal
import subprocess
import sys

from . import dag
from .common import Reject, canonical, hashes, now, path_in, require, sha, text
from .db import insert, one, rows
from .plans import add_decision, ident


def recent_failures(db, version, task):
    history = rows(db, "SELECT * FROM events WHERE plan_version=? AND task_id=? AND event_type IN('check_finished','unlocked') ORDER BY event_id DESC", (version, task))
    if not history or history[0]["event_type"] == "unlocked":
        return 0
    first, count = None, 0
    for event in history:
        d = json.loads(event["detail_json"])
        if event["event_type"] == "unlocked" or d.get("state") != "failed":
            break
        # Stable machine error grouping. No dependence on model-written reason strings.
        kind = (d.get("error_type"), d.get("error_fingerprint"))
        if first is None:
            first = kind
        if kind != first:
            break
        count += 1
    return count


def task(engine, key):
    item = one(engine.db, "SELECT * FROM plan_items WHERE plan_version=? AND item_id=? AND kind<>'plan'", (engine.version(), key))
    require(item, "unknown executable task")
    return item


def dependencies(engine, key):
    deps = rows(engine.db, "SELECT p.* FROM task_edges e JOIN plan_items p ON p.plan_version=e.plan_version "
                "AND p.item_id=e.prerequisite_id WHERE e.plan_version=? AND e.dependent_id=?", (engine.version(), key))
    require(all(d["status"] in ("verified", "accepted") for d in deps), "dependencies not verified")
    for d in rows(engine.db, "SELECT blocks_json FROM decisions WHERE status='pending'"):
        require(key not in json.loads(d["blocks_json"]) and "*" not in json.loads(d["blocks_json"]), "pending decision blocks task")


def submit(engine, key, payload):
    item = task(engine, key)
    require(text(payload.get("work")), "actual work description required")
    dependencies(engine, key)
    require(recent_failures(engine.db, engine.version(), key) < 3, "task locked: use unlock with new diagnosis")
    values = hashes(engine.root, dag.task_paths(engine.db, engine.version(), key))
    require(values and None not in values.values(), "missing artifact")
    engine.db.execute("UPDATE plan_items SET status='doing' WHERE plan_version=? AND item_id=?", (engine.version(), key))
    engine.event("submitted", key, data={"files": values, "work": payload["work"], "rule_bundle": dag.bundle(engine.db, engine.version(), key)["digest"]})
    return dict(task_id=key, state="submitted", artifact_hashes=values)


def begin(engine, key):
    item = task(engine, key)
    dependencies(engine, key)
    require(item["status"] not in ("verified", "accepted", "blocked"), "task not ready")
    require(recent_failures(engine.db, engine.version(), key) < 3, "task locked")
    engine.db.execute("UPDATE plan_items SET status='doing' WHERE plan_version=? AND item_id=?", (engine.version(), key))
    engine.event("begin", key, item["status"], "doing")
    return dict(task_id=key, state="doing")


def block(engine, key, payload):
    item = task(engine, key)
    data = dict(payload, task_id=key, blocks=payload.get("blocks", [key]))
    decision = add_decision(engine, data)
    engine.db.execute("UPDATE plan_items SET status='blocked' WHERE plan_version=? AND item_id=?", (engine.version(), key))
    engine.event("blocked", key, item["status"], "blocked", {"decision_id": decision})
    return dict(task_id=key, decision_id=decision)


def unlock(engine, key, reason):
    task(engine, key)
    require(text(reason) and recent_failures(engine.db, engine.version(), key) >= 3, "locked task and reason required")
    old = rows(engine.db, "SELECT detail_json FROM events WHERE event_type='unlocked' AND plan_version=? AND task_id=?", (engine.version(), key))
    require(all(json.loads(x["detail_json"]).get("reason") != reason for x in old), "provide a new diagnosis")
    engine.event("unlocked", key, data={"reason": reason})
    return dict(task_id=key, unlocked=True, state="not_verified")


def check(engine, key, ack):
    db, version = engine.db, engine.version()
    item = task(engine, key)
    dependencies(engine, key)
    require(recent_failures(db, version, key) < 3, "task locked: new diagnosis and unlock required")
    require(not one(db, "SELECT 1 FROM attempts WHERE plan_version=? AND task_id=? AND state='running'", (version, key)), "unfinished attempt, inspect and recover before retry")
    bundle = dag.bundle(db, version, key)
    frozen = {(r["rule_id"], r["rule_rev"]) for r in rows(db, "SELECT * FROM task_rules WHERE plan_version=? AND task_id=?", (version, key))}
    require(all(r["status"] == "active" for r in bundle["rules"] if (r["rule_id"],r["rule_rev"]) in frozen), "bound revision no longer active")
    require(set(map(tuple, bundle["ids"])) == frozen, "new exception/replacement requires plan coverage")
    if len(canonical(bundle["rules"])) > engine.rule_budget:
        if ack != bundle["digest"]:
            raise Reject("explicit rule acknowledgement required", "rules_unread", dict(
                rule_bundle_digest=bundle["digest"], rule_ids=bundle["ids"], missing_rule_reads=len(bundle["rules"]),
                expand="start --query rule --id RULE_ID; then work TASK --check --ack-rules DIGEST"))
        insert(db, "rule_acks", run_id=engine.run, plan_version=version, task_id=key,
               rule_bundle_digest=ack, ack_source="explicit_cli")
    criteria = rows(db, "SELECT * FROM criteria WHERE plan_version=? AND task_id=? ORDER BY criterion_id", (version, key))
    before = hashes(engine.root, dag.task_paths(db, version, key))
    require(before and None not in before.values(), "missing artifact")
    last = one(db, "SELECT * FROM events WHERE plan_version=? AND task_id=? AND event_type IN('submitted','stale') ORDER BY event_id DESC LIMIT 1", (version, key))
    require(last and last["event_type"] == "submitted" and json.loads(last["detail_json"])["files"] == before, "submit current files before check")
    attempt = ident("AT")
    deps = dag.dependency_evidence(db, version, key)
    insert(db, "attempts", attempt_id=attempt, plan_version=version, task_id=key, run_id=engine.run,
           criteria_digest=sha(criteria), rule_version_set_json=canonical(bundle["ids"]), artifact_before_json=canonical(before),
           dependency_evidence_json=canonical(deps), state="running", started_at=now())
    engine.event("check_started", key, data={"attempt_id": attempt})
    engine.commit_phase()
    checked_rev = engine.rev()
    results = []
    for c in criteria:
        cmd = json.loads(c["command_json"]) if c["command_json"] else None
        out = path_in(engine.root, ".hpp/evidence/" + attempt + "-" + sha(c["criterion_id"])[:12] + ".stdout", True)
        err = path_in(engine.root, out.with_suffix(".stderr").relative_to(engine.root), True)
        rc, error_type = None, None
        if cmd:
            try:
                with out.open("wb") as stdout, err.open("wb") as stderr:
                    options = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
                    proc = subprocess.Popen(cmd, cwd=engine.root, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                                            env=dict(os.environ, PYTHONUTF8="1"), **options)
                    try:
                        rc = proc.wait(timeout=engine.timeout)
                    except subprocess.TimeoutExpired:
                        if os.name == "nt":
                            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], stdin=subprocess.DEVNULL,
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        else:
                            os.killpg(proc.pid, signal.SIGKILL)
                        proc.wait()
                        error_type = "environment"
            except OSError as exc:
                out.write_bytes(b"")
                err.write_text(str(exc), encoding="utf8")
                error_type = "environment"
            if rc not in (0, None):
                error_type = "business"
        else:
            out.write_bytes(b"")
            err.write_bytes(b"")
        results.append((c, cmd, out, err, rc, error_type))
    db.execute("BEGIN IMMEDIATE")
    unchanged = engine.version() == version and engine.rev() == checked_rev
    after = hashes(engine.root, before)
    stable = after == before and unchanged and dag.bundle(db, version, key)["digest"] == bundle["digest"]
    failures = [x for x in results if x[4] != 0 or x[5]]
    state = "passed" if not failures and stable else "failed"
    pending_human = stable and failures and all(x[1] is None for x in failures)
    error_type = "runner" if not stable else None if pending_human else next((x[5] for x in failures if x[5]), "business" if failures else None)
    error_fingerprint = sha(dict(type=error_type, checks=[(x[0]["criterion_id"], x[4]) for x in results])) if error_type else None
    proof_ids = []
    for c, cmd, out, err, rc, failure in results:
        out_raw, err_raw = out.read_bytes(), err.read_bytes()
        outcome = "passed" if rc == 0 and stable and not failure else "unverified" if cmd is None else "failed"
        eid = ident("EV")
        insert(db, "evidence", evidence_id=eid, attempt_id=attempt, plan_version=version, task_id=key,
               criterion_id=c["criterion_id"], run_id=engine.run, criterion_sha256=c["criterion_sha256"],
               rule_version_set_json=canonical(bundle["ids"]), artifact_hashes_json=canonical(after),
               dependency_evidence_json=canonical(deps), check_command_json=canonical(cmd), exit_code=rc, outcome=outcome,
               stdout_path=out.relative_to(engine.root).as_posix(), stdout_sha256=sha(out_raw),
               stdout_snippet=out_raw[-1600:].decode("utf8", "replace"), stderr_path=err.relative_to(engine.root).as_posix(),
               stderr_sha256=sha(err_raw), diff_summary=canonical({k: [before[k], after[k]] for k in before if before[k] != after[k]}),
               artifact_summary="machine check " + outcome, created_at=now())
        proof_ids.append(eid)
        if outcome == "passed":
            for r in rows(db, "SELECT rule_id,rule_rev FROM criterion_rules WHERE plan_version=? AND task_id=? AND criterion_id=?",
                          (version, key, c["criterion_id"])):
                insert(db, "rule_coverage", evidence_id=eid, **r, explanation="frozen criterion " + c["criterion_id"])
    db.execute("UPDATE attempts SET state=?,artifact_after_json=?,error_type=?,error_fingerprint=?,error_reason=?,finished_at=? WHERE attempt_id=?",
               (state, canonical(after), error_type, error_fingerprint, "output/check failure" if failures else "concurrent or artifact change" if not stable else None, now(), attempt))
    db.execute("UPDATE plan_items SET status=? WHERE plan_version=? AND item_id=?", ("verified" if state == "passed" else "stale" if not stable else "doing", version, key))
    engine.event("check_finished", key, item["status"], "verified" if state == "passed" else "doing",
                 dict(attempt_id=attempt, state="awaiting_human" if pending_human else state, error_type=error_type, error_fingerprint=error_fingerprint), version=version)
    engine.aggregate()
    return dict(task_id=key, state="verified" if state == "passed" else "not_verified", evidence_ids=proof_ids,
                error_type=error_type, locked=recent_failures(db, version, key) >= 3)
