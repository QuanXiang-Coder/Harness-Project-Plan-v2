"""Immutable plans, scoped rules and auditable input dispositions."""
import json
import uuid

from . import dag
from .common import canonical, now, require, sha, text
from .db import insert, one, rows


def ident(prefix):
    return prefix + uuid.uuid4().hex


def add_decision(engine, data):
    db = engine.db
    require(text(data.get("question")) and isinstance(data.get("options"), list) and
            len(data["options"]) >= 2 and all(text(x) for x in data["options"]), "question needs two options")
    targets = data.get("blocks", [])
    version = data.get("plan_version", engine.version())
    require(isinstance(targets, list), "blocks must be a list")
    known = {r["item_id"] for r in rows(db, "SELECT item_id FROM plan_items WHERE plan_version=?", (version,))}
    require(set(targets) <= known | {"*"}, "unknown blocked item")
    key = data.get("decision_id", ident("D"))
    insert(db, "decisions", decision_id=key, input_id=data.get("input_id"), plan_version=version,
           task_id=data.get("task_id"), question=data["question"], options_json=canonical(data["options"]),
           blocks_json=canonical(targets), status="pending", created_run=engine.run)
    engine.event("decision_created", data={"decision_id": key, "blocks": targets})
    return key


def resolve(engine, data):
    db = engine.db
    key = data.get("decision_id")
    d = one(db, "SELECT * FROM decisions WHERE decision_id=? AND status='pending'", (key,))
    require(d and text(data.get("resolution")) and text(data.get("source")), "pending decision, resolution and source required")
    conflicts = rows(db, "SELECT * FROM rule_relations WHERE decision_id=? AND relation_type='CONFLICTS'", (key,))
    for rel in conflicts:
        require(data.get("rule_action") in ("keep_current", "activate_candidate"), "conflict resolution needs explicit rule_action")
        if data["rule_action"] == "keep_current":
            db.execute("UPDATE rule_state SET status='deprecated',effective_run=? WHERE rule_id=? AND rule_rev=?",
                       (engine.run, rel["source_id"], rel["source_rev"]))
        else:
            db.execute("UPDATE rule_state SET status='deprecated',effective_run=? WHERE rule_id=? AND rule_rev=?",
                       (engine.run, rel["target_id"], rel["target_rev"]))
            db.execute("UPDATE rule_state SET status='active',confirmation_source=?,effective_run=? WHERE rule_id=? AND rule_rev=?",
                       (data["source"], engine.run, rel["source_id"], rel["source_rev"]))
            insert(db, "rule_relations", relation_id=ident("RR"), source_id=rel["source_id"], source_rev=rel["source_rev"],
                   target_id=rel["target_id"], target_rev=rel["target_rev"], relation_type="REPLACES", decision_id=key, created_run=engine.run)
    db.execute("UPDATE decisions SET status='resolved',resolution=?,resolution_source=?,dissent_note=?,resolved_run=? WHERE decision_id=?",
               (data["resolution"], data["source"], data.get("dissent_note"), engine.run, key))
    engine.event("decision_resolved", data=data)
    # Only unblock explicit decision branches. Verification still requires valid evidence.
    for task in json.loads(d["blocks_json"]):
        if task != "*":
            other = [x for x in rows(db, "SELECT * FROM decisions WHERE status='pending'")
                     if task in json.loads(x["blocks_json"]) or "*" in json.loads(x["blocks_json"])]
            if not other:
                db.execute("UPDATE plan_items SET status='stale' WHERE plan_version=? AND item_id=? AND status='blocked'",
                           (d["plan_version"], task))
    return {"resolved": key, "invalidations": engine.invalidate_drift()}


