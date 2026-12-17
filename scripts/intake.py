"""Project-scoped original inputs and versioned requirement provenance."""
import json
import re
import sys
from pathlib import Path

import records


def ensure(db):
    db.execute("""CREATE TABLE IF NOT EXISTS user_inputs(
        id TEXT PRIMARY KEY, source TEXT NOT NULL, body TEXT NOT NULL,
        redacted INTEGER NOT NULL, recorded TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")


def capture(db, args):
    if not re.fullmatch(r"U[\w-]+", args.key or "") or not (args.source or "").strip():
        raise ValueError("supply U-prefixed input ID and --source")
    if not args.file:
        raise ValueError("use --file UTF8_PATH or --file - for stdin")
    if args.file == "-" and not hasattr(args, "_raw"):
        args._raw = sys.stdin.buffer.read()
    raw = args._raw if args.file == "-" else Path(args.file).read_bytes()
    body = raw.decode("utf8")
    if not body.strip():
        raise ValueError("empty input")
    values = (args.source, body, int(args.redacted))
    prior = db.execute("SELECT source,body,redacted FROM user_inputs WHERE id=?", (args.key,)).fetchone()
    if prior and tuple(prior) != values:
        raise ValueError("input immutable, use a new U ID for a correction")
    if not prior:
        db.execute("INSERT INTO user_inputs(id,source,body,redacted) VALUES(?,?,?,?)",
                   (args.key, *values))


def source(db, args):
    ids = list(dict.fromkeys(args.input))
    for key in ids:
        if not db.execute("SELECT 1 FROM user_inputs WHERE id=?", (key,)).fetchone():
            raise ValueError("unknown input " + key)
    return dict(inputs=ids, source=args.source) if ids else args.source


def refs(row):
    data = json.loads(row["evidence"])
    return data.get("inputs", []) if isinstance(data, dict) else []


def lookup(db, rows, plan, key):
    if not key:
        raise ValueError("lookup requires input or requirement ID")
    original = db.execute("SELECT * FROM user_inputs WHERE id=?", (key,)).fetchone()
    history = [dict(id=r["id"], text=r["action"], version=r["version"], stamp=r["stamp"],
                    provenance=json.loads(r["evidence"])) for r in rows
               if r["state"] == "inbox" and (r["id"] == key or key in refs(r))]
    specs = plan.get("requirements", {})
    if not original and not history and key not in specs:
        raise ValueError("unknown input or requirement")
    return dict(id=key, original=dict(original) if original else None,
                approved=specs.get(key), history=history)


def render(db, rows, plan):
    specs = plan.get("requirements", {})
    latest = {r["id"]: r for r in rows if r["state"] == "inbox"}
    sources = [r[0] for r in db.execute("SELECT id FROM user_inputs ORDER BY rowid")]
    if not sources and not plan.get("contract"):
        return
    tasks = {}
    for stage in plan.get("stages", []):
        for item in [*stage["tasks"], stage["gate"]]:
            for req in item.get("refs", []):
                tasks.setdefault(req, []).append(item["id"])
    used = {i for row in rows if row["state"] == "inbox" for i in refs(row)}
    lines = ["# 需求字典 · " + plan.get("version", "草案"),
             "lookup R编号 查历次口径，lookup U编号 查原话及关联需求。以下摘要仅供定位。",
             "尚无需求关联的输入 · " + (", ".join(k for k in sources if k not in used) or "无")]
    for key in sorted(set(specs) | set(latest)):
        row = latest.get(key)
        proposed = row["action"] if row else None
        ids = refs(row) if row else []
        lines += ["", "## " + key, "来源 · " + (", ".join(ids) or "未关联原话"),
                  "计划项 · " + (", ".join(tasks.get(key, [])) or "待关联")]
        for label, text in [("已批准", specs.get(key)), ("待核对", proposed)]:
            if text is None or (label == "待核对" and text == specs.get(key)):
                continue
            brief = " ".join(text.split())
            lines.append(label + " · " + brief[:140] + ("…" if len(brief) > 140 else ""))
    path = records.safe(records.HOME, records.HOME / "generated/views/REQUIREMENTS.md")
    mark = "<!-- input-index-v1 -->"
    data = "\n".join([mark, *lines, ""]).encode("utf8")
    if path.exists():
        old = path.read_bytes()
        if not old.startswith(mark.encode()):
            raise ValueError("preserve unowned requirements dictionary")
        if data == old:
            return
    records.write(path, data)
