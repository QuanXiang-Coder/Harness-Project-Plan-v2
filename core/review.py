"""Technical gates and receipt-backed human acceptance."""
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path

from . import dag
from .common import Reject, canonical, hashes, now, require, sha
from .db import insert, one, rows
from .plans import ident


def subject(db, root, version):
    proofs = {}
    for item in rows(db, "SELECT * FROM plan_items WHERE plan_version=? ORDER BY item_id", (version,)):
        if item["kind"] == "plan":
            continue
        proofs[item["item_id"]] = dict(status=item["status"], actual_artifacts=hashes(root, dag.task_paths(db, version, item["item_id"])), evidence=dag.latest_evidence(db, version, item["item_id"]),
                                      rules=dag.bundle(db, version, item["item_id"])["rules"])
    return sha(dict(version=version, proofs=proofs,
               inputs=rows(db, "SELECT input_id,raw_sha256,status FROM inputs ORDER BY input_id"),
               dispositions=rows(db, "SELECT * FROM input_dispositions ORDER BY rowid"),
               decisions=rows(db, "SELECT * FROM decisions ORDER BY rowid"),
               active_rules=rows(db, "SELECT * FROM rule_state ORDER BY rule_id,rule_rev"),
               drift=dag.drift(db, root, version)))


def receipt_verify(root, receipt, review, challenge, historical=False):
    require(isinstance(receipt, dict), "receipt must be an object")
    path = os.environ.get("HPP_TRUST_CONFIG")
    require(path, "no trusted human channel configured", "identity")
    cfg_path = Path(path).resolve()
    require(cfg_path.is_absolute() and root.resolve() not in cfg_path.parents, "trust config must be outside project", "identity")
    cfg = json.loads(cfg_path.read_text(encoding="utf8"))
    key = cfg.get("issuers", {}).get(receipt.get("issuer"))
    require(key and not key.get("revoked"), "untrusted or revoked issuer", "identity")
    key_path = Path(key["key_file"]).resolve()
    require(root.resolve() not in key_path.parents, "key must be outside project", "identity")
    unsigned = {k: v for k, v in receipt.items() if k != "signature"}
    sig = hmac.new(key_path.read_bytes(), canonical(unsigned).encode("utf8"), hashlib.sha256).hexdigest()
    require(hmac.compare_digest(sig, str(receipt.get("signature", ""))), "invalid receipt signature", "identity")
    for field in ("project_id", "review_id", "subject_digest", "nonce", "action", "task_id"):
        require(receipt.get(field) == challenge.get(field), "receipt binding mismatch: " + field, "identity")
    require((historical or time.time() < challenge["expires_at"]) and receipt.get("issued_at", 0) <= time.time() and
            receipt.get("issued_at", 0) >= challenge["issued_at"], "expired receipt", "identity")
    require(receipt.get("actor") in key.get("actors", []) and receipt.get("role") == "human", "authenticated human required", "identity")
    require(review["subject_digest"] == receipt["subject_digest"], "review changed", "identity")
    return receipt["issuer"]


def gates(db, root, version):
    items = rows(db, "SELECT * FROM plan_items WHERE plan_version=? AND kind<>'plan' AND required=1", (version,))
    failures = []
    if not version or not items:
        failures.append(dict(type="no_approved_plan"))
    captured = rows(db, "SELECT input_id,status FROM inputs WHERE status IN('captured','triaged_to_decision')")
    if captured:
        failures.append(dict(type="pending_input", items=captured))
    pending = rows(db, "SELECT decision_id FROM decisions WHERE status='pending'")
    if pending:
        failures.append(dict(type="pending_decisions", items=pending))
    drift = dag.drift(db, root, version)
    if drift["would_invalidate"]:
        failures.append(dict(type="drift", items=drift["would_invalidate"]))
    incomplete = [i["item_id"] for i in items if i["status"] not in ("verified", "accepted")]
    if incomplete:
        failures.append(dict(type="unverified_tasks", items=incomplete))
    covered = set()
    for item in items:
        if item["status"] not in ("verified", "accepted") or item["item_id"] in drift["would_invalidate"]:
            continue
        for proof in dag.latest_evidence(db, version, item["item_id"]):
            for rule in rows(db, "SELECT rule_id,rule_rev FROM rule_coverage WHERE evidence_id=?", (proof["evidence_id"],)):
                covered.add((rule["rule_id"], rule["rule_rev"]))
    active = rows(db, "SELECT r.rule_id,r.rule_rev FROM rule_revisions r JOIN rule_state s USING(rule_id,rule_rev) "
                       "WHERE s.status='active' AND r.source_type='EXTRACTED'")
    uncovered = [r for r in active if (r["rule_id"], r["rule_rev"]) not in covered]
    if uncovered:
        failures.append(dict(type="uncovered_rules", items=uncovered))
    return failures


