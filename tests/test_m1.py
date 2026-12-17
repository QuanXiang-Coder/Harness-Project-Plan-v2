"""M1 adversarial contracts. Exercise the real CLI and inspect persisted facts."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

import pytest

CLI = Path(__file__).resolve().parents[1] / "core/hpp.py"
sys.path.insert(0, str(CLI.parents[1]))
from core import db as storage
from core import projector
from core.engine import Engine
from core.common import canonical


class Project:
    def __init__(self, root):
        self.root = root
        self.index = 0
        self.env = dict(os.environ, PYTHONUTF8="1")

    def call(self, *args, data=None, body=None, ok=True, extra=()):
        if data is not None:
            self.index += 1
            f = self.root / ("request-%s.json" % self.index)
            f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")
            args = tuple(str(f) if x == "@" else x for x in args)
        r = subprocess.run([sys.executable, "-X", "utf8", str(CLI), *args, "--project-root", str(self.root), *extra],
                           input=body.encode("utf8") if body is not None else None, capture_output=True, env=self.env)
        assert not r.stderr, r.stderr.decode("utf8", "replace")
        value = json.loads(r.stdout.decode("utf8"))
        assert r.returncode == value["code"]
        if ok:
            assert value["code"] in (0, 3, 4, 5), value
        else:
            assert value["code"] == 2, value
        return value

    def sql(self, query, params=()):
        with sqlite3.connect(self.root / ".hpp/state.db") as c:
            c.row_factory = sqlite3.Row
            return [dict(x) for x in c.execute(query, params)]

    def capture(self, uid="U1", text="P01"):
        return self.call("input", "--file", "-", "--source", "test/"+uid, "--id", uid, body=text)

    def rules(self, rid="R1", rev=1, **extra):
        rule = dict(rule_id=rid, rule_rev=rev, content="value P01", source_type="EXTRACTED", sources=["U1"], confirm_source="U1")
        rule.update(extra)
        return self.call("plan", "--rules", "@", data={"rules": [rule]})

    def plan(self, version="V1", tasks=("T1",), edges=(), weak=False):
        defs = [dict(id="P", kind="plan", title="阶段", objective="交付")]
        for i, t in enumerate(tasks):
            code = "from pathlib import Path;p=Path('%s.txt');print('actual='+p.read_text());" % t
            code += "assert len(p.read_bytes())==3" if weak else "assert p.read_text()=='P01'"
            defs.append(dict(id=t, parent_id="P", kind="gate" if i == len(tasks)-1 else "task", title=t,
                             objective="produce P01", order=i, rules=[["R1", 1]], criteria=[dict(id="C", kind="command",
                             command=[sys.executable, "-c", code], description="P01", expected={"text": "P01"}, watch=[t+".txt"], rules=[["R1", 1]])]))
        return dict(version_id=version, goal="交付 P01", non_goals=["无网络服务"], items=defs, edges=list(edges))

    def approve(self, p):
        return self.call("plan", "--approve", "@", "--source", "U1", data=p)

    def setup(self, tasks=("T1",), edges=(), weak=False):
        self.call("start", "--init")
        self.capture()
        self.rules()
        p = self.plan(tasks=tasks, edges=edges, weak=weak)
        self.approve(p)
        self.call("input", "--dispose", "@", data=dict(input_id="U1", disposition_type="applied", reason="已绑定计划", refs=[dict(plan_version="V1")]))
        return p

    def verify(self, task="T1", value="P01", ok=True, **kw):
        (self.root / (task+".txt")).write_text(value, encoding="utf8")
        self.call("work", task, "--submit", "@", data={"work": "生成文件"})
        return self.call("work", task, "--check", ok=ok, extra=tuple(kw.get("extra", ())))

    def human(self, tmp_path, review_id):
        # Trusted configuration belongs to a separate host directory, not project input.
        trust = tmp_path / "host"
        trust.mkdir(exist_ok=True)
        key = trust / "test.key"
        key.write_bytes(b"isolated-test-key-only")
        config = trust / "trusted.json"
        config.write_text(json.dumps({"issuers": {"test-host": {"key_file": str(key), "actors": ["alice"]}}}))
        self.env["HPP_TRUST_CONFIG"] = str(config)
        challenge = self.call("review", "--request-human", "--review-id", review_id)["data"]
        receipt = dict(challenge, issuer="test-host", actor="alice", role="human")
        receipt["issued_at"] = time.time()
        receipt["signature"] = hmac.new(key.read_bytes(), canonical(receipt).encode("utf8"), hashlib.sha256).hexdigest()
        return receipt, key, config

    def model_review(self):
        ids = [x["evidence_id"] for x in self.sql("SELECT evidence_id FROM evidence WHERE outcome='passed' AND plan_version=(SELECT active_plan FROM project_state)")]
        return self.call("review", "--submit", "@", data=dict(evidence_ids=ids, gap_report="", comparison=[dict(requirement="R1", evidence=ids)], reviewer_source="independent_reviewer"))["data"]["review_id"]


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "业务项目"
    root.mkdir()
    return Project(root)


def test_A01_weak_check_cannot_self_accept(project):
    project.setup(weak=True)
    r = project.verify(value="P00")
    assert r["data"]["state"] == "verified"
    rid = project.model_review()
    assert project.sql("SELECT trust_class FROM reviews WHERE review_id=?", (rid,))[0]["trust_class"] == "model_submitted_review"
    project.call("review", "--accept", "@", data=dict(review_id=rid, accepted_by="independent_reviewer"), ok=False)
    assert not project.sql("SELECT * FROM acceptances")
    e = project.sql("SELECT * FROM evidence")[0]
    assert "P00" in e["stdout_snippet"]
    assert (project.root / e["stdout_path"]).read_text().strip() == "actual=P00"


def test_A02_and_A32_real_human_and_forgery(project, tmp_path):
    project.setup()
    project.verify()
    receipt, key, cfg = project.human(tmp_path, project.model_review())
    fake = dict(receipt, actor="mallory")
    project.call("review", "--accept", "@", data=fake, ok=False)
    project.call("review", "--accept", "@", data=receipt)
    assert project.call("review")["data"]["project_acceptance"]["status"] == "ACCEPTED"
    project.call("review", "--accept", "@", data=receipt, ok=False)
    cfg.write_text(cfg.read_text().replace('"key_file":', '"revoked": true, "key_file":'))
    assert project.call("review", ok=False)["data"]["project_acceptance"]["status"] == "WAITING_HUMAN"


def test_A03_and_A04_new_input_and_revision(project, tmp_path):
    p = project.setup()
    project.verify()
    receipt, _, _ = project.human(tmp_path, project.model_review())
    project.call("review", "--accept", "@", data=receipt)
    project.capture("U2", "改为P02")
    r = project.call("review", ok=False)
    assert any(g["type"] == "pending_input" for g in r["data"]["project_acceptance"]["gates"])
    project.rules("R1", 2, content="P02", sources=["U2"], confirm_source="U2", relation=dict(type="REPLACES", target_id="R1", target_rev=1))
    p["version_id"] = "V2"
    p["items"][1]["rules"] = [["R1", 2]]
    p["items"][1]["criteria"][0]["rules"] = [["R1", 2]]
    project.approve(p)
    project.call("review", "--accept", "@", data=receipt, ok=False)
    assert project.sql("SELECT count(*) AS n FROM plan_items WHERE item_id='T1'")[0]["n"] == 2
    # The replacement must also remain executable, rather than leaving it permanently stale.
    p["version_id"] = "V3"
    p["items"][1]["criteria"][0]["command"][-1] = p["items"][1]["criteria"][0]["command"][-1].replace("P01", "P02")
    p["items"][1]["criteria"][0]["expected"] = {"text": "P02"}
    project.approve(p)
    assert project.verify(value="P02")["data"]["state"] == "verified"
    project.call("input","--dispose","@",data=dict(input_id="U2",disposition_type="applied",reason="采用新编号",refs=[dict(plan_version="V3")]))
    new_receipt, _, _ = project.human(tmp_path, project.model_review())
    project.call("review","--accept","@",data=new_receipt)
    assert project.call("review")["data"]["project_acceptance"]["status"] == "ACCEPTED"


def test_A05_exception_keeps_base(project):
    project.setup()
    project.rules("R2", content="例外", scope={"task_ids": ["T1"]}, relation=dict(type="EXCEPTS", target_id="R1", target_rev=1))
    result = project.call("start", "--query", "task", "--id", "T1")["data"]
    assert result["rule_ids"] == [["R1", 1], ["R2", 1]]
    assert project.sql("SELECT status FROM rule_state WHERE rule_id='R1'")[0]["status"] == "active"


def test_A06_conflict_blocks_only_branch(project):
    project.setup(tasks=("A", "D"))
    p = project.plan(version="V2", tasks=("A", "D"))
    project.rules("RD")
    p["items"][2]["rules"] = [["RD", 1]]
    p["items"][2]["criteria"][0]["rules"] = [["RD", 1]]
    project.approve(p)
    project.rules("RX", relation=dict(type="CONFLICTS", target_id="R1", target_rev=1))
    assert project.call("start")["data"]["next_task"] == "D"
    assert project.sql("SELECT status FROM rule_state WHERE rule_id='RX'")[0]["status"] == "candidate"


def test_A07_replace_needs_confirmation(project):
    project.setup()
    project.call("plan", "--rules", "@", data={"rules": [dict(rule_id="R1", rule_rev=2, content="new", source_type="EXTRACTED", sources=["U1"], relation=dict(type="REPLACES", target_id="R1", target_rev=1))]}, ok=False)
    assert project.sql("SELECT status FROM rule_state WHERE rule_id='R1'")[0]["status"] == "active"


def test_A08_and_A24_turn_end_allows_wait(project):
    project.call("start", "--init")
    project.capture()
    project.call("review", ok=False)
    for mode in ("ASK_USER", "BLOCKED", "PLAN_DISCUSS"):
        assert project.call("review", "--turn-end", "--mode", mode)["data"]["turn_end"]["allowed"]


@pytest.mark.parametrize("change", [{"reason": ""}, {"refs": []}, {"status": "applied"}, {"refs": [{"plan_version": "missing"}]}])
def test_A09_empty_disposition_rejected(project, change):
    project.setup()
    data = dict(input_id="U1", disposition_type="no_action", reason="answer", refs=[dict(plan_version="V1")])
    data.update(change)
    if "status" in data:
        data.pop("disposition_type")
    project.call("input", "--dispose", "@", data=data, ok=False)
    assert project.sql("SELECT count(*) AS n FROM input_dispositions")[0]["n"] == 1


def test_A10_multiple_sources_and_verbatim(project):
    project.call("start", "--init")
    raw = "  原话\r\n不能裁剪。  "
    project.capture("U1", raw)
    project.capture("U2", "补充")
    project.rules(sources=["U1", "U2"])
    project.rules("R2", sources=["U1"])
    assert project.sql("SELECT raw_text FROM inputs WHERE input_id='U1'")[0]["raw_text"] == raw
    assert len(project.sql("SELECT * FROM rule_sources WHERE input_id='U1'")) == 2


def test_A11_resolved_decision_still_needs_disposition(project):
    project.setup()
    project.capture("U2", "歧义")
    did = project.call("input", "--decision", "@", data=dict(question="怎么办", options=["A", "B"], blocks=["T1"]))["data"]["decision_id"]
    project.call("input", "--dispose", "@", data=dict(input_id="U2", disposition_type="triaged_to_decision", reason="等待", refs=[dict(decision_id=did)]))
    project.call("input", "--resolve-decision", "@", data=dict(decision_id=did, resolution="A", source="U2"))
    assert project.sql("SELECT status FROM inputs WHERE input_id='U2'")[0]["status"] == "triaged_to_decision"
    assert any(g["type"] == "pending_input" for g in project.call("review", ok=False)["data"]["project_acceptance"]["gates"])


def test_A12_physical_read_only(project):
    project.setup()
    project.verify()
    (project.root / "T1.txt").write_text("P02")
    def snapshot():
        return {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in (project.root / ".hpp").iterdir() if p.is_file()}
    before = snapshot()
    r = project.call("start")["data"]
    assert r["drift_detected"] and r["would_invalidate"] == ["T1"]
    assert snapshot() == before
    assert project.sql("SELECT status FROM plan_items WHERE item_id='T1'")[0]["status"] == "verified"


def test_A13_precise_edges(project):
    edges = [dict(dependent="B", prerequisite="A", type="artifact_dep"), dict(dependent="C", prerequisite="B", type="verify_dep"),
             dict(dependent="E", prerequisite="A", type="order_only")]
    project.setup(tasks=("A", "B", "C", "E", "D"), edges=edges)
    for key in ("A", "B", "C", "E", "D"):
        project.verify(key)
    (project.root/"A.txt").write_text("bad")
    assert project.call("start")["data"]["would_invalidate"] == ["A", "B", "C"]
    project.call("work", "A", "--begin")
    state = {r["item_id"]:r["status"] for r in project.sql("SELECT * FROM plan_items")}
    assert state["B"] == state["C"] == "stale"
    assert state["D"] == state["E"] == "verified"


def test_A14_containment_not_invalidation(project):
    project.setup(tasks=("A", "D"))
    project.verify("A")
    project.verify("D")
    (project.root/"A.txt").write_text("bad")
    assert project.call("start")["data"]["would_invalidate"] == ["A"]


@pytest.mark.parametrize("error", ["self", "cycle", "parent", "version"])
def test_A15_invalid_graph(project, error):
    project.setup()
    p = project.plan(version="V2", tasks=("A", "B"))
    if error == "parent":
        p["items"][0]["parent_id"] = "A"
    else:
        p["edges"] = [dict(dependent="A", prerequisite="A" if error=="self" else "missing" if error=="version" else "B", type="artifact_dep")]
        if error == "cycle":
            p["edges"].append(dict(dependent="B", prerequisite="A", type="verify_dep"))
    project.call("plan", "--approve", "@", "--source", "U1", data=p, ok=False)
    assert project.sql("SELECT active_plan FROM project_state")[0]["active_plan"] == "V1"


def test_A16_immutable_definitions(project):
    project.setup()
    with sqlite3.connect(project.root/".hpp/state.db") as c:
        with pytest.raises(sqlite3.IntegrityError):
            c.execute("UPDATE criteria SET description='weakened'")
        with pytest.raises(sqlite3.IntegrityError):
            c.execute("DELETE FROM inputs")
        with pytest.raises(sqlite3.OperationalError):
            c.execute("INSERT INTO plan_items VALUES('V1','LATE',NULL,'task','x','x',1,0,'todo')")


def test_A18_no_link_only_coverage(project):
    project.setup()
    project.verify()
    project.rules("UNBOUND")
    assert any(g["type"] == "uncovered_rules" for g in project.call("review", ok=False)["data"]["project_acceptance"]["gates"])


def test_A19_explicit_rules_ack(project):
    project.setup()
    (project.root/"T1.txt").write_text("P01")
    project.call("work", "T1", "--submit", "@", data=dict(work="file"))
    project.call("work", "T1", "--check", "--rule-budget", "1", ok=False)
    b = project.call("start", "--query", "task", "--id", "T1", "--rule-budget", "1")["data"]
    assert b["missing_rule_reads"] == 1
    project.call("work", "T1", "--check", "--rule-budget", "1", "--ack-rules", b["rule_bundle_digest"])


def test_A20_chinese_and_literal_search(project):
    project.call("start", "--init")
    project.capture(text="企业名称禁止标准化，100% 原样")
    for q in ("名称", "%", "_", "企业名称"):
        r = project.call("start", "--query", "search", "--text", q)["data"]
        assert r["search_mode"] in ("like_aliases", "mixed") and r["disclaimer"]
        assert bool(r["hits"]["inputs"]) == (q != "_")


def test_A21_no_fts_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "search_capability", lambda: "like_aliases")
    p = tmp_path/"empty.db"
    storage.initialize(p, "P")
    c = storage.connect(p, readonly=True)
    assert storage.search(c, "名称")["search_mode"] == "like_aliases"
    c.close()


def test_A22_and_A23_failure_breaker(project):
    project.setup()
    for _ in range(3):
        r = project.verify(value="P00", ok=False)
    assert r["data"]["locked"]
    before = len(project.sql("SELECT * FROM attempts"))
    project.call("work", "T1", "--check", ok=False)
    assert len(project.sql("SELECT * FROM attempts")) == before
    project.call("work", "T1", "--unlock", "--reason", "", ok=False)
    project.call("work", "T1", "--unlock", "--reason", "对照原文改值")
    project.verify()


def test_A26_and_A27_projection_only_recovery(project, monkeypatch):
    project.setup()
    e = Engine(project.root)
    monkeypatch.setattr(projector, "render", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    result = e.write("input", "capture", dict(input_id="U2", raw_text="pending", source_ref="s"), "unique-id")
    e.close()
    assert result["code"] == 5 and result["saved"]
    before = project.sql("SELECT state_rev FROM project_state")
    project.call("start", "--rebuild-views")
    assert project.sql("SELECT state_rev FROM project_state") == before


def test_A28_idempotency(project):
    project.call("start", "--init")
    args = ("input", "--file", "-", "--source", "host", "--id", "U1", "--request-id", "same")
    first = project.call(*args, body="hello")
    second = project.call(*args, body="hello")
    assert second["replayed"] and first["run_id"] == second["run_id"]
    project.call(*args, body="different", ok=False)
    assert len(project.sql("SELECT * FROM inputs")) == 1


def test_A31_uninitialized_queries(project):
    for args in [("start",), ("start", "--query", "search", "--text", "test"), ("review",)]:
        project.call(*args, ok=args[0] != "review")
    assert not (project.root/".hpp").exists()


def test_A33_summary_append(project):
    project.setup()
    data = {"actions_and_checks": [dict(work="只读核对", verification="未执行新验收")]}
    project.call("input", "--reply-summary", "已核对", "--input-ref", "U1", "--file", "@", data=data)
    project.call("input", "--reply-summary", "补录", "--input-ref", "U1", "--file", "@", data=data)
    assert [r["reply_summary"] for r in project.sql("SELECT * FROM events WHERE event_type='turn_summary'")] == ["已核对", "补录"]


def test_A34_reactivate_invalidates(project):
    p = project.setup()
    project.verify()
    p["version_id"] = "V2"
    project.approve(p)
    project.call("plan", "--activate", "V1", "--source", "U1")
    assert project.sql("SELECT status FROM plan_items WHERE plan_version='V1' AND item_id='T1'")[0]["status"] == "stale"


def test_A17_evidence_files_cannot_be_silently_replaced(project):
    project.setup()
    project.verify()
    e = project.sql("SELECT * FROM evidence")[0]
    (project.root / e["stdout_path"]).write_text("different machine output")
    assert project.call("start")["data"]["would_invalidate"] == ["T1"]
    project.call("review", ok=False)


def test_A25_crash_requires_explicit_recovery(project):
    p = project.setup()
    p["version_id"] = "V2"
    p["items"][1]["criteria"][0]["command"] = [sys.executable, "-c", "from pathlib import Path;import time;Path('entered').write_text('yes');time.sleep(30)"]
    project.approve(p)
    (project.root/"T1.txt").write_text("P01")
    project.call("work", "T1", "--submit", "@", data={"work": "file"})
    proc = subprocess.Popen([sys.executable,"-X","utf8",str(CLI),"work","T1","--check","--project-root",str(project.root)],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=project.env)
    deadline = time.time()+8
    while not (project.root/"entered").exists() and time.time()<deadline:
        time.sleep(.05)
    assert (project.root/"entered").exists()
    # Windows taskkill terminates the full process tree so the test has no orphan child.
    if os.name == "nt":
        subprocess.run(["taskkill","/PID",str(proc.pid),"/T","/F"],capture_output=True,check=True)
    else:
        proc.kill()
    proc.communicate(timeout=5)
    running = project.sql("SELECT run_id FROM attempts WHERE state='running'")[0]["run_id"]
    project.call("work", "T1", "--check", ok=False)
    project.call("work", "--recover", "@", data=dict(run_id=running, reason="已核对现场，无外部写入"))
    assert project.sql("SELECT state FROM attempts")[0]["state"] == "interrupted"
    assert len(project.sql("SELECT * FROM attempts")) == 1


def test_A29_v1_migration_and_unknown_fail_closed(project, tmp_path):
    source = tmp_path/"source.db"
    with sqlite3.connect(source) as c:
        c.execute("CREATE TABLE log(version,id,state,action,evidence,stamp)")
        c.execute("CREATE TABLE user_inputs(id,source,body,redacted,recorded)")
        c.execute("INSERT INTO user_inputs VALUES('U1','old','  old原话  ',0,'oldtime')")
        old = dict(version="v1", stages=[dict(goal="demo", tasks=[dict(id="T",accept="file",cmd=[sys.executable,"-c","pass"],watch=["out.txt"])],
                                           gate=dict(id="G",accept="all",cmd=[sys.executable,"-c","pass"],watch=["out.txt"]))])
        c.execute("INSERT INTO log VALUES('v1','@plan','approved','legacy message',?,'oldtime')",(json.dumps(old),))
        c.execute("INSERT INTO log VALUES('v1','T','passed','old pass','{}','oldtime')")
    before = source.read_bytes()
    r = project.call("start","--migrate",str(source),"--backup-dir",str(tmp_path/"backups"))
    assert source.read_bytes() == before and Path(r["data"]["backup"]).is_file()
    assert project.sql("SELECT raw_text,status FROM inputs")[0] == dict(raw_text="  old原话  ",status="captured")
    assert not project.sql("SELECT * FROM acceptances")
    assert all(t["status"] == "todo" for t in project.sql("SELECT * FROM plan_items"))
    assert len(project.sql("SELECT * FROM events WHERE event_type='legacy_event'")) == 2
    fresh = Project(tmp_path/"fresh")
    fresh.root.mkdir()
    bad = tmp_path/"unknown.db"
    with sqlite3.connect(bad) as c:
        c.execute("CREATE TABLE unexpected(x)")
    fresh.call("start","--migrate",str(bad),"--backup-dir",str(tmp_path/"backups"),ok=False)
    assert not (fresh.root/".hpp").exists()


def test_A30_rule_change_during_check_cannot_pass(project):
    p = project.setup()
    p["version_id"] = "V2"
    p["items"][1]["criteria"][0]["command"] = [sys.executable,"-c","from pathlib import Path;import time;Path('entered').write_text('yes');time.sleep(2);print('OK')"]
    project.approve(p)
    (project.root/"T1.txt").write_text("P01")
    project.call("work","T1","--submit","@",data={"work":"file"})
    proc = subprocess.Popen([sys.executable,"-X","utf8",str(CLI),"work","T1","--check","--project-root",str(project.root)],
                            stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=project.env)
    deadline = time.time()+6
    while not (project.root/"entered").exists() and time.time()<deadline:
        time.sleep(.05)
    assert (project.root/"entered").exists()
    project.rules("R1",2,relation=dict(type="REPLACES",target_id="R1",target_rev=1))
    out,err = proc.communicate(timeout=8)
    assert not err and json.loads(out)["code"] == 2
    assert project.sql("SELECT status FROM plan_items WHERE plan_version='V2' AND item_id='T1'")[0]["status"] == "stale"


def test_manual_criterion_requires_actual_human_receipt(project, tmp_path):
    p = project.setup()
    p["version_id"] = "V2"
    c = p["items"][1]["criteria"][0]
    c["kind"] = "human"
    c.pop("command")
    project.approve(p)
    r = project.verify(ok=False)
    ids = r["data"]["evidence_ids"]
    rid = project.call("review","--submit","@",data=dict(task_id="T1",evidence_ids=ids,comparison=[dict(rule="R1",evidence=ids)],gap_report="人工对照原件"))["data"]["review_id"]
    receipt, _, _ = project.human(tmp_path, rid)
    assert receipt["action"] == "accept-task"
    project.call("review","--accept","@",data=receipt)
    assert project.sql("SELECT status FROM plan_items WHERE plan_version='V2' AND item_id='T1'")[0]["status"] == "verified"
    assert project.call("review",ok=False)["data"]["project_acceptance"]["status"] == "WAITING_HUMAN"


def test_review_dry_run_and_invalid_cli_never_mutate(project):
    project.setup()
    snapshot = {p.name:p.read_bytes() for p in (project.root/".hpp").iterdir() if p.is_file()}
    project.call("review","--dry-run",ok=False)
    project.call("work","--approve","missing",ok=False)
    assert {p.name:p.read_bytes() for p in (project.root/".hpp").iterdir() if p.is_file()} == snapshot


def test_projection_partial_file_can_be_detected(project):
    project.setup()
    (project.root/".hpp/GLOSSARY.md").write_text("old")
    state = project.call("start")["data"]
    assert state["projection_status"]["GLOSSARY"] == "stale"
    rev = state["state_rev"]
    project.call("start","--rebuild-views")
    assert project.call("start")["data"]["state_rev"] == rev


def test_failure_types_not_combined(project):
    p = project.setup()
    p["version_id"] = "V2"
    p["items"][1]["criteria"][0]["command"] = ["nonexistent-hpp-executable-123"]
    project.approve(p)
    r = project.verify(ok=False)
    assert r["data"]["error_type"] == "environment" and not r["data"]["locked"]


def test_published_plan_cannot_add_items_via_write_connection(project):
    project.setup()
    d = storage.connect(project.root/".hpp/state.db", run_id="unrelated")
    with pytest.raises(sqlite3.IntegrityError):
        d.execute("INSERT INTO plan_items VALUES('V1','LATE',NULL,'task','x','x',1,0,'todo')")
    d.close()


def test_conflict_resolution_retains_original_and_resumes(project):
    project.setup()
    project.rules("RX",relation=dict(type="CONFLICTS",target_id="R1",target_rev=1))
    did=project.sql("SELECT decision_id FROM decisions WHERE status='pending'")[0]["decision_id"]
    project.call("input","--resolve-decision","@",data=dict(decision_id=did,resolution="保留原口径",source="U1",rule_action="keep_current"))
    assert project.verify()["data"]["state"] == "verified"
    assert project.sql("SELECT status FROM rule_state WHERE rule_id='R1'")[0]["status"] == "active"


@pytest.mark.parametrize("field,value",[("subject_digest","wrong"),("nonce","wrong"),("role","independent_reviewer"),("issued_at",0)])
def test_signed_but_invalid_receipts(project,tmp_path,field,value):
    project.setup()
    project.verify()
    receipt,key,_=project.human(tmp_path,project.model_review())
    receipt[field]=value
    receipt.pop("signature")
    receipt["signature"]=hmac.new(key.read_bytes(),canonical(receipt).encode("utf8"),hashlib.sha256).hexdigest()
    project.call("review","--accept","@",data=receipt,ok=False)
    assert not project.sql("SELECT * FROM acceptances")


def test_context_limits_and_five_actions():
    root = CLI.parents[1]
    assert (root/"SKILL.md").stat().st_size < 2048
    assert all(300 <= len(f.read_text(encoding="utf8")) <= 500 for f in (root/"cards").glob("*.md"))
    from core.hpp import OPERATIONS
    assert set(OPERATIONS) == {"start","input","plan","work","review"}


def test_timeout_is_environment_failure(project):
    p = project.setup()
    p["version_id"] = "V2"
    p["items"][1]["criteria"][0]["command"] = [sys.executable,"-c","import time;time.sleep(20)"]
    project.approve(p)
    r = project.verify(ok=False,extra=("--timeout","0.1"))
    assert r["data"]["error_type"] == "environment"


def test_task_review_alias_and_project_mode(project):
    project.setup()
    project.call("review", "--task", "T1", "--dry-run", ok=False)
    project.verify()
    assert project.call("review", "--task", "T1")["data"]["task_verification"]["valid"]
    project.call("review", "--project", ok=False)


def test_A19_six_required_rules_and_exception(project):
    p = project.setup()
    for i in range(2,7):
        project.rules("R"+str(i))
    project.rules("EX",scope={"task_ids":["T1"]},relation=dict(type="EXCEPTS",target_id="R1",target_rev=1))
    p["version_id"]="V2"
    bound=[["R"+str(i),1] for i in range(1,7)]+[["EX",1]]
    p["items"][1]["rules"]=bound
    p["items"][1]["criteria"][0]["rules"]=bound
    project.approve(p)
    (project.root/"T1.txt").write_text("P01")
    project.call("work","T1","--submit","@",data={"work":"file"})
    bundle=project.call("start","--query","task","--id","T1","--rule-budget","1")["data"]
    assert len(bundle["rule_ids"])==7 and bundle["missing_rule_reads"]==7
    assert ["EX",1] in bundle["rule_ids"]
    project.call("work","T1","--check","--rule-budget","1","--ack-rules","old",ok=False)
    project.call("work","T1","--check","--rule-budget","1","--ack-rules",bundle["rule_bundle_digest"])


def test_projection_failure_replayed_without_work(project, monkeypatch):
    project.setup()
    e=Engine(project.root)
    with monkeypatch.context() as m:
        m.setattr(projector,"render",lambda *a: (_ for _ in ()).throw(OSError("disk full")))
        a=e.write("input","capture",dict(input_id="U2",raw_text="pending",source_ref="s"),"repeat")
    e.close()
    assert a["code"]==5
    e=Engine(project.root)
    a=e.write("input","capture",dict(input_id="U2",raw_text="pending",source_ref="s"),"repeat")
    e.close()
    assert a["replayed"] and a["code"]==5
    project.call("start","--rebuild-views")
    assert len(project.sql("SELECT * FROM inputs WHERE input_id='U2'"))==1


def test_frozen_checker_script_drift(project):
    p=project.setup()
    p["version_id"]="V2"
    checker=project.root/"checker.py"
    checker.write_text("from pathlib import Path;assert Path('T1.txt').read_text()=='P01'")
    criterion=p["items"][1]["criteria"][0]
    criterion["command"]=[sys.executable,"checker.py"]
    criterion["watch"].append("checker.py")
    project.approve(p)
    project.verify()
    checker.write_text("pass")
    assert project.call("start")["data"]["would_invalidate"]==["T1"]


def test_repeated_check_request_never_runs_command_twice(project):
    project.setup()
    (project.root/"T1.txt").write_text("P01")
    project.call("work","T1","--submit","@",data={"work":"file"})
    project.call("work","T1","--check","--request-id","check-once")
    before=project.sql("SELECT count(*) AS n FROM attempts")
    reply=project.call("work","T1","--check","--request-id","check-once")
    assert reply["replayed"] and project.sql("SELECT count(*) AS n FROM attempts")==before


def test_criterion_must_cover_bound_rules(project):
    project.setup()
    p=project.plan(version="V2")
    p["items"][1]["criteria"][0]["rules"]=[]
    project.call("plan","--check","@",data=p,ok=False)
    project.call("plan","--approve","@","--source","U1",data=p,ok=False)


def test_corrupt_source_migration_preserves_files(project,tmp_path):
    source=tmp_path/"broken.db"
    source.write_bytes(b"not a sqlite database")
    project.call("start","--migrate",str(source),"--backup-dir",str(tmp_path/"backup"),ok=False)
    assert source.read_bytes()==b"not a sqlite database" and not (project.root/".hpp").exists()


def test_acceptance_revalidates_current_verifier_key(project,tmp_path):
    project.setup()
    project.verify()
    receipt,key,_=project.human(tmp_path,project.model_review())
    project.call("review","--accept","@",data=receipt)
    assert project.call("review")["data"]["project_acceptance"]["status"]=="ACCEPTED"
    key.write_bytes(b"rotated-host-key")
    assert project.call("review",ok=False)["data"]["project_acceptance"]["status"]=="WAITING_HUMAN"


def test_replay_does_not_restore_old_project_acceptance(project,tmp_path):
    project.setup()
    project.verify()
    receipt,_,_=project.human(tmp_path,project.model_review())
    project.call("review","--accept","@","--request-id","accept-once",data=receipt)
    project.capture("U2","改为 P02")
    r=project.call("review","--accept","@","--request-id","accept-once",data=receipt)
    assert r["replayed"] and r["project_acceptance"]["status"]=="GATES_BLOCKED"
    assert len(project.sql("SELECT * FROM acceptances"))==1
