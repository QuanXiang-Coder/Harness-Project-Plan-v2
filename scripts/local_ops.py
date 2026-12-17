"""Local diagnostics, evidence-backed working steps and repair history."""
import ast
import importlib.util
import json
from pathlib import Path
import shutil
import sqlite3
import sys

import records


def doctor(db, entry=None):
    """Inspect metadata only. Never run project files or print config values."""
    root = records.HOME
    missing = []
    config_path = records.safe(root, root / "environment.json")
    config = json.loads(config_path.read_bytes()) if config_path.exists() else {}
    if not isinstance(config, dict) or set(config) - {"files", "modules", "entry"}:
        raise ValueError("expected files/modules lists and optional entry")
    for field in ("files", "modules"):
        values = config.get(field, [])
        if not isinstance(values, list) or any(not isinstance(v, str) or not v for v in values):
            raise ValueError(f"invalid {field}")
    if "entry" in config and not isinstance(config["entry"], str):
        raise ValueError("entry must be a path")
    files = [str(root / "scripts" / name) for name in
             ("flow.py", "workbook.py", "records.py", "context_map.py", "local_ops.py", "planning.py", "intake.py", "journal.py", "interface.py")]
    files += [str(root / name) for name in ("README.md", "templates/FLOW_PLAN.md", "docs/flow.md")]
    files += config.get("files", [])
    modules = set(config.get("modules", []))
    entry = entry or config.get("entry")
    if entry:
        files.append(entry)
        path = records.safe(Path.cwd(), Path(entry))
        if path.suffix == ".py" and path.is_file():
            try:
                tree = ast.parse(path.read_bytes())
            except SyntaxError as err:
                raise ValueError(f"invalid Python entry at line {err.lineno}") from None
            for node in tree.body:
                if isinstance(node, ast.Import):
                    modules.update(alias.name.split(".")[0] for alias in node.names)
                if isinstance(node, ast.ImportFrom) and not node.level:
                    modules.add(node.module.split(".")[0])
    for name in files:
        if not records.safe(Path.cwd(), Path(name)).is_file():
            missing.append(name)
    for name in sorted(modules):
        if not name.isidentifier():
            raise ValueError("use top-level module names only")
        if importlib.util.find_spec(name) is None:
            missing.append("module:" + name)
    version = None
    if db.is_file():
        con = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            if con.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                missing.append("database integrity")
            row = con.execute("SELECT evidence FROM log WHERE state='approved' ORDER BY rowid DESC LIMIT 1").fetchone()
            if row:
                plan = json.loads(row[0])
                version = plan["version"]
                for stage in plan["stages"]:
                    for item in [*stage["tasks"], stage["gate"]]:
                        if "cmd" in item and not shutil.which(item["cmd"][0]):
                            missing.append("executable:" + item["cmd"][0])
        finally:
            con.close()
    return dict(python=sys.version.split()[0], interpreter=sys.executable, entry=entry,
                modules=sorted(modules), files=files, baseline=version, missing=sorted(set(missing)))


def history(rows, version, key):
    return [r for r in rows if r["version"] == version and r["id"] == key and
            r["state"] not in ("inbox", "approved", "backlog", "linked")]


def progress(events):
    steps, done, failures = [], [], []
    for row in events:
        state = row["state"]
        if state in ("todo", "passed"):
            steps, done, failures = [], [], []
        elif state == "split":
            steps = json.loads(row["evidence"])
        elif state == "step":
            done.append(json.loads(row["evidence"]))
        elif state == "failed":
            evidence = json.loads(row["evidence"])
            if failures and any(evidence.get(k) != failures[-1].get(k)
                                for k in ("exit", "sha256", "files", "stable")):
                failures = []
            failures.append(evidence)
    return dict(steps=steps, completed=len(done), remaining=steps[len(done):],
                repeated=len(failures), failures=failures)


def step_event(args, state, wb):
    if args.op == "split":
        if state["steps"] or len(args.step) < 2 or len(set(args.step)) != len(args.step):
            raise ValueError("supply two or more unique steps once per task")
        if any(not s.split() for s in args.step):
            raise ValueError("empty step")
        return args.step[0], args.step
    if not state["remaining"] or not args.source or not args.action or not args.action.split():
        raise ValueError("step needs pending work, --source project file and --action result")
    if args.index != state["completed"] + 1:
        raise ValueError("supply current one-based --index")
    proof = proof_file(args.source, wb)
    return args.action, dict(step=state["remaining"][0], proof=proof)


def proof_file(source, wb):
    proof = wb.fingerprint({"watch": [source]})
    if None in proof.values():
        raise ValueError("evidence file missing")
    return next(iter(proof.values()))


def guard(state, before, args, wb):
    proof = proof_file(args.source, wb) if args.source else None
    failures = state["failures"]
    if len(failures) >= 2 and before == failures[-1]["files"]:
        if not proof or any(f.get("diagnostic") == proof for f in failures):
            raise ValueError("same failure twice: change watched files or supply new diagnostic file via --source")
    return proof


def lessons(rows, key=None):
    pending = {}
    results = []
    for row in rows:
        pair = row["version"], row["id"]
        if key and row["id"] != key:
            continue
        if row["state"] == "failed":
            pending[pair] = json.loads(row["evidence"])
        elif row["state"] == "todo":
            pending.pop(pair, None)
        elif row["state"] == "passed" and pair in pending:
            failure = pending.pop(pair)
            fix = json.loads(row["evidence"])
            if fix.get("change") and fix.get("exit") == 0:
                results.append(dict(version=pair[0], task=pair[1], time=row["stamp"],
                                    failure=failure["sha256"], exit=failure["exit"],
                                    change=fix["change"], verified=fix["sha256"]))
    return results


def attach(current, rows):
    indexed = {}
    for row in rows:
        if row["version"] == current["version"] and row["state"] not in ("inbox", "approved", "backlog", "linked"):
            indexed.setdefault(row["id"], []).append(row)
    for key, item in current["items"].items():
        state = progress(indexed.get(key, []))
        if state["steps"]:
            item["steps"] = state["steps"]
            item["completed"] = state["completed"]
            if state["remaining"] and item["state"] != "blocked":
                item["action"] = state["remaining"][0]
        if state["repeated"] >= 2:
            item["loop_warning"] = "同一失败重复出现，检查根因并提供新文件证据"
    ready = current["ready"]
    ready.sort(key=lambda k: "loop_warning" in current["items"][k])
    key = current["next"] = ready[0] if ready else None
    if key:
        fixes = lessons(rows, key)
        if fixes:
            current["items"][key]["previous_fix"] = fixes[-1]


def write_lessons(rows):
    fixes = lessons(rows)
    if not fixes:
        return
    path = records.safe(records.HOME, records.HOME / "generated/views/LESSONS.md")
    marker = "<!-- harness-lessons-v1 -->"
    lines = [marker, "# 已复验的修复记录", "", "仅作排查线索，执行前核对版本。"]
    for fix in reversed(fixes):
        lines.extend(["", f"## {fix['version']} / {fix['task']} · {fix['time']}", "",
                      "    " + json.dumps(fix, ensure_ascii=False)])
    data = "\n".join(lines).encode()
    if path.exists():
        raw = path.read_bytes()
        if raw == data:
            return
        if not raw.startswith(marker.encode()):
            raise ValueError("unmanaged LESSONS.md")
    records.write(path, data)
