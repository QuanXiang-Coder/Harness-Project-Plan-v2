"""Separate containment, scheduling and evidence invalidation graphs."""
import json
from fnmatch import fnmatchcase

from .common import hashes, path_in, require, sha
from .db import rows, one


def acyclic(nodes, edges):
    pending = {n: set() for n in nodes}
    for child, parent in edges:
        require(child in pending and parent in pending and child != parent, "unknown or self dependency")
        pending[child].add(parent)
    while pending:
        ready = [k for k, v in pending.items() if not v]
        require(ready, "cycle in graph")
        for key in ready:
            del pending[key]
        for deps in pending.values():
            deps.difference_update(ready)


def descendants(db, version, direct):
    affected = set(direct)
    edges = rows(db, "SELECT * FROM task_edges WHERE plan_version=? AND edge_type<>'order_only'", (version,))
    while True:
        old = set(affected)
        affected.update(e["dependent_id"] for e in edges if e["prerequisite_id"] in affected)
        if affected == old:
            break
    return affected


def applicable(scope, task_id, parent_ids, paths):
    allowed = {"global", "task_ids", "plan_item_ids", "paths"}
    require(isinstance(scope, dict) and not set(scope) - allowed, "unsupported scope")
    if scope == {"global": True}:
        return True
    require("global" not in scope and scope and all(isinstance(v, list) and v and
            all(isinstance(x, str) and x for x in v) for v in scope.values()), "invalid scope")
    return all({"task_ids": lambda x: task_id in x,
                "plan_item_ids": lambda x: bool(set(parent_ids) & set(x)),
                "paths": lambda x: any(fnmatchcase(p, g) for p in paths for g in x)}[k](v)
               for k, v in scope.items())


def bundle(db, version, task):
    bound = rows(db, "SELECT * FROM task_rules WHERE plan_version=? AND task_id=?", (version, task))
    selected = {(r["rule_id"], r["rule_rev"]) for r in bound}
    item = one(db, "SELECT * FROM plan_items WHERE plan_version=? AND item_id=?", (version, task))
    parents = [task]
    while item and item["parent_id"]:
        parents.append(item["parent_id"])
        item = one(db, "SELECT * FROM plan_items WHERE plan_version=? AND item_id=?", (version, item["parent_id"]))
    paths = set()
    for r in rows(db, "SELECT watch_paths_json FROM criteria WHERE plan_version=? AND task_id=?", (version, task)):
        paths.update(json.loads(r["watch_paths_json"]))
    relations = rows(db, "SELECT * FROM rule_relations")
    while True:
        old = set(selected)
        for rel in relations:
            a, b = (rel["source_id"], rel["source_rev"]), (rel["target_id"], rel["target_rev"])
            if a not in selected and b not in selected:
                continue
            source = one(db, "SELECT scope_json FROM rule_revisions WHERE rule_id=? AND rule_rev=?", a)
            if rel["relation_type"] == "EXCEPTS" and not applicable(json.loads(source["scope_json"]), task, parents, paths):
                continue
            selected.update([a, b])
        if old == selected:
            break
    result = []
    for pair in sorted(selected):
        r = one(db, "SELECT r.*,s.status FROM rule_revisions r JOIN rule_state s USING(rule_id,rule_rev) "
                "WHERE r.rule_id=? AND r.rule_rev=?", pair)
        if r:
            result.append(r)
    return dict(rules=result, digest=sha(result), ids=[[r["rule_id"], r["rule_rev"]] for r in result if r["status"] != "deprecated"])


def task_paths(db, version, task):
    return sorted({p for r in rows(db, "SELECT watch_paths_json FROM criteria WHERE plan_version=? AND task_id=?",
                               (version, task)) for p in json.loads(r["watch_paths_json"])})


def latest_evidence(db, version, task):
    attempt = one(db, "SELECT * FROM attempts WHERE plan_version=? AND task_id=? AND state='passed' "
                  "ORDER BY rowid DESC LIMIT 1", (version, task))
    return rows(db, "SELECT * FROM evidence WHERE attempt_id=? ORDER BY criterion_id", (attempt["attempt_id"],)) if attempt else []


def dependency_evidence(db, version, task):
    return {e["prerequisite_id"]: [r["evidence_id"] for r in latest_evidence(db, version, e["prerequisite_id"])]
            for e in rows(db, "SELECT * FROM task_edges WHERE plan_version=? AND dependent_id=? AND edge_type<>'order_only'",
                          (version, task))}


def drift(db, root, version):
    direct, reasons = set(), {}
    if not version:
        return dict(drift_detected=False, direct=[], would_invalidate=[], preserved=0, reasons={})
    items = rows(db, "SELECT * FROM plan_items WHERE plan_version=? AND kind<>'plan'", (version,))
    for item in items:
        key = item["item_id"]
        proof = latest_evidence(db, version, key)
        if item["status"] not in ("verified", "accepted") or not proof:
            continue
        r = proof[0]
        why = []
        if hashes(root, json.loads(r["artifact_hashes_json"])) != json.loads(r["artifact_hashes_json"]):
            why.append("artifact_drift")
        for evidence in proof:
            for field in ("stdout", "stderr"):
                if evidence[field + "_path"]:
                    p = path_in(root, evidence[field + "_path"], True)
                    if not p.is_file() or sha(p.read_bytes()) != evidence[field + "_sha256"]:
                        why.append("machine_evidence_drift")
        if json.loads(r["rule_version_set_json"]) != bundle(db, version, key)["ids"]:
            why.append("rule_drift")
        elif any(rule["status"] != "active" for rule in bundle(db, version, key)["rules"]
                 if [rule["rule_id"],rule["rule_rev"]] in json.loads(r["rule_version_set_json"])):
            why.append("rule_deprecated_or_conflicted")
        if json.loads(r["dependency_evidence_json"]) != dependency_evidence(db, version, key):
            why.append("dependency_evidence_drift")
        if why:
            direct.add(key)
            reasons[key] = why
    affected = descendants(db, version, direct)
    return dict(drift_detected=bool(direct), direct=sorted(direct), would_invalidate=sorted(affected),
                preserved=sum(x["status"] in ("verified", "accepted") and x["item_id"] not in affected for x in items),
                reasons=reasons)
