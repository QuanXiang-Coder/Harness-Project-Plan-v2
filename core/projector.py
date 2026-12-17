"""Rebuildable projections. The database always remains authoritative."""
import json
import os
import tempfile

from .common import path_in
from . import compact
from .db import rows, one


def card(db, root, drift):
    state = one(db, "SELECT * FROM project_state")
    version = state["active_plan"]
    tasks = rows(db, "SELECT * FROM plan_items WHERE plan_version=? ORDER BY sort_order,item_id", (version,))
    pending = rows(db, "SELECT * FROM decisions WHERE status='pending' ORDER BY rowid")
    blocked = set(drift["would_invalidate"])
    for d in pending:
        refs = json.loads(d["blocks_json"])
        if "*" in refs:
            blocked.update(t["item_id"] for t in tasks)
        blocked.update(refs)
    next_task = None
    for t in tasks:
        if t["kind"] == "plan" or t["status"] in ("verified", "accepted", "blocked") or t["item_id"] in blocked:
            continue
        deps = rows(db, "SELECT p.status FROM task_edges e JOIN plan_items p ON p.plan_version=e.plan_version "
                    "AND p.item_id=e.prerequisite_id WHERE e.plan_version=? AND e.dependent_id=?", (version, t["item_id"]))
        if all(d["status"] in ("verified", "accepted") for d in deps):
            next_task = t["item_id"]
            break
    return dict(project_id=state["project_id"], state_rev=state["state_rev"], plan_version=version,
                pending=pending, tasks=tasks, next_task=next_task,
                captured=[r["input_id"] for r in rows(db, "SELECT input_id FROM inputs WHERE status='captured'")],
                recent_events=rows(db, "SELECT * FROM events ORDER BY event_id DESC LIMIT 5"), **drift)


def atomic(path, body):
    fd, temp = tempfile.mkstemp(dir=str(path.parent), prefix=".hpp-view-")
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(body.encode("utf8"))
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def render(db, root):
    from .dag import drift
    state = one(db, "SELECT * FROM project_state")
    header = "<!-- AUTO-GENERATED FROM L3, DO NOT EDIT -->\n<!-- " + json.dumps(dict(
        project_id=state["project_id"], state_rev=state["state_rev"], plan_version=state["active_plan"]), ensure_ascii=False) + " -->\n"
    data = card(db, root, drift(db, root, state["active_plan"]))
    current = header + "# 当前进度与断点\n\n```json\n" + json.dumps(data, ensure_ascii=False, indent=2) + "\n```\n"
    glossary = header + "# 生效规则与作用范围\n"
    summary = compact.current(db)
    short = {(s["rule_id"],s["rule_rev"]):s["summary"] for s in summary["summaries"]}
    if summary["status"] == "current":
        glossary += "\n摘要为导航内容，完整约束在展开原文中。执行读取 Tier 1，不使用摘要替代。\n"
    elif summary["status"] == "stale":
        glossary += "\n旧摘要已失效，当前展示完整规则。\n"
    for r in rows(db, "SELECT r.* FROM rule_revisions r JOIN rule_state s USING(rule_id,rule_rev) WHERE s.status='active' ORDER BY r.rule_id"):
        glossary += "\n## %s@%s\n范围 %s\n" % (r["rule_id"], r["rule_rev"], r["scope_json"])
        if (r["rule_id"],r["rule_rev"]) in short:
            glossary += short[(r["rule_id"],r["rule_rev"])] + "\n\n<details><summary>完整原文</summary>\n\n" + r["content"] + "\n\n</details>\n"
        else:
            glossary += r["content"] + "\n"
        for rel in rows(db, "SELECT * FROM rule_relations WHERE (target_id=? AND target_rev=?) OR (source_id=? AND source_rev=?)",
                        (r["rule_id"], r["rule_rev"], r["rule_id"], r["rule_rev"])):
            glossary += "- " + json.dumps(rel, ensure_ascii=False) + "\n"
            other = (rel["source_id"],rel["source_rev"]) if (rel["target_id"],rel["target_rev"]) == (r["rule_id"],r["rule_rev"]) else (rel["target_id"],rel["target_rev"])
            related = one(db, "SELECT r.content,r.scope_json,s.status FROM rule_revisions r JOIN rule_state s USING(rule_id,rule_rev) WHERE rule_id=? AND rule_rev=?", other)
            if related:
                glossary += "  - 关联原文 " + json.dumps(related,ensure_ascii=False) + "\n"
    glossary += "\n## 废止规则归档索引\n原始记录保留在数据库，可用 start --query rule --id 编号回查。\n"
    for r in compact.source(db)["deprecated"]:
        glossary += "- " + json.dumps(r,ensure_ascii=False) + "\n"
    atomic(path_in(root, ".hpp/CURRENT_STATE.md", True), current)
    atomic(path_in(root, ".hpp/GLOSSARY.md", True), glossary)


def status(db, root):
    state = one(db, "SELECT * FROM project_state")
    result = {}
    for name in ("CURRENT_STATE", "GLOSSARY"):
        p = path_in(root, ".hpp/" + name + ".md", True)
        try:
            meta = json.loads(p.read_text(encoding="utf8").splitlines()[1][5:-4])
            result[name] = "current" if meta["state_rev"] == state["state_rev"] else "stale"
        except (OSError, ValueError, KeyError, IndexError):
            result[name] = "stale"
    return result
