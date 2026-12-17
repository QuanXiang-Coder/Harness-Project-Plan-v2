"""Opt-in planning contract, backed by the existing append-only flow log."""
import json

FIELDS = {"项目目的": "purpose", "预期结果": "result", "业务细则": "rules",
          "范围边界": "boundary", "最终验收": "acceptance"}


def parse(lines, plan):
    modes = [line for line in lines if line.startswith("管理模式")]
    if not modes and not any(line.startswith("项目目的 = ") for line in lines):
        return
    if modes != ["管理模式 = v2"]:
        raise ValueError("expected 管理模式 = v2")
    plan["contract"] = {}
    for label, field in FIELDS.items():
        prefix = label + " = "
        values = [line[len(prefix):] for line in lines if line.startswith(prefix)]
        if len(values) != 1:
            raise ValueError("expected one " + label)
        plan["contract"][field] = values[0]


def validate(plan):
    if "contract" not in plan:
        return
    contract = plan["contract"]
    if not isinstance(contract, dict) or not all(isinstance(contract.get(k), str)
            and contract[k].strip() for k in FIELDS.values()):
        raise ValueError("incomplete project contract")
    tasks = set()
    for stage in plan["stages"]:
        for entry in [*stage["tasks"], stage["gate"]]:
            if not (entry.get("action", "").strip() and entry.get("refs") and entry.get("watch")):
                raise ValueError("need action, requirements and watched outputs: " + entry["id"])
            if entry is not stage["gate"]:
                tasks.update(entry["refs"])
    missing = set(plan["requirements"]) - tasks
    if missing:
        raise ValueError("requirements without implementation: " + str(sorted(missing)))
    if set(plan["stages"][-1]["gate"]["refs"]) != set(plan["requirements"]):
        raise ValueError("final gate must cover all requirements")


def linked(rows, key):
    return next((set(json.loads(r["evidence"])) for r in reversed(rows)
                 if r["state"] == "linked" and r["id"] == key), set())


def differences(plan, incoming):
    return {k: v for k, v in incoming.items() if plan["requirements"].get(k) != v}


def apply_changes(plan, current, rows, cm, wb):
    if not plan.get("contract"):
        return
    pending = differences(plan, cm.incoming(rows))
    current.update(contract=plan["contract"], pending=pending)
    held = set()
    current['affected'] = {}
    for key in pending:
        info = cm.impact(plan, rows, key, wb)
        current['affected'][key] = info["direct"] + info["downstream"]
        held.update(current['affected'][key])
    for key in held.intersection(current["items"]):
        current["items"][key].update(state="blocked", action="核对用户输入并修订计划 " + key)
    current["ready"] = [k for k in current["ready"] if k not in held]
    current["next"] = next(iter(current["ready"]), None)


def views(plan, latest, current, rows):
    if not plan.get("contract"):
        return []
    project = ["# 项目与用户约束", *[f"- {k} · {plan['contract'][v]}" for k,v in FIELDS.items()]]
    road = ["# 计划 " + plan["version"]]
    todo = ["# 实现与校验"]
    links = {k: [] for k in plan["requirements"]}
    for stage in plan["stages"]:
        heading = "## " + stage["gate"]["id"] + " · " + stage["goal"]
        road.append(heading)
        todo.append(heading)
        for t in [*stage["tasks"], stage["gate"]]:
            key = t["id"]
            for req in t["refs"]:
                links[req].append(key)
            row = latest.get(key, {})
            state = current["items"].get(key, {}).get("state", row.get("state", "todo"))
            kind = "整体验收" if t is stage["gate"] else "小计划"
            road.append(f"- {kind} {key} · {t['action']} · 需求 {','.join(t['refs'])}")
            deps = [x["id"] for x in stage["tasks"]] if t is stage["gate"] else t.get("start", [])
            todo.extend([f"### {key} · {state}", "- 实现或汇集成果 · " + t["action"],
                         "- 校验 · " + t["accept"], "- 复验文件 · " + ", ".join(t["watch"]),
                         "- 开工依赖 · " + (", ".join(deps) or "无"),
                         "- 集成依赖 · " + (", ".join(t.get("integrate", [])) or "无"),
                         "- 最近动作 · " + row.get("action", "待实施")])
    road.append("## 需求反查")
    for k, ids in links.items():
        road.append(f"- {k} {plan['requirements'][k]} → {', '.join(ids)}")
    pending = current["pending"]
    backlog = ["# 输入与待办", "## 待评估或修订"]
    for k,v in pending.items():
        backlog.append(f"- {k} {v} · 影响 {', '.join(current['affected'][k]) or '待关联'}")
    backlog.append("## 暂缓事项")
    saved = {r["id"]: r for r in rows if r["state"] == "backlog"}
    for k,r in saved.items():
        if k not in plan["requirements"]:
            backlog.append(f"- {k} {r['action']} · {json.loads(r['evidence'])}")
    return [("PROJECT", project), ("PLAN", road), ("TODO", todo), ("BACKLOG", backlog)]