def dispose(engine, data):
    db = engine.db
    uid, kind = data.get("input_id"), data.get("disposition_type")
    require(one(db, "SELECT 1 FROM inputs WHERE input_id=?", (uid,)), "unknown input")
    require(kind in ("triaged_to_decision", "applied", "deferred", "no_action") and text(data.get("reason")), "disposition and reason required")
    refs = data.get("refs")
    require(isinstance(refs, list) and refs, "disposition needs valid references")
    pending_decision = False
    for ref in refs:
        require(isinstance(ref, dict), "invalid ref")
        if set(ref) == {"decision_id"}:
            target = one(db, "SELECT * FROM decisions WHERE decision_id=?", (ref["decision_id"],))
            require(target, "unknown decision")
            pending_decision |= target["status"] == "pending"
        elif set(ref) == {"rule_id", "rule_rev"}:
            require(one(db, "SELECT 1 FROM rule_revisions WHERE rule_id=? AND rule_rev=?", (ref["rule_id"], ref["rule_rev"])), "unknown rule revision")
        elif set(ref) in ({"plan_version"}, {"plan_version", "item_id"}):
            require(one(db, "SELECT 1 FROM plan_versions WHERE version_id=?", (ref["plan_version"],)), "unknown plan")
            if "item_id" in ref:
                require(one(db, "SELECT 1 FROM plan_items WHERE plan_version=? AND item_id=?", (ref["plan_version"], ref["item_id"])), "unknown item")
        else:
            require(False, "invalid disposition reference")
    require(kind != "triaged_to_decision" or pending_decision, "triage needs pending decision")
    require(kind not in ("applied", "no_action") or not pending_decision, "cannot close pending decision")
    require(kind != "deferred" or any("decision_id" in r for r in refs), "deferred needs retained decision")
    prior = one(db, "SELECT * FROM input_dispositions WHERE input_id=? ORDER BY rowid DESC LIMIT 1", (uid,))
    key = ident("DP")
    insert(db, "input_dispositions", disposition_id=key, input_id=uid, disposition_type=kind,
           reason=data["reason"], run_id=engine.run, supersedes=prior["disposition_id"] if prior else None, created_at=now())
    for ref in refs:
        insert(db, "disposition_refs", disposition_id=key, ref_key=canonical(ref), **ref)
    db.execute("UPDATE inputs SET status=? WHERE input_id=?", (kind, uid))
    engine.event("input_disposed", input_ref=uid, data=data)
    return {"input_id": uid, "status": kind}


def rules(engine, data):
    db = engine.db
    require(set(data) == {"rules"} and data["rules"], "rules list required")
    changes = []
    for rule in data["rules"]:
        allowed = {"rule_id", "rule_rev", "keyword", "aliases", "scope", "content", "source_type", "sources", "confirm_source", "relation"}
        require(not set(rule) - allowed, "unknown or protected rule fields")
        key, rev = rule["rule_id"], rule["rule_rev"]
        require(text(key) and isinstance(rev, int) and rev >= 1 and text(rule["content"]), "invalid rule")
        dag.applicable(rule.get("scope", {"global": True}), "", [], [])
        sources = rule.get("sources", [])
        require(rule.get("source_type") in ("EXTRACTED", "INFERRED"), "source_type required")
        require(rule["source_type"] != "EXTRACTED" or sources, "EXTRACTED needs original input")
        for uid in sources:
            require(one(db, "SELECT 1 FROM inputs WHERE input_id=?", (uid,)), "missing original input")
        relation = rule.get("relation")
        current = one(db, "SELECT * FROM rule_state WHERE rule_id=? AND status='active'", (key,))
        if current:
            require(relation and relation.get("type") == "REPLACES" and
                    (relation.get("target_id"), relation.get("target_rev")) == (key, current["rule_rev"]), "new active revision requires REPLACES")
        if relation:
            require(relation["type"] in ("REPLACES", "EXCEPTS", "CONFLICTS"), "invalid rule relation")
            target = one(db, "SELECT r.*,s.status FROM rule_revisions r JOIN rule_state s USING(rule_id,rule_rev) WHERE rule_id=? AND rule_rev=?",
                         (relation["target_id"], relation["target_rev"]))
            require(target and target["status"] == "active", "relation target must be active")
            require(relation["type"] != "EXCEPTS" or (key != target["rule_id"] and rule.get("scope") and rule.get("scope") != {"global": True}), "exception needs distinct ID and local scope")
        conflict = relation and relation["type"] == "CONFLICTS"
        require(conflict or text(rule.get("confirm_source")), "activation requires confirmation source")
        insert(db, "rule_revisions", rule_id=key, rule_rev=rev, keyword=rule.get("keyword", key),
               aliases_json=canonical(rule.get("aliases", [])), scope_json=canonical(rule.get("scope", {"global": True})),
               content=rule["content"], source_type=rule["source_type"], content_sha256=sha(rule), created_run=engine.run)
        for uid in sources:
            insert(db, "rule_sources", rule_id=key, rule_rev=rev, input_id=uid, source_span_json=canonical({"mode": "full_input"}))
        decision = None
        if conflict:
            blocked = [r["task_id"] for r in rows(db, "SELECT * FROM task_rules WHERE plan_version=? AND rule_id=? AND rule_rev=?",
                       (engine.version(), target["rule_id"], target["rule_rev"]))]
            decision = add_decision(engine, dict(input_id=sources[0] if sources else None, question="冲突规则 " + key,
                         options=["保留现行规则", "确认新规则并修订"], blocks=blocked))
        if relation and relation["type"] == "REPLACES":
            db.execute("UPDATE rule_state SET status='deprecated',effective_run=? WHERE rule_id=? AND rule_rev=?",
                       (engine.run, target["rule_id"], target["rule_rev"]))
        insert(db, "rule_state", rule_id=key, rule_rev=rev, status="candidate" if conflict else "active",
               confirmation_source=rule.get("confirm_source"), effective_run=engine.run)
        if relation:
            insert(db, "rule_relations", relation_id=ident("RR"), source_id=key, source_rev=rev,
                   target_id=target["rule_id"], target_rev=target["rule_rev"], relation_type=relation["type"],
                   decision_id=decision, created_run=engine.run)
        engine.event("rule_added", data={"rule_id": key, "rule_rev": rev, "relation": relation, "decision_id": decision})
        changes.append([key, rev])
    return {"rules": changes, "invalidations": engine.invalidate_drift()}


