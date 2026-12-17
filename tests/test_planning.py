import json
from pathlib import Path
from test_flow import run

TEMPLATE = Path(__file__).resolve().parents[1] / "templates/PROJECT_V2.md"


def start(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    run("init")
    p = Path("harness-project-plan/templates/PROJECT_V2.md")
    assert p.read_bytes() == TEMPLATE.read_bytes()
    sha = run("review", str(p)).split()[-1]
    run("approve", str(p), "--change", sha, "--source", "fixture")
    Path("id.txt").write_text("P01")
    Path("owner.txt").write_text("李明", encoding="utf8")
    Path("receipt.txt").write_text("P01 李明", encoding="utf8")


def test_full(tmp_path, monkeypatch):
    start(tmp_path, monkeypatch)
    run("check", "A", "--action", "missing", rc=2)
    run("submit", "A", "--action", "created")
    assert json.loads(run("next"))["state"] == "submitted"
    Path("id.txt").write_text("wrong")
    run("check", "A", "--action", "changed", rc=2)
    run("submit", "A", "--action", "created")
    run("check", "A", "--action", "mismatch", rc=1)
    Path("id.txt").write_text("P01")
    run("submit", "A", "--action", "fixed")
    run("check", "A", "--action", "ok", "--change", "correct ID")
    for key, who in [("B", "业务"), ("G1", "复核"), ("C", "复核"), ("G2", "接手人")]:
        run("submit", key, "--action", "ready")
        run("confirm", key, "--reviewer", who, "--source", "fixture-" + key, "--action", "ok")
    assert json.loads(run("finish"))["outcome"] == "REVIEW_GOAL"
    run("inbox", "R1", "--action", "new id", "--source", "user-2")
    assert json.loads(run("finish", rc=4))["outcome"] == "REVIEW_INPUT"
    assert json.loads(run("impact", "R1"))["direct"] == ["A","G1","C","G2"]
    run("submit", "A", "--action", "wrong baseline", rc=2)
    assert "passed" in run("log","B")
    assert "重新核对" in run("log","C")


def test_pending(tmp_path, monkeypatch):
    start(tmp_path, monkeypatch)
    run("backlog", "F1", "--source", "user", "--action", "未来网页")
    run("inbox", "R1", "--source", "user", "--action", "新编号")
    assert json.loads(run("next"))["next"] == "B"
    views = Path("harness-project-plan/generated/views")
    for view, name in [("PROJECT","范围边界"), ("PLAN","R1"), ("TODO","集成依赖"), ("BACKLOG","未来网页")]:
        assert name in (views / (view+".md")).read_text(encoding="utf8")
    p = Path("bad.md")
    p.write_text(TEMPLATE.read_text(encoding="utf8").replace("关联 A = R1",""),encoding="utf8")
    run("review",str(p),rc=2)



def test_new_requirement_and_revision(tmp_path, monkeypatch):
    start(tmp_path, monkeypatch)
    run("inbox","R3","--action","新要求","--related","D","--source","u",rc=2)
    run("inbox","R3","--action","新要求","--related","A","--source","u")
    assert json.loads(run("next"))["next"] == "B"
    impact = json.loads(run("impact","R3"))
    assert impact["direct"] == ["A"] and "G2" in impact["downstream"]
    draft = TEMPLATE.read_text(encoding="utf8").replace("demo-v1","demo-v2")
    draft = draft.replace("关联 A = R1","需求 R3 = 新要求\n关联 A = R1,R3")
    draft = draft.replace("关联 G2 = R1,R2","关联 G2 = R1,R2,R3")
    Path("revision.md").write_text(draft, encoding="utf8")
    sha = run("review","revision.md").split()[-1]
    run("approve","revision.md","--change",sha,"--source","fixture revision")
    assert json.loads(run("next"))["pending"] == {}
    assert json.loads(run("trace","A"))["requirements"]["R3"] == "新要求"
    assert "demo-v1" in run("log","@plan")