def state(db, root, version):
    failures = gates(db, root, version)
    digest = subject(db, root, version)
    accepted = None
    for a in rows(db, "SELECT a.*,r.verified_receipt_json,r.verifier_id FROM acceptances a JOIN reviews r USING(review_id) "
                  "WHERE a.task_id IS NULL AND a.plan_version=? AND a.subject_digest=? ORDER BY a.rowid DESC", (version, digest)):
        # Revocation is rechecked on every query without mutating historical records.
        try:
            receipt = json.loads(a["verified_receipt_json"])
            challenges = rows(db, "SELECT detail_json FROM events WHERE event_type='human_challenge'")
            challenge = next((json.loads(e["detail_json"]) for e in challenges if json.loads(e["detail_json"]).get("nonce") == receipt["nonce"]), None)
            if challenge:
                receipt_verify(root, receipt, a, challenge, historical=True)
                accepted = a["acceptance_id"]
                break
        except (KeyError, OSError, ValueError, Reject):
            pass
    return dict(status="ACCEPTED" if accepted and not failures else "GATES_BLOCKED" if failures else "WAITING_HUMAN",
                subject_digest=digest, acceptance_id=accepted if not failures else None, gates=failures)


def submit(engine, data):
    require(isinstance(data.get("evidence_ids"), list) and isinstance(data.get("gap_report"), str), "evidence and gap report required")
    require(data.get("comparison") and isinstance(data["comparison"], list), "requirement-to-evidence comparison required")
    version = engine.version()
    ids = data["evidence_ids"]
    for eid in ids:
        require(one(engine.db, "SELECT 1 FROM evidence WHERE evidence_id=? AND plan_version=?", (eid, version)), "unknown review evidence")
    key = ident("RV")
    insert(engine.db, "reviews", review_id=key, plan_version=version, run_id=engine.run,
           subject_digest=subject(engine.db, engine.root, version), rule_version_set_json=canonical(
               rows(engine.db, "SELECT rule_id,rule_rev FROM rule_state WHERE status='active' ORDER BY rule_id,rule_rev")),
           artifact_hashes_json=canonical(engine.manifest()), reviewer_source_json=canonical(dict(
               claimed=data.get("reviewer_source"), origin="model", comparison=data["comparison"], task_id=data.get("task_id"))),
           trust_class="model_submitted_review", gap_report=data["gap_report"], created_at=now())
    for eid in ids:
        insert(engine.db, "review_items", review_id=key, evidence_id=eid)
    engine.event("model_submitted_review", data={"review_id": key})
    return dict(review_id=key, trust_class="model_submitted_review")


def challenge(engine, review_id):
    r = one(engine.db, "SELECT * FROM reviews WHERE review_id=? AND plan_version=?", (review_id, engine.version()))
    require(r and r["subject_digest"] == subject(engine.db, engine.root, engine.version()), "stale review")
    task_id = json.loads(r["reviewer_source_json"]).get("task_id")
    if task_id:
        from .runner import dependencies, task
        dependencies(engine, task_id)
        task(engine, task_id)
        proof = one(engine.db, "SELECT * FROM attempts WHERE plan_version=? AND task_id=? ORDER BY rowid DESC LIMIT 1", (engine.version(), task_id))
        require(proof, "task has no check attempt")
        pending = rows(engine.db, "SELECT * FROM evidence WHERE attempt_id=?", (proof["attempt_id"],))
        require(pending and all(e["outcome"] in ("passed", "unverified") for e in pending), "failed command cannot be signed away")
        all_ids = {e["evidence_id"] for e in pending}
    else:
        require(not gates(engine.db, engine.root, engine.version()), "project gates not met")
        all_ids = None
    if all_ids is None:
        all_ids = {e["evidence_id"] for t in rows(engine.db, "SELECT item_id FROM plan_items WHERE plan_version=? AND kind<>'plan' AND required=1", (engine.version(),))
                   for e in dag.latest_evidence(engine.db, engine.version(), t["item_id"])}
    read = {r["evidence_id"] for r in rows(engine.db, "SELECT evidence_id FROM review_items WHERE review_id=?", (review_id,))}
    require(all_ids <= read, "review omitted required evidence")
    stamp = time.time()
    data = dict(project_id=one(engine.db, "SELECT project_id FROM project_state")["project_id"], review_id=review_id,
                subject_digest=r["subject_digest"], nonce=secrets.token_hex(24), action="accept-task" if task_id else "accept-project", task_id=task_id, issued_at=stamp, expires_at=stamp+3600)
    engine.event("human_challenge", data=data)
    return data


