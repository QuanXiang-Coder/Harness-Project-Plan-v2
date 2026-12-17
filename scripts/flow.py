"""Local strict Harness scheduler. Run in the project root."""
import argparse
import datetime
import hashlib
import json
import re
import sqlite3
import subprocess
import sys
sys.dont_write_bytecode = True
import workbook as wb
import records
import local_ops as ops
import context_map as cm
import planning
import intake
import journal
import interface
from pathlib import Path

LEGACY = (records.LEGACY / "flow.db").is_file()
ROOT = records.LEGACY if LEGACY else records.HOME / "state"
DB = ROOT / "flow.db"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def valid(value):
    return isinstance(value, str) and bool(value.split())


def validate(plan):
    require(valid(plan["version"]) and plan["stages"], "missing version or stages")
    cm.validate(plan, wb.entries(plan))
    planning.validate(plan)
    for entry in wb.entries(plan):
        require(isinstance(entry.get("watch", []), list), "watch must be a file list")
        wb.fingerprint(entry)
    known = set()
    for stage in plan["stages"]:
        tasks = stage["tasks"]
        require(tasks and valid(stage["goal"]), "empty stage")
        pending = {}
        for entry in [*tasks, stage["gate"]]:
            key = entry["id"]
            require(re.fullmatch(r"[A-Za-z0-9_-]+", key) and key not in known | pending.keys(),
                    f"duplicate or invalid ID {key}")
            require(valid(entry["accept"]), f"missing acceptance: {key}")
            cmd = entry.get("cmd")
            manual = entry.get("reviewer")
            require(("cmd" in entry) != ("reviewer" in entry) and
                    (valid(manual) or (isinstance(cmd, list) and cmd and all(valid(x) for x in cmd))),
                    f"invalid check: {key}")
            for field in ("start", "integrate"):
                require(isinstance(entry.get(field, []), list), field)
            pending[key] = set(entry.get("start", []) + entry.get("integrate", []))
        pending[stage["gate"]["id"]].update(t["id"] for t in tasks)
        while pending:
            ready = [k for k, deps in pending.items() if deps <= known]
            require(ready, f"cycle, unknown or later dependency: {pending}")
            for k in ready:
                known.add(k)
                del pending[k]


def ensure_schema(db):
    """Create all three tables together on first use without changing existing rows."""
    db.execute("CREATE TABLE IF NOT EXISTS log(version, id, state, action, evidence, stamp)")
    intake.ensure(db)
    journal.ensure(db)


def append(db, version, key, state, action, evidence=None):
    db.execute("INSERT INTO log VALUES(?,?,?,?,?,?)", (
        version, key, state, action, json.dumps(evidence, ensure_ascii=False),
        datetime.datetime.now(datetime.timezone.utc).isoformat()))


