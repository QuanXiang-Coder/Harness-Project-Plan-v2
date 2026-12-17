"""The only business write boundary for hpp/2."""
import json
import uuid
from pathlib import Path

from . import compact, dag, db as store, plans, projector, review, runner
from .common import Reject, canonical, hashes, now, path_in, require, sha, text
from .db import insert, one, rows


class Engine:
    def __init__(self, root, run_id=None, turn_id="local-turn", rule_budget=1800, timeout=600):
        self.root = Path(root).absolute().resolve()
        self.path = path_in(self.root, ".hpp/state.db", True)
        self.run = run_id or "RUN" + uuid.uuid4().hex
        self.turn = turn_id
        self.rule_budget = rule_budget
        self.timeout = timeout
        self.db = None

    def version(self):
        return one(self.db, "SELECT active_plan FROM project_state")["active_plan"]

    def rev(self):
        return one(self.db, "SELECT state_rev FROM project_state")["state_rev"]

    def event(self, kind, task=None, before=None, after=None, data=None, input_ref=None, version=None, summary=None):
        insert(self.db, "events", run_id=self.run, turn_id=self.turn, plan_version=version or self.version(),
               task_id=task, input_ref=input_ref, event_type=kind, from_state=before, to_state=after,
               reply_summary=summary, actions_and_checks_json=canonical((data or {}).get("actions_and_checks", [dict(action=kind, result=data or {})])),
               detail_json=canonical(data or {}), created_at=now())

    def commit_phase(self):
        self.db.execute("UPDATE project_state SET state_rev=state_rev+1")
        self.db.commit()

    def invalidate(self, direct, reason):
        version = self.version()
        affected = dag.descendants(self.db, version, direct)
        changed = []
        for key in sorted(affected):
            old = one(self.db, "SELECT status FROM plan_items WHERE plan_version=? AND item_id=?", (version, key))
            if old and old["status"] != "stale":
                self.db.execute("UPDATE plan_items SET status='stale' WHERE plan_version=? AND item_id=?", (version, key))
                self.event("stale", key, old["status"], "stale", {"reason": reason})
                changed.append(key)
        self.aggregate()
        return changed

    def invalidate_drift(self):
        found = dag.drift(self.db, self.root, self.version())
        return self.invalidate(found["direct"], found["reasons"]) if found["direct"] else []

    def aggregate(self):
        version = self.version()
        containers = rows(self.db, "SELECT * FROM plan_items WHERE plan_version=? AND kind='plan'", (version,))
        for _ in containers:
            for item in containers:
                children = rows(self.db, "SELECT status FROM plan_items WHERE plan_version=? AND parent_id=? AND required=1", (version, item["item_id"]))
                status = "verified" if children and all(c["status"] in ("verified", "accepted") for c in children) else "todo"
                self.db.execute("UPDATE plan_items SET status=? WHERE plan_version=? AND item_id=?", (status, version, item["item_id"]))

    def manifest(self):
        version = self.version()
        paths = {p for t in rows(self.db, "SELECT item_id FROM plan_items WHERE plan_version=?", (version,))
                 for p in dag.task_paths(self.db, version, t["item_id"])}
        return hashes(self.root, sorted(paths))

    def write(self, action, operation, payload, request_id, expected_rev=None, **args):
        self.db = store.connect(self.path, run_id=self.run)
        d = self.db
        require(one(d, "SELECT schema_version FROM project_state")["schema_version"] == 2, "migration required")
        request_digest = sha(dict(action=action, operation=operation, payload=payload, args=args, turn=self.turn))
        d.execute("BEGIN IMMEDIATE")
        old = one(d, "SELECT * FROM runs WHERE request_id=?", (request_id,))
        if old:
            require(old["request_digest"] == request_digest, "request ID content conflict")
            require(old["state"] != "running", "request interrupted or running; inspect before recovery")
            result = json.loads(old["result_json"])
            result["replayed"] = True
            result["run_id"] = old["run_id"]
            result["state_rev"] = self.rev()
            # Preserve the operation outcome, but never replay a stale project conclusion.
            found = dag.drift(d, self.root, self.version())
            current = projector.card(d, self.root, found)
            result.update(project_acceptance=review.state(d, self.root, self.version()),
                          task_verification=current["tasks"], next_action=current["next_task"], current_drift=found)
            projection = projector.status(d, self.root)
            result["projection_status"] = projection
            if any(v == "stale" for v in projection.values()):
                result.update(code=5, saved=True, warning="saved_but_view_stale; rebuild views only")
            d.rollback()
            return result
        require(expected_rev is None or expected_rev == self.rev(), "state_rev conflict")
        insert(d, "runs", run_id=self.run, turn_id=self.turn, actor_id="calling-agent", actor_origin="model",
               started_at=now(), state="running", request_id=request_id, request_digest=request_digest)
        applied = self.invalidate_drift() if action in ("work", "review", "plan") else []
        self.event("operation_started", data={"action": action, "operation": operation})
        self.commit_phase()
        d.execute("BEGIN IMMEDIATE")
        try:
            result = self.dispatch(action, operation, payload, **args)
            self.aggregate()
            self.event("operation_completed", data={"action": action, "operation": operation})
            status = projector.card(d, self.root, dag.drift(d, self.root, self.version()))
            project = review.state(d, self.root, self.version())
            response = dict(code=0, saved=True, data=result, project_acceptance=project,
                            task_verification=status["tasks"], next_action=status["next_task"], applied_invalidations=applied)
            if action == "work" and operation == "check" and result.get("state") != "verified":
                response["code"] = 2
            elif action == "work":
                if status["next_task"]:
                    response["code"] = 3
                elif any(t["kind"] != "plan" and t["status"] not in ("verified", "accepted") for t in status["tasks"]):
                    response["code"] = 4
            d.execute("UPDATE runs SET state='committed',finished_at=?,result_json=? WHERE run_id=?", (now(), canonical(response), self.run))
            self.commit_phase()
        except (Reject, ValueError, KeyError, TypeError, OSError, store.sqlite3.Error) as exc:
            d.rollback()
            d.execute("BEGIN IMMEDIATE")
            self.event("operation_failed", data={"error": str(exc)})
            response = dict(code=2, saved=bool(applied), data=getattr(exc, "data", {}), error=str(exc),
                            error_type=getattr(exc, "kind", "request"), applied_invalidations=applied)
            d.execute("UPDATE runs SET state='failed',finished_at=?,result_json=? WHERE run_id=?", (now(), canonical(response), self.run))
            self.commit_phase()
        try:
            projector.render(d, self.root)
            response["projection_status"] = "current"
        except OSError as exc:
            response.update(code=5, saved=True, projection_status="saved_but_view_stale", warning=str(exc))
        response.update(run_id=self.run, state_rev=self.rev())
        return response

    def dispatch(self, action, op, p, **args):
        d = self.db
        if action == "input":
            if op == "capture":
                require(set(p) <= {"input_id", "raw_text", "source_ref", "redacted"}, "unknown input field")
                require(text(p.get("raw_text")) and text(p.get("source_ref")), "original text and source required")
                key = p.get("input_id", plans.ident("U"))
                old = one(d, "SELECT * FROM inputs WHERE input_id=?", (key,))
                if old:
                    require(old["raw_text"] == p["raw_text"] and old["source_ref"] == p["source_ref"] and old["redacted"] == int(p.get("redacted", False)), "original input immutable")
                else:
                    insert(d, "inputs", input_id=key, raw_text=p["raw_text"], source_ref=p["source_ref"],
                           raw_sha256=sha(p["raw_text"].encode("utf8")), redacted=int(p.get("redacted", False)),
                           status="captured", capture_run=self.run, created_at=now())
                self.event("input_captured", input_ref=key)
                return dict(input_id=key, captured_only=True) if args.get("capture_only") else dict(input_id=key, candidates=store.search(d, p["raw_text"]))
            if op == "dispose":
                require(not set(p) - {"input_id", "disposition_type", "reason", "refs", "expected_rev"}, "unknown disposition field")
                require(p.get("expected_rev", self.rev()-1) in (self.rev(), self.rev()-1), "disposition revision conflict")
                return plans.dispose(self, p)
            if op == "resolve":
                return plans.resolve(self, p)
            if op == "decision":
                return {"decision_id": plans.add_decision(self, p)}
            if op == "reply":
                require(text(p.get("reply_summary")) and len(p["reply_summary"]) <= 400, "summary required, max 400 characters")
                require(one(d, "SELECT 1 FROM inputs WHERE input_id=?", (p.get("input_ref"),)), "original input required")
                require(isinstance(p.get("actions_and_checks"), list), "actual actions/checks required")
                self.event("turn_summary", input_ref=p["input_ref"], summary=p["reply_summary"], data={"actions_and_checks": p["actions_and_checks"]})
                return {"recorded": True}
        if action == "plan":
            if op == "approve":
                return plans.approve(self, p, args.get("source"))
            if op == "rules":
                return plans.rules(self, p)
            if op == "activate":
                require(text(args.get("source")), "activation source required")
                require(one(d, "SELECT 1 FROM plan_versions WHERE version_id=?", (p["version_id"],)), "unknown version")
                d.execute("UPDATE project_state SET active_plan=?", (p["version_id"],))
                self.invalidate([t["item_id"] for t in rows(d, "SELECT item_id FROM plan_items WHERE plan_version=? AND kind<>'plan'", (p["version_id"],))], "reactivation requires revalidation")
                self.event("plan_activated", data=dict(p, source=args["source"]))
                return p
        if action == "work":
            key = args.get("task_id")
            if op == "begin":
                return runner.begin(self, key)
            if op == "submit":
                return runner.submit(self, key, p)
            if op == "check":
                return runner.check(self, key, args.get("ack"))
            if op == "block":
                return runner.block(self, key, p)
            if op == "unlock":
                return runner.unlock(self, key, args.get("reason"))
            if op == "recover":
                require(text(p.get("reason")), "recovery requires observed state and reason")
                old = one(d, "SELECT * FROM runs WHERE run_id=? AND state='running'", (p.get("run_id"),))
                require(old and old["run_id"] != self.run, "unknown unfinished run")
                d.execute("UPDATE attempts SET state='interrupted',error_type='interrupted',error_reason=?,finished_at=? WHERE run_id=? AND state='running'", (p["reason"], now(), old["run_id"]))
                d.execute("UPDATE runs SET state='interrupted',finished_at=?,result_json=? WHERE run_id=?", (now(), canonical(dict(code=2, recovered=True)), old["run_id"]))
                self.event("run_recovered", data=p)
                return {"recovered": old["run_id"], "business_command_replayed": False}
        if action == "review":
            if op == "compact":
                return compact.apply(self, p)
            if op == "submit":
                return review.submit(self, p)
            if op == "request-human":
                return review.challenge(self, p["review_id"])
            if op == "accept":
                return review.accept(self, p)
        raise Reject("unknown operation")

    def close(self):
        if self.db:
            self.db.close()
