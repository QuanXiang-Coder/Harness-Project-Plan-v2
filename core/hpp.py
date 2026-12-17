"""Five-action CLI. All normal output is a single hpp/2 JSON object."""
import argparse
import json
import sqlite3
import sys
import uuid
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).absolute().resolve().parents[1]))
    __package__ = "core"
sys.dont_write_bytecode = True

from . import compact, dag, db as store, plans, projector, review
from .common import Reject, canonical, now, path_in, require, text
from .db import one, rows
from .engine import Engine

ROOT = Path(__file__).absolute().resolve().parents[1]
OPERATIONS = {
    "start": {"query": "read", "init": "write", "migrate": "write", "rebuild-views": "projection"},
    "input": {"capture": "write", "dispose": "write", "decision": "write", "resolve": "write", "reply": "write"},
    "plan": {"check": "read", "approve": "write", "rules": "write", "activate": "write"},
    "work": {"begin": "write", "submit": "write", "check": "execute", "block": "write", "unlock": "write", "recover": "write"},
    "review": {"query": "read", "compact-preview": "read", "compact": "write", "submit": "write", "request-human": "write", "accept": "write", "turn-end": "read"}}


class JsonParser(argparse.ArgumentParser):
    def error(self, message):
        raise Reject(message, "arguments")