def view(plan, latest):
    done = {k for k, row in latest.items() if row["state"] == "passed"}
    for stage in plan["stages"]:
        gate = stage["gate"]
        if gate["id"] in done:
            continue
        tasks = {t["id"]: t for t in stage["tasks"] if t["id"] not in done}
        if not tasks:
            tasks[gate["id"]] = gate
        result = {}
        for key, entry in tasks.items():
            row = latest.get(key, {})
            start = sorted(set(entry.get("start", [])) - done)
            integrate = sorted(set(entry.get("integrate", [])) - done)
            result[key] = dict(entry, state=row.get("state", "todo"), waiting=start,
                               planned_action=entry.get("action", entry["accept"]),
                               verify_after=integrate, action=row.get("action", entry.get("action", entry["accept"])),
                               evidence=row.get("evidence"))
        ready = [k for k, t in result.items() if not t["waiting"] and
                 t["state"] != "blocked" and not (t["verify_after"] and t["state"] == "prepared")]
        ready.sort(key=lambda k: result[k]["state"] not in ("failed", "active"))
        return dict(version=plan["version"], stage=stage["goal"], ready=ready,
                    next=ready[0] if ready else None, items=result, complete=False)
    return dict(version=plan["version"], complete=True, ready=[], items={}, next=None)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("op", choices=list(interface.OPS))
    parser.add_argument("--json", action="store_true", help="return one hpp/1 JSON object")
    parser.add_argument("key", nargs="?")
    parser.add_argument("--source")
    parser.add_argument("--action")
    parser.add_argument("--reviewer")
    parser.add_argument("--change")
    parser.add_argument("--budget", type=int, default=4096)
    parser.add_argument("--step", action="append", default=[])
    parser.add_argument("--related", action="append", default=[])
    parser.add_argument("--input", action="append", default=[])
    parser.add_argument("--file")
    parser.add_argument("--redacted", action="store_true")
    parser.add_argument("--summary")
    parser.add_argument("--work")
    parser.add_argument("--verification")
    parser.add_argument("--limit", type=int, default=15)
    parser.add_argument("--index", type=int)
    args = parser.parse_args()
    require(512 <= args.budget <= 32768, "budget must be 512..32768 characters")
    op, key = args.op, args.key
    if op == "describe":
        print(cm.compact(interface.describe(key)))
        return
    if LEGACY and (records.HOME / "state/flow.db").exists():
        raise ValueError("two baselines found, resolve before writing")
    if op in ("init", "retire", "restore"):
        records.init()
        if op == "init":
            records.localize()
            if not DB.exists():
                journal.render(plan={})
        if op == "retire":
            print(records.retire(key, args.source, args.action))
        elif op == "restore":
            print(records.restore(key))
        else:
            print(records.HOME)
        return
    if not LEGACY:
        records.safe(records.HOME, DB)
    require(not args.input or op in ("inbox","record"), "--input belongs to inbox or record")
    if op in ("record", "search", "sync") and LEGACY:
        raise ValueError("legacy storage: keep using log")
    if op == "search":
        require(valid(key) and 1 <= args.limit <= 100, "search requires text and limit 1..100")
        if not DB.is_file():
            print("[]")
            return
        with sqlite3.connect(DB.resolve().as_uri() + "?mode=ro", uri=True) as reader:
            reader.row_factory = sqlite3.Row
            tables = {r[0] for r in reader.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "user_inputs" not in tables:
                print("[]")
                return
            if "journal" not in tables:
                reader.execute("CREATE TEMP TABLE journal(id,input_id,summary,work,verification,refs,stamp)")
            print(cm.compact(journal.search(reader, key, args.limit)))
        return
    if op == "sync" and not DB.exists():
        require(records.HOME.is_dir(), "run init first")
        print(cm.compact(dict(preserved=journal.render(plan={}))))
        return
    if op in ("capture", "record"):
        require(not LEGACY, "capture requires project storage")
        if not DB.exists():
            # Validate the very first message before creating persistent storage.
            with sqlite3.connect(":memory:") as probe:
                intake.ensure(probe)
                if op == "capture":
                    intake.capture(probe, args)
                else:
                    journal.ensure(probe)
                    journal.record(probe, args)
        records.init()
    if op == "doctor":
        report = ops.doctor(DB, key)
        print(cm.compact(report))
        return int(bool(report["missing"]))
    if op in ("approve", "review"):
        raw = Path(key).read_bytes()
        content = raw.decode("utf-8-sig")
        plan = wb.parse_markdown(content) if Path(key).suffix.lower() == ".md" else json.loads(content)
        validate(plan)
        if op == "review":
            print(json.dumps(plan, ensure_ascii=False, indent=2), digest(raw))
            return
        require(args.change == digest(raw) and valid(args.source), "need reviewed hash and approval source")
        if not LEGACY:
            records.init()
    elif not DB.exists() and op not in ("capture","record"):
        if op == "audit":
            print(cm.compact(cm.audit({}, [], wb)))
            return
        require(op == "status", "no strict baseline")
        print("legacy: use WORK_LIST.md and status_report.py")
        return

    with sqlite3.connect(DB, timeout=2) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        ensure_schema(db)
        if op == "record":
            journal.record(db, args)
            db.commit()
            db.execute("BEGIN IMMEDIATE")
            print(cm.compact(dict(recorded=key, preserved=journal.render(db))))
            return
        rows = [dict(r) for r in db.execute("SELECT * FROM log ORDER BY rowid")]
        versions = [r for r in rows if r["state"] == "approved"]
        if op == "approve":
            require(all(r["version"] != plan["version"] for r in versions), "reuse of plan version")
            append(db, plan["version"], "@plan", "approved", args.source, plan)
            versions.append({"evidence": json.dumps(plan)})
        baseline = json.loads(versions[-1]["evidence"]) if versions else {}
        if op == "lookup":
            print(cm.compact(intake.lookup(db, rows, baseline, key)))
            return
        if op == "capture":
            intake.capture(db, args)
            intake.render(db, rows, baseline)
            print(cm.compact(dict(captured=key, redacted=args.redacted)))
            return
        if op == "inbox":
            require(valid(key) and valid(args.action) and (valid(args.source) or args.input),
                    "need ID, source and request")
            origin = intake.source(db, args)
            if not versions:
                require(args.input and not args.related, "before approval supply --input without --related")
                prior = next((r for r in reversed(rows) if r["state"] == "inbox" and r["id"] == key), None)
                if not prior or prior["action"] != args.action or json.loads(prior["evidence"]) != origin:
                    append(db, "@draft", key, "inbox", args.action, origin)
                intake.render(db, [dict(r) for r in db.execute("SELECT * FROM log ORDER BY rowid")], {})
                return
        if not versions and op == "sync":
            records.init()
            journal.ensure(db)
            intake.render(db, rows, {})
            print(cm.compact(dict(preserved=journal.render(db, {}))))
            return
        if not versions and op in ("status", "audit"):
            print(cm.compact(cm.audit({}, rows, wb)))
            return
        require(versions, "missing approved plan")
        plan = json.loads(versions[-1]["evidence"])
        version = plan["version"]
        if op == "audit":
            print(cm.compact(cm.audit(plan, rows, wb, legacy=LEGACY)))
            return
        if op == "lessons":
            print(cm.compact(ops.lessons(rows, key)))
            return
        if op == "impact":
            print(cm.compact(cm.impact(plan, rows, key, wb)))
            return
        if op == "trace":
            task = next((t for t in wb.entries(plan) if t["id"] == key), None)
            require(task, "unknown task ID")
            print(cm.compact(dict(task=task, version=version,
                                  requirements={k: plan["requirements"][k] for k in task.get("refs", [])})))
            return
        if op == "log":
            for row in rows:
                if not key or row["id"] == key:
                    print(json.dumps(row, ensure_ascii=False))
            return
        latest = {r["id"]: r for r in rows if r["version"] == version and
                  r["state"] not in ("approved", "inbox", "split", "step", "backlog", "linked")}
        def invalidate(keys, reason, action):
            for k in sorted(wb.affected(plan, keys)):
                if k in latest:
                    note = action if k in keys else "revalidate after " + ",".join(keys)
                    append(db, version, k, "todo", note, reason)
                    latest[k] = dict(state="todo", action=note, evidence=json.dumps(reason))

        stale = wb.changed(plan, latest)
        if stale:
            invalidate(stale, "watch files changed", "inspect changed files and rerun acceptance")
            expected = db.execute("SELECT count(*) FROM log").fetchone()[0]
            db.commit()
            db.execute("BEGIN IMMEDIATE")
            rows = [dict(r) for r in db.execute("SELECT * FROM log ORDER BY rowid")]
            require(len(rows) == expected, "refresh state")
        current = view(plan, latest)
        planning.apply_changes(plan, current, rows, cm, wb)
        code = 0
        if op == "backlog":
            require(plan.get("contract") and valid(key) and valid(args.source) and valid(args.action)
                    and key not in plan["requirements"] and key not in cm.incoming(rows),
                    "need v2 and a separate backlog ID, source and action")
            append(db, version, key, "backlog", args.action, args.source)
        elif op == "inbox":
            prior = next((r for r in reversed(rows) if r["state"] == "inbox" and r["id"] == key), None)
            related = planning.linked(rows, key)
            supplied = set(args.related)
            require(not supplied or (plan.get("contract") and
                    supplied <= {t["id"] for t in wb.entries(plan)}), "unknown related item or legacy plan")
            if not prior or prior["action"] != args.action or json.loads(prior["evidence"]) != origin or supplied - related:
                append(db, version, key, "inbox", args.action, origin)
                if supplied - related:
                    append(db, version, key, "linked", "explicit task links", sorted(related | supplied))
                if plan.get("contract") and args.action != plan["requirements"].get(key):
                    updated = [dict(r) for r in db.execute("SELECT * FROM log ORDER BY rowid")]
                    impact = cm.impact(plan, updated, key, wb)
                    invalidate(impact["direct"], "input changed: " + key, "重新核对 " + key)
        elif op in ("split", "step"):
            require(key in current["ready"], "task must be executable")
            state = ops.progress(ops.history(rows, version, key))
            action, evidence = ops.step_event(args, state, wb)
            append(db, version, key, op, action, evidence)
            next_index = state["completed"] + 1
            resume = action if op == "split" else (
                state["steps"][next_index] if next_index < len(state["steps"]) else "run original acceptance")
            append(db, version, key, "active", resume)
        elif op == "recheck":
            impact = cm.impact(plan, rows, key, wb)
            require(impact["direct"] and valid(args.change) and valid(args.action),
                    "need mapped requirement, reason and action")
            invalidate(impact["direct"], key + " / " + args.change, args.action)
        elif op == "reopen":
            require(valid(args.change) and valid(args.action) and
                    latest.get(key, {}).get("state") == "passed", "need passed item and reason")
            invalidate([key], args.change, args.action)
        elif op not in ("status", "approve", "next", "finish", "sync"):
            require(key in current["items"], "locked stage or completed item")
            item = current["items"][key]
            require(valid(args.action), "supply next action or confirmation result")
            if op == "unblock":
                require(latest.get(key, {}).get("state") == "blocked" and
                        item["action"] == latest[key]["action"], "resolve changed input first")
                require(item["state"] == "blocked" and valid(args.change), "need unblock evidence")
            else:
                require(key in current["ready"], "not executable")
            state = {"begin": "active", "block": "blocked", "unblock": "active",
                     "prepare": "prepared"}.get(op)
            evidence = args.change
            if op == "submit":
                require(plan.get("contract"), "submit requires v2")
                files = wb.fingerprint(item)
                require(None not in files.values(), "missing implementation files")
                state, evidence = "submitted", dict(files=files)
            if op in ("check", "confirm"):
                if plan.get("contract"):
                    require(item["state"] == "submitted" and
                            json.loads(item["evidence"])["files"] == wb.fingerprint(item),
                            "submit current implementation before verification")
                require(not item["verify_after"], "integration pending")
                work = ops.progress(ops.history(rows, version, key))
                require(not work["remaining"], "finish pending steps before acceptance")
                before = wb.fingerprint(item)
                require(None not in before.values(), "missing watched file")
                if op == "confirm":
                    require("reviewer" in item and args.reviewer == item["reviewer"] and
                            valid(args.source) and args.source != versions[-1].get("action"),
                            "need independent review reference and named reviewer")
                    require(not any(r["state"] == "passed" and json.loads(r["evidence"]).get("source")
                                    == args.source for r in rows), "reused confirmation")
                    evidence = dict(source=args.source, reviewer=args.reviewer, files=before)
                    state = "passed"
                else:
                    require("cmd" in item, "manual acceptance required")
                    diagnostic = ops.guard(work, before, args, wb)
                    previous = next((r for r in reversed(rows) if r["version"] == version and
                                     r["id"] == key and r["state"] in ("failed", "passed")), None)
                    if previous and previous["state"] == "failed":
                        require(valid(args.change) and args.change != json.loads(previous["evidence"]).get("change"),
                                "provide new diagnostic evidence or fix")
                    append(db, version, key, "active", args.action, dict(cmd=item["cmd"], change=args.change))
                    db.commit()
                    db.execute("BEGIN IMMEDIATE")
                    require(db.execute("SELECT count(*) FROM log").fetchone()[0] == len(rows)+1,
                            "state changed, refresh")
                    try:
                        run = subprocess.run(item["cmd"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                             timeout=600, stdin=subprocess.DEVNULL)
                        output, rc = run.stdout, run.returncode
                    except (OSError, subprocess.TimeoutExpired) as exc:
                        output, rc = str(exc).encode(), None
                    stable = before == wb.fingerprint(item)
                    evidence = dict(cmd=item["cmd"], files=before, stable=stable, exit=rc, tail=output[-1600:].decode("utf-8", "replace"),
                                    sha256=digest(output), change=args.change, diagnostic=diagnostic)
                    state = "passed" if rc == 0 and stable else "failed"
                    code = int(state == "failed")
            append(db, version, key, state, args.action, evidence)
            latest[key] = dict(state=state, action=args.action, evidence=json.dumps(evidence, ensure_ascii=False))
            print(json.dumps(latest[key], ensure_ascii=False))
        stale = wb.changed(plan, latest) if op in ("check", "confirm") else []
        if stale:
            invalidate(stale, "inputs changed during check", "inspect changed inputs")
            code = 1
        db.commit()
        db.execute("BEGIN IMMEDIATE")
        rows = [dict(r) for r in db.execute("SELECT * FROM log ORDER BY rowid")]
        active = next(r for r in reversed(rows) if r["state"] == "approved")
        require(active["version"] == version, "baseline changed, refresh")
        latest = {r["id"]: r for r in rows if r["version"] == version and
                  r["state"] not in ("approved", "inbox", "split", "step", "backlog", "linked")}
        current = view(plan, latest)
        planning.apply_changes(plan, current, rows, cm, wb)
        ops.attach(current, rows)
        try:
            if not LEGACY:
                records.refresh(rows)
                journal.ensure(db)
                preserved = journal.render(db, plan, current, latest, rows)
                if preserved:
                    print("preserved local edits: " + ", ".join(preserved), file=sys.stderr)
                intake.render(db, rows, plan)
                ops.write_lessons(rows)
                if op in ("check", "confirm"):
                    records.report(next(r for r in reversed(rows) if r["id"] == key and
                                        r["state"] in ("passed", "failed")))
                if op == "approve" and Path(key).absolute().parent == (records.HOME / "drafts").absolute():
                    draft = records.HOME / "drafts" / Path(key).name
                    if draft.suffix.lower() == ".md" and digest(draft.read_bytes()) == args.change:
                        records.recycle(draft, args.source, "草案已批准并发布到 current/PLAN.md", version)
            folder = ROOT if LEGACY else records.HOME / "generated"
            card = wb.render(folder, plan, latest, current, rows, args.budget)
        except (OSError, ValueError) as exc:
            raise ValueError(f"state saved; repair views and run next before retrying: {exc}") from exc
        if op == "finish":
            code = {"CONTINUE": 3, "BLOCKED": 4, "COMPLETE": 0}[card["decision"]]
        print(cm.compact(card) if op in ("next", "finish") else json.dumps(current, ensure_ascii=False, indent=2))
        return code


if __name__ == "__main__":
    try:
        machine = "--json" in sys.argv[1:]
        if machine:
            sys.argv.remove("--json")
        sys.exit(interface.run(main) if machine else main())
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error) as error:
        print(error, file=sys.stderr)
        sys.exit(2)