def accept(engine, receipt):
    db, version = engine.db, engine.version()
    r = one(db, "SELECT * FROM reviews WHERE review_id=?", (receipt.get("review_id"),))
    require(r and r["plan_version"] == version and r["subject_digest"] == subject(db, engine.root, version), "stale or unknown review")
    events = rows(db, "SELECT * FROM events WHERE event_type='human_challenge' ORDER BY event_id DESC")
    ch = next((json.loads(e["detail_json"]) for e in events if json.loads(e["detail_json"]).get("nonce") == receipt.get("nonce")), None)
    require(ch, "unknown challenge")
    task_id = ch.get("task_id")
    if not task_id:
        require(not gates(db, engine.root, version), "project gates not met")
    require(not any(json.loads(e["detail_json"]).get("nonce") == receipt.get("nonce") for e in rows(db, "SELECT * FROM events WHERE event_type='human_accepted'")), "receipt replay")
    verifier = receipt_verify(engine.root, receipt, r, ch)
    key = ident("HR")
    copy = dict(r)
    copy.update(review_id=key, run_id=engine.run, trust_class="verified_human", verifier_id=verifier,
                verified_receipt_json=canonical(receipt), reviewer_source_json=canonical(dict(issuer=verifier, actor=receipt["actor"])), created_at=now())
    insert(db, "reviews", **copy)
    for e in rows(db, "SELECT evidence_id FROM review_items WHERE review_id=?", (r["review_id"],)):
        insert(db, "review_items", review_id=key, **e)
    if task_id:
        from .runner import dependencies
        dependencies(engine, task_id)
        old = one(db, "SELECT * FROM attempts WHERE plan_version=? AND task_id=? ORDER BY rowid DESC LIMIT 1", (version, task_id))
        require(old, "missing task attempt")
        require(json.loads(old["artifact_before_json"]) == json.loads(old["artifact_after_json"] or "null") ==
                hashes(engine.root, dag.task_paths(db, version, task_id)), "task artifacts changed since check")
        require(json.loads(old["rule_version_set_json"]) == dag.bundle(db, version, task_id)["ids"] and
                json.loads(old["dependency_evidence_json"]) == dag.dependency_evidence(db, version, task_id), "task dependencies or rules changed")
        proof = rows(db, "SELECT * FROM evidence WHERE attempt_id=?", (old["attempt_id"],))
        require(proof and all(e["outcome"] in ("passed", "unverified") for e in proof), "failed checks not acceptable")
        new = dict(old)
        new.update(attempt_id=ident("HAT"), run_id=engine.run, state="passed", error_type=None, error_fingerprint=None,
                   error_reason=None, started_at=now(), finished_at=now())
        insert(db, "attempts", **new)
        for e in proof:
            value = dict(e)
            value.update(evidence_id=ident("HEV"), attempt_id=new["attempt_id"], run_id=engine.run,
                         outcome="passed", artifact_summary="human confirmed via " + key, created_at=now())
            insert(db, "evidence", **value)
            for rule in rows(db, "SELECT rule_id,rule_rev FROM criterion_rules WHERE plan_version=? AND task_id=? AND criterion_id=?", (version, task_id, e["criterion_id"])):
                insert(db, "rule_coverage", evidence_id=value["evidence_id"], **rule, explanation="human confirmed via " + key)
        db.execute("UPDATE plan_items SET status='verified' WHERE plan_version=? AND item_id=?", (version, task_id))
        engine.aggregate()
    insert(db, "acceptances", acceptance_id=ident("AC"), review_id=key, plan_version=version,
           task_id=task_id, run_id=engine.run, rule_version_set_json=r["rule_version_set_json"], artifact_hashes_json=r["artifact_hashes_json"],
           subject_digest=r["subject_digest"], reviewer_source_json=copy["reviewer_source_json"], accepted_at=now())
    engine.event("human_accepted", data={"nonce": receipt["nonce"], "review_id": key})
    return {"accepted": True}