def parser():
    p = JsonParser()
    p.add_argument("action", choices=OPERATIONS)
    p.add_argument("task", nargs="?")
    p.add_argument("--project-root", default=".")
    p.add_argument("--request-id", default=None)
    p.add_argument("--expect-rev", type=int)
    p.add_argument("--turn-id", default="local-turn")
    p.add_argument("--plan-version")
    p.add_argument("--task", dest="task_option")
    p.add_argument("--project", action="store_true")
    p.add_argument("--rule-budget", type=int, default=1800)
    p.add_argument("--timeout", type=float, default=600)
    ops = p.add_mutually_exclusive_group()
    ops.add_argument("--compact", nargs="?", const="")
    for flag in ("init", "rebuild-views", "capture-only", "begin", "unlock", "turn-end", "request-human"):
        ops.add_argument("--" + flag, action="store_true")
    for flag in ("migrate", "dispose", "resolve-decision", "decision", "reply-summary", "check", "approve", "rules", "activate", "submit", "block", "recover", "accept", "query"):
        ops.add_argument("--" + flag, nargs="?" if flag == "check" else None, const="" if flag == "check" else None)
    p.add_argument("--file")
    p.add_argument("--source")
    p.add_argument("--id")
    p.add_argument("--input-ref")
    p.add_argument("--text")
    p.add_argument("--page", type=int, default=0)
    p.add_argument("--limit", type=int, default=30)
    p.add_argument("--reason")
    p.add_argument("--ack-rules")
    p.add_argument("--review-id")
    p.add_argument("--mode", choices=("ASK_USER", "BLOCKED", "PLAN_DISCUSS", "WORK_DONE"), default="WORK_DONE")
    p.add_argument("--backup-dir")
    p.add_argument("--redacted", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    return p


def payload(file):
    require(file, "JSON payload file required")
    raw = sys.stdin.buffer.read() if file == "-" else Path(file).read_bytes()
    data = json.loads(raw.decode("utf8"))
    require(isinstance(data, dict), "JSON payload must be an object")
    return data


def choose(a):
    values = {"init": a.init, "rebuild-views": a.rebuild_views, "migrate": a.migrate,
        "dispose": a.dispose, "resolve": a.resolve_decision, "decision": a.decision, "reply": a.reply_summary,
        "check": a.check is not None, "approve": a.approve, "rules": a.rules, "activate": a.activate,
        "begin": a.begin, "submit": a.submit, "block": a.block, "unlock": a.unlock, "recover": a.recover,
        "accept": a.accept, "turn-end": a.turn_end, "request-human": a.request_human, "query": a.query,
        "compact-preview": a.compact == "", "compact": a.compact if a.compact else None}
    op = next((k for k, v in values.items() if v is not None and v is not False), None)
    if op is None:
        op = "capture" if a.action == "input" else "query" if a.action in ("start", "review") else None
    require(op in OPERATIONS[a.action], "operation not valid for this action")
    require(not a.dry_run or a.action == "review" and op in ("query", "compact-preview"), "dry-run cannot mutate")
    require(not a.capture_only or a.action == "input" and op == "capture", "capture-only only records input")
    return op


def query(engine, a, op):
    if a.action == "start" and a.query == "schema":
        return dict(schema_version=2, engine_version=store.ENGINE_VERSION, operations=OPERATIONS,
                    payload_guide="manuals/interface.md", receipt_verifier="external host HMAC-SHA256 config")
    if not engine.path.is_file():
        return dict(status="uninitialized", gates=[{"type": "no_approved_plan"}])
    engine.db = store.connect(engine.path, readonly=True)
    d = engine.db
    require(one(d, "SELECT schema_version FROM project_state")["schema_version"] == 2, "unsupported schema")
    version = a.plan_version if hasattr(a, "plan_version") and a.plan_version else engine.version()
    if a.action == "plan":
        data = payload(a.check)
        plans.validate_plan(d, data)
        for t in data["items"]:
            for c in t.get("criteria", []):
                for path in c["watch"]:
                    path_in(engine.root, path)
        return dict(valid=True, review_required=True, plan_digest=store.sha(data))
    if a.action == "review" and op == "turn-end":
        raw = rows(d, "SELECT input_id FROM inputs i JOIN runs r ON r.run_id=i.capture_run WHERE r.turn_id=?", (a.turn_id,))
        # Reply summaries may refer to an input captured in a prior host callback.
        raw += rows(d, "SELECT input_ref AS input_id FROM events WHERE turn_id=? AND input_ref IS NOT NULL", (a.turn_id,))
        open_runs = rows(d, "SELECT run_id FROM runs WHERE turn_id=? AND state='running'", (a.turn_id,))
        return dict(turn_end=dict(allowed=bool(raw) and not open_runs, mode=a.mode,
                                 input_refs=sorted({r["input_id"] for r in raw}), unfinished_runs=open_runs,
                                 observed_inputs_only=True))
    if a.action == "review" and op == "compact-preview":
        return compact.preview(d)
    if a.action == "review":
        if a.task:
            item = one(d, "SELECT * FROM plan_items WHERE plan_version=? AND item_id=?", (version, a.task))
            require(item and item["kind"] != "plan", "unknown task")
            drift = dag.drift(d, engine.root, version)
            return dict(task_verification=dict(task_id=a.task, status=item["status"],
                valid=item["status"] in ("verified", "accepted") and a.task not in drift["would_invalidate"],
                evidence=dag.latest_evidence(d, version, a.task)), **drift)
        return dict(project_acceptance=review.state(d, engine.root, version))
    kind = a.query or "state"
    require(a.page >= 0 and 1 <= a.limit <= 100, "invalid pagination")
    if kind == "state":
        result = projector.card(d, engine.root, dag.drift(d, engine.root, version))
        result.update(projection_status=projector.status(d, engine.root), project_acceptance=review.state(d, engine.root, version))
        return result
    if kind == "search":
        return store.search(d, a.text)
    if kind == "summary":
        return compact.current(d)
    mapping = {"input": ("inputs", "input_id"), "rule": ("rule_revisions", "rule_id"),
               "plan": ("plan_versions", "version_id"), "task": ("plan_items", "item_id"),
               "evidence": ("evidence", "evidence_id"), "events": ("events", "task_id")}
    require(kind in mapping, "unknown query")
    table, key = mapping[kind]
    params, clauses = [], []
    if a.id:
        clauses.append(key + "=?")
        params.append(a.id)
    if table in ("plan_items", "evidence", "events") and version:
        clauses.append("plan_version=?")
        params.append(version)
    data = rows(d, "SELECT * FROM " + table + (" WHERE " + " AND ".join(clauses) if clauses else "") +
                " ORDER BY rowid LIMIT ? OFFSET ?", [*params, a.limit+1, a.page*a.limit])
    if kind == "task" and a.id and data:
        b = dag.bundle(d, version, a.id)
        size = len(canonical(b["rules"]))
        return dict(items=data[:a.limit], rule_bundle_digest=b["digest"], rule_ids=b["ids"],
                    rules=b["rules"] if size <= a.rule_budget else [], missing_rule_reads=len(b["rules"]) if size > a.rule_budget else 0)
    return dict(items=data[:a.limit], next_page=a.page+1 if len(data) > a.limit else None)


def main(argv=None):
    a = parser().parse_args(argv)
    require(not (a.task and a.task_option), "specify task once")
    a.task = a.task or a.task_option
    require(not a.project or a.action == "review" and not a.task, "project review cannot also select a task")
    op = choose(a)
    engine = Engine(a.project_root, turn_id=a.turn_id, rule_budget=a.rule_budget, timeout=a.timeout)
    require(engine.root.is_dir(), "business root missing")
    action = a.action
    reply = dict(protocol="hpp/2", action=action, operation=op, mode=OPERATIONS[action][op],
                 guidance="", data=None, errors=[], warnings=[], code=0)
    file = ROOT / "cards" / ("input_triage.md" if action == "input" else "work_step.md" if action in ("work", "start") else "review_gate.md")
    if action == "plan":
        reply["manual_hint"] = "manuals/plan_boundary.md"
    elif action == "review" and op in ("submit", "query", "request-human"):
        reply["manual_hint"] = "manuals/verify_audit.md"
    if file.is_file() and not a.capture_only:
        reply["guidance"] = file.read_text(encoding="utf8")
    try:
        if action == "start" and op == "init":
            require(not (engine.root / ".hpp").is_symlink(), "linked management directory")
            if not engine.path.exists():
                if (engine.root / ".hpp").exists():
                    require(not list((engine.root / ".hpp").iterdir()), "nonempty .hpp without database")
                (engine.root / ".hpp/evidence").mkdir(parents=True, exist_ok=True)
                store.initialize(engine.path, "P" + uuid.uuid4().hex)
            engine.db = store.connect(engine.path, readonly=True)
            require(one(engine.db, "SELECT schema_version FROM project_state")["schema_version"] == 2, "migration required")
            projector.render(engine.db, engine.root)
            reply["data"] = dict(initialized=True, database=str(engine.path), business_rows=0 if engine.rev()==0 else None)
        elif action == "start" and op == "migrate":
            from .migrate import migrate
            require(a.backup_dir, "backup-dir required")
            reply["data"] = migrate(engine.root, a.migrate, a.backup_dir)
        elif action == "start" and op == "rebuild-views":
            require(engine.path.is_file(), "not initialized")
            engine.db = store.connect(engine.path, readonly=True)
            projector.render(engine.db, engine.root)
            reply["data"] = dict(rebuilt=True, business_replayed=False)
        elif reply["mode"] == "read":
            reply["query_id"] = "Q" + uuid.uuid4().hex
            reply["data"] = query(engine, a, op)
            data = reply["data"]
            if action == "review":
                passed = True if op == "compact-preview" else data.get("turn_end", {}).get("allowed") if op == "turn-end" else data.get("task_verification", {}).get("valid") if a.task else data.get("project_acceptance", {}).get("status") == "ACCEPTED"
                reply["code"] = 0 if passed else 2
        else:
            require(engine.path.is_file(), "run start --init first")
            if action == "input" and op == "capture":
                require(a.file and text(a.source), "file and source required")
                raw = sys.stdin.buffer.read() if a.file == "-" else Path(a.file).read_bytes()
                data = dict(raw_text=raw.decode("utf8"), source_ref=a.source, redacted=a.redacted)
                if a.id:
                    data["input_id"] = a.id
            elif op == "reply":
                data = dict(input_ref=a.input_ref, reply_summary=a.reply_summary, actions_and_checks=payload(a.file).get("actions_and_checks", []))
            elif op in ("begin", "check", "unlock"):
                data = {}
            elif op == "activate":
                data = dict(version_id=a.activate)
            elif op == "request-human":
                data = dict(review_id=a.review_id)
            else:
                attr = "resolve_decision" if op == "resolve" else op
                data = payload(getattr(a, attr))
            if action == "review" and op == "submit" and a.task:
                require(not data.get("task_id") or data["task_id"] == a.task, "review task mismatch")
                data["task_id"] = a.task
            reply.update(engine.write(action, op, data, a.request_id or "REQ"+uuid.uuid4().hex, a.expect_rev,
                                      source=a.source, task_id=a.task, ack=a.ack_rules, reason=a.reason,
                                      **({"capture_only": True} if a.capture_only else {})))
        if engine.db:
            reply["state_rev"] = engine.rev()
    finally:
        engine.close()
    print(canonical(reply))
    return reply["code"]


def entry():
    sys.stdout.reconfigure(encoding="utf8")
    sys.stderr.reconfigure(encoding="utf8")
    try:
        return main()
    except (Reject, ValueError, KeyError, TypeError, OSError, sqlite3.Error) as exc:
        print(canonical(dict(protocol="hpp/2", code=2, errors=[str(exc)], error_type=getattr(exc, "kind", "request"), saved=False)))
        return 2


if __name__ == "__main__":
    sys.exit(entry())