def validate_plan(db, data):
    require(text(data.get("version_id")) and text(data.get("goal")) and isinstance(data.get("non_goals"), list), "version, goal and Non-goals required")
    require(data.get("items") and isinstance(data.get("edges", []), list), "items required")
    items = {x["id"]: x for x in data["items"]}
    require(len(items) == len(data["items"]), "duplicate item ID")
    require(any(x.get("kind") == "gate" and x.get("required", True) for x in items.values()), "required overall gate missing")
    dag.acyclic(items, [(x["id"], x["parent_id"]) for x in items.values() if x.get("parent_id")])
    dag.acyclic(items, [(x["dependent"], x["prerequisite"]) for x in data.get("edges", [])])
    for edge in data.get("edges", []):
        require(edge["type"] in ("artifact_dep", "verify_dep", "order_only"), "invalid edge type")
        require(all(items[edge[k]]["kind"] != "plan" for k in ("dependent", "prerequisite")), "dependency must point to executable item")
    for x in items.values():
        require(x.get("kind") in ("plan", "task", "gate") and text(x.get("title")) and text(x.get("objective")), "invalid item")
        if x.get("parent_id"):
            require(items[x["parent_id"]]["kind"] == "plan", "parent must be a plan")
        if x["kind"] == "plan":
            continue
        bound = {tuple(r) for r in x.get("rules", [])}
        require(bound, "task needs frozen rule bindings")
        for pair in bound:
            require(one(db, "SELECT 1 FROM rule_state WHERE rule_id=? AND rule_rev=? AND status='active'", pair), "rule must be active")
        checks, covered = x.get("criteria", []), set()
        require(checks and len({c["id"] for c in checks}) == len(checks), "criteria missing or duplicate")
        for c in checks:
            require(text(c.get("description")) and "expected" in c and c.get("watch") and all(text(p) for p in c["watch"]), "incomplete criterion")
            require(c.get("kind") in ("command", "human"), "invalid check kind")
            require(c["kind"] != "command" or isinstance(c.get("command"), list) and c["command"] and all(text(a) for a in c["command"]), "command argv required")
            refs = {tuple(r) for r in c.get("rules", [])}
            require(refs and refs <= bound, "criterion needs declared rules")
            covered |= refs
        require(covered == bound, "bound rules lack criteria")
    return items


def approve(engine, data, source):
    db = engine.db
    items = validate_plan(db, data)
    require(text(source), "approval source required")
    for x in items.values():
        for c in x.get("criteria", []):
            for path in c["watch"]:
                from .common import path_in
                path_in(engine.root, path)
    version = data["version_id"]
    insert(db, "plan_versions", version_id=version, goal=data["goal"], non_goals_json=canonical(data["non_goals"]),
           snapshot_json=canonical(data), snapshot_sha256=sha(data), approval_source=source,
           previous_version=engine.version(), created_run=engine.run, approved_at=now())
    pending = dict(items)
    while pending:
        for key, x in list(pending.items()):
            if x.get("parent_id") in pending:
                continue
            insert(db, "plan_items", plan_version=version, item_id=key, parent_id=x.get("parent_id"), kind=x["kind"],
                   title=x["title"], objective=x["objective"], required=int(x.get("required", True)), sort_order=x.get("order", 0), status="todo")
            del pending[key]
    for x in items.values():
        for rid, rev in x.get("rules", []):
            insert(db, "task_rules", plan_version=version, task_id=x["id"], rule_id=rid, rule_rev=rev)
        for c in x.get("criteria", []):
            insert(db, "criteria", plan_version=version, task_id=x["id"], criterion_id=c["id"], description=c["description"],
                   check_kind=c["kind"], command_json=canonical(c["command"]) if c["kind"] == "command" else None,
                   expected_json=canonical(c["expected"]), watch_paths_json=canonical(c["watch"]), criterion_sha256=sha(c))
            for rid, rev in c["rules"]:
                insert(db, "criterion_rules", plan_version=version, task_id=x["id"], criterion_id=c["id"], rule_id=rid, rule_rev=rev)
    for e in data.get("edges", []):
        insert(db, "task_edges", plan_version=version, dependent_id=e["dependent"], prerequisite_id=e["prerequisite"], edge_type=e["type"])
    db.execute("UPDATE project_state SET active_plan=?", (version,))
    engine.event("plan_approved", data={"version": version, "source": source})
    return {"plan_version": version}
