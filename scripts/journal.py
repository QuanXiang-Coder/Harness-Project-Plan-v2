"""Lightweight project journal. Original input is stored once, in user_inputs."""
from argparse import Namespace
import json
import re

import intake
from planning import FIELDS
import records


def ensure(db):
    db.execute("""CREATE TABLE IF NOT EXISTS journal(
        id TEXT PRIMARY KEY, input_id TEXT NOT NULL REFERENCES user_inputs(id),
        summary TEXT NOT NULL, work TEXT NOT NULL, verification TEXT NOT NULL,
        refs TEXT NOT NULL, stamp TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")


def record(db, args):
    if not re.fullmatch(r"L[\w-]+", args.key or "") or len(args.input) != 1:
        raise ValueError("record L-ID needs one --input U-ID")
    fields = (args.summary, args.work, args.verification)
    if not all(v and v.split() for v in fields):
        raise ValueError("supply --summary, --work and --verification")
    if len(args.summary) > 400:
        raise ValueError("shorten --summary to 400 characters")
    uid = args.input[0]
    if args.file:
        entry = Namespace(**vars(args))
        entry.key = uid
        intake.capture(db, entry)
        if args.file == "-":
            args._raw = entry._raw
    elif args.source or args.redacted:
        raise ValueError("source/redacted belong to capture or inline --file")
    if not db.execute("SELECT 1 FROM user_inputs WHERE id=?", (uid,)).fetchone():
        raise ValueError("unknown input " + uid)
    refs = json.dumps(list(dict.fromkeys(args.related)), ensure_ascii=False)
    values = (uid, *fields, refs)
    old = db.execute("SELECT input_id,summary,work,verification,refs FROM journal WHERE id=?",
                     (args.key,)).fetchone()
    if old and tuple(old) != values:
        raise ValueError("journal entry immutable, use a new L ID")
    if not old:
        db.execute("INSERT INTO journal(id,input_id,summary,work,verification,refs) VALUES(?,?,?,?,?,?)",
                   (args.key, *values))


def search(db, key, limit):
    if not key or not key.split() or not 1 <= limit <= 100:
        raise ValueError("search requires text and limit 1..100")
    # A keyword gives compact hits. Only an exact input/log ID returns the full quote.
    rows = db.execute("""
        SELECT j.id,u.id AS input_id,u.source,u.redacted,j.summary,j.work,j.verification,
               j.refs,coalesce(j.stamp,u.recorded) AS stamp,
               CASE WHEN j.id=:q OR u.id=:q THEN u.body END AS original
        FROM user_inputs u LEFT JOIN journal j ON u.id=j.input_id
        WHERE j.id=:q OR u.id=:q OR instr(lower(u.body),lower(:q))
          OR instr(lower(u.source),lower(:q)) OR instr(lower(j.summary),lower(:q))
          OR instr(lower(j.work),lower(:q)) OR instr(lower(j.verification),lower(:q))
          OR instr(lower(j.refs),lower(:q))
        ORDER BY coalesce(j.id=:q OR u.id=:q,0) DESC,stamp DESC,j.rowid DESC,u.rowid DESC
        LIMIT :n""", dict(q=key, n=limit))
    return [dict(r, refs=json.loads(r["refs"] or "[]")) for r in rows]


def snapshot(name, lines):
    path = records.safe(records.HOME, records.HOME / (name + ".md"))
    body = ("\n".join(lines) + "\n").encode()
    mark = b"<!-- hpp-light "
    if path.exists():
        raw = path.read_bytes()
        head, _, old = raw.partition(b"\n")
        if head != mark + records.sha(old).encode() + b" -->":
            return False
        if old == body:
            return True
    records.write(path, mark + records.sha(body).encode() + b" -->\n" + body)
    return True


def render(db=None, plan=None, current=None, latest=None, rows=()):
    skipped = []
    def write(name, lines):
        if not snapshot(name, lines):
            skipped.append(name)
    log = ["# 近期日志", "", "最近 15 条，时间为 UTC。用 search L编号 回看原话。日志不改变任务验收状态。"]
    if db is not None:
        for r in db.execute("SELECT * FROM journal ORDER BY rowid DESC LIMIT 15"):
            log.extend(["", f"## {r['id']} · {r['input_id']} · {r['stamp']}"])
            for label, field in [("答复", "summary"), ("工作", "work"), ("验证", "verification")]:
                text = " ".join(r[field].split())
                log.append(f"- {label} · " + text[:200] + ("…" if len(text) > 200 else ""))
            if json.loads(r["refs"]):
                log.append("- 关联 · " + ", ".join(json.loads(r["refs"])))
    write("LOG", log)
    if plan is None:
        return skipped
    road = ["# 当前计划", ""]
    work = ["# 工作清单", ""]
    if not plan:
        road.append("尚无批准计划。先核对用户输入，草案保存在 drafts。")
        work.append("尚无批准任务。")
    else:
        road.append("版本 " + plan["version"] + " · [批准原文](current/PLAN.md)")
        for field, text in plan.get("contract", {}).items():
            road.append("- " + next((k for k,v in FIELDS.items() if v == field), field) + " · " + str(text))
        work.append("当前可推进 · " + (current["next"] or "无"))
        labels = {"submitted": "已实现待验", "passed": "通过", "failed": "需修正",
                  "active": "实施中", "prepared": "待集成", "blocked": "阻塞", "todo": "待处理"}
        for stage in plan["stages"]:
            heading = "## " + stage["gate"]["id"] + " · " + stage["goal"]
            road.append(heading)
            work.append(heading)
            for t in [*stage["tasks"], stage["gate"]]:
                key = t["id"]
                action = t.get("action", t["accept"])
                state = current["items"].get(key, latest.get(key, {})).get("state", "todo")
                refs = ", ".join(t.get("refs", []))
                road.append(f"- {key} · {action} · {refs}")
                work.append(f"- [{labels.get(state,state)}] {key} · {action} · 校验 {t['accept']}")
        road.append("## 需求")
        for key, text in plan.get("requirements", {}).items():
            road.append(f"- {key} · {text}")
        for key, text in current.get("pending", {}).items():
            work.append(f"- 待核对 {key} · {text}")
        for k,r in {r["id"]:r for r in rows if r["state"]=="backlog"}.items():
            if k not in plan.get("requirements", {}):
                work.append(f"- 暂缓 {k} · {r['action']}")
    write("PLAN", road)
    write("WORK_LIST", work)
    return skipped
