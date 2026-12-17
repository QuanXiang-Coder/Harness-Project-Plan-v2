"""Trace approved requirements, audit live documents and bound resumption data."""
import hashlib
import json
from pathlib import Path
import re

import records
import planning
import intake


def declarations(lines, plan, entries):
    by_id = {t["id"]: t for t in entries}
    for line in lines:
        if not line.startswith(("需求 ", "关联 ")):
            continue
        match = re.fullmatch(r"(需求|关联) ([\w-]+) = (.+)", line)
        if not match:
            raise ValueError(f"invalid declaration: {line}")
        kind, key, text = match.groups()
        if kind == "需求":
            requirements = plan.setdefault("requirements", {})
            if key in requirements:
                raise ValueError(f"duplicate requirement: {key}")
            requirements[key] = text
        else:
            if key not in by_id or "refs" in by_id[key]:
                raise ValueError(f"unknown or repeated task: {key}")
            by_id[key]["refs"] = text.split(",")


def validate(plan, entries):
    specs = plan.get("requirements", {})
    if not isinstance(specs, dict):
        raise ValueError("requirements must be an ID to text mapping")
    for key, text in specs.items():
        if not re.fullmatch(r"[\w-]+", key) or not isinstance(text, str) or not text.split():
            raise ValueError(f"invalid requirement {key}")
    for item in entries:
        refs = item.get("refs", [])
        if (not isinstance(refs, list) or any(not isinstance(k, str) or k not in specs for k in refs)
                or len(set(refs)) != len(refs)):
            raise ValueError(f"invalid refs for {item['id']}")


def incoming(rows):
    return {r["id"]: r["action"] for r in rows if r["state"] == "inbox"}


def impact(plan, rows, key, wb):
    specs = plan.get("requirements", {})
    inbox = incoming(rows)
    items = list(wb.entries(plan))
    if key not in specs and key not in inbox:
        raise ValueError("unknown requirement ID")
    linked = planning.linked(rows, key) if inbox.get(key) != specs.get(key) else set()
    direct = [t["id"] for t in items if key in t.get("refs", []) or t["id"] in linked]
    affected = wb.affected(plan, direct)
    return dict(requirement=key, approved=specs.get(key), received=inbox.get(key),
                differs=key in inbox and inbox[key] != specs.get(key), direct=direct,
                downstream=[t["id"] for t in items if t["id"] in affected and t["id"] not in direct],
                checks=[dict(id=t["id"], files=t.get("watch", []), accept=t["accept"],
                             check=t.get("cmd", t.get("reviewer"))) for t in items if t["id"] in affected])


def audit(plan, rows, wb, legacy=False):
    issues = []
    specs = plan.get("requirements", {})
    refs = set()
    if not plan:
        issues.append(["NO_BASELINE", "尚未批准计划"])
    else:
        for task in wb.entries(plan):
            refs.update(task.get("refs", []))
            if not task.get("refs"):
                issues.append(["UNLINKED_TASK", task["id"]])
            for file in task.get("watch", []):
                if not Path(file).is_file():
                    issues.append(["MISSING_WATCH", task["id"], file])
        for key in sorted(set(specs) - refs):
            issues.append(["UNLINKED_REQUIREMENT", key])
    for key, text in incoming(rows).items():
        if key not in specs:
            issues.append(["UNMAPPED_REQUEST", key])
        elif text != specs[key]:
            issues.append(["REVIEW_DIFFERENCE", key])
    known = set()
    if plan and not legacy:
        known.add(records.HOME / "current/PLAN.md")
        known.update(records.request_path(k) for k in incoming(rows))
    seen = {}
    claims = {k: (v, "approved") for k, v in specs.items()}
    for folder in ("current", "decisions", "drafts"):
        root = records.safe(records.HOME, records.HOME / folder)
        for path in sorted(root.rglob("*.md")):
            records.safe(records.HOME, path)
            raw = path.read_bytes()
            if folder == "current" and path not in known:
                issues.append(["ORPHAN", str(path)])
            head, _, body = raw.partition(b"\n")
            if head.startswith(records.MARK.encode()):
                try:
                    meta = json.loads(head[len(records.MARK):-4])
                    if meta["digest"] != records.sha(body):
                        raise ValueError()
                except (ValueError, KeyError, TypeError):
                    issues.append(["EDITED_SNAPSHOT", str(path)])
            else:
                if path in known:
                    issues.append(["UNMANAGED", str(path)])
                body = raw
            signature = hashlib.sha256(body).hexdigest()
            if signature in seen:
                issues.append(["DUPLICATE", str(path), seen[signature]])
            seen[signature] = str(path)
            text = body.decode("utf-8-sig", errors="replace")
            if folder == "decisions":
                for key, value in re.findall(r"^需求 ([\w-]+) = (.+)$", text, re.M):
                    if key in claims and claims[key][0] != value:
                        issues.append(["CONFLICT_CANDIDATE", key, claims[key][1], str(path)])
                    claims[key] = (value, str(path))
            for link in re.findall(r"\]\(([^)]+)\)", text):
                if re.match(r"^(?:[a-zA-Z]+:|[/\\#])", link):
                    continue
                dest = (path.parent / link.split("#")[0]).absolute().resolve()
                if records.within(dest, Path.cwd()) and not dest.exists():
                    issues.append(["BROKEN_LINK", str(path), link])
    for path in sorted(known):
        if not path.is_file():
            issues.append(["MISSING_SNAPSHOT", str(path)])
    return dict(version=plan.get("version"), issues=issues, count=len(issues))


def compact(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def bounded(card, current, plan, rows, limit):
    item = current["items"].get(card["next"], {})
    refs = item.get("refs", [])
    specs = plan.get("requirements", {})
    changes = incoming(rows)
    for field in ("loop_warning", "previous_fix"):
        if field in item:
            card[field] = item[field]
    if "steps" in item:
        card["step_progress"] = [item["completed"], len(item["steps"])]
    card["requirements"] = {k: specs[k] for k in refs}
    if plan.get("contract"):
        latest = {r["id"]: r for r in rows if r["state"] == "inbox"}
        card["input_ids"] = {k: intake.refs(latest[k]) for k in refs if k in latest}
    card["review_differences"] = [k for k in refs if k in changes and changes[k] != specs[k]]
    if len(compact(card)) <= limit:
        return card
    result = {k: card[k] for k in ("decision", "version", "next")}
    result["truncated"] = True
    result["expand"] = "status / trace ID / log ID"
    if len(compact(result)) > limit:
        raise ValueError("increase budget for long IDs")
    for key in ("outcome", "input_ids", "pending", "contract", "action", "loop_warning", "step_progress", "accept", "review_differences", "requirements", "last_failure",
                "blocked", "verify_after", "files", "stage", "state", "planned_action", "check", "previous_fix"):
        if key not in card:
            continue
        value = card[key]
        if len(compact({**result, key: value})) <= limit:
            result[key] = value
        elif key in ("action", "accept"):
            preview = str(value)[:limit // 6] + "…"
            if len(compact({**result, key: preview})) <= limit:
                result[key] = preview
    return result
