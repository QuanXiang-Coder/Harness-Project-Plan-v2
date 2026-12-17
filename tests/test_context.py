import json
from pathlib import Path
import subprocess
import sys

from test_flow import approve, run, task, check, status
HERE = Path(__file__).resolve().parents[1] / "scripts"

HOME = Path("harness-project-plan")


def project():
    plan = dict(version="v1", requirements={"R1": "original", "R2": "other"},
                stages=[dict(goal="demo", tasks=[dict(task("A"), refs=["R1"]),
                                                 dict(task("D"), refs=["R2"]), task("I", "A", "D")],
                             gate=task("X"))])
    approve(plan)
    return plan


def test_impact(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    project()
    for k in "ADIX":
        Path(k).write_text("ok")
        check(k)
    run("inbox", "R1", "--source", "change-1", "--action", "proposed")
    assert status()["complete"]
    result = json.loads(run("impact", "R1"))
    assert result["direct"] == ["A"] and result["downstream"] == ["I", "X"]
    assert result["differs"]
    assert json.loads(run("trace", "A"))["requirements"] == {"R1": "original"}
    run("recheck", "R1", "--change", "review", "--action", "inspect")
    assert status()["ready"] == ["A"]
    card = json.loads(run("next"))
    assert card["review_differences"] == ["R1"] and "proposed" not in str(card)
    for key in "AIX":
        check(key)
    assert json.loads(run("finish"))["decision"] == "COMPLETE"


def test_audit_and_budget(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    project()
    run("begin", "A", "--action", "长文本" * 700)
    raw = run("next", "--budget", "512")
    assert len(raw.splitlines()[0]) <= 512 and json.loads(raw)["truncated"]
    run("next", "--budget", "120", rc=2)
    for name in ["drafts/copy.md", "current/stray.md", "decisions/MEMO.md"]:
        (HOME / name).write_text("需求 R1 = conflicting\n[link](missing.md)", encoding="utf8")
    findings = json.loads(run("audit"))["issues"]
    assert {"DUPLICATE", "ORPHAN", "CONFLICT_CANDIDATE", "BROKEN_LINK"} <= {x[0] for x in findings}
    assert (HOME / "current/stray.md").exists()


def test_new_project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    run("init")
    assert all((HOME / f).is_file() for f in ["README.md", "docs/flow.md", "scripts/context_map.py"])
    template = HOME / "templates/FLOW_PLAN.md"
    out = subprocess.check_output([sys.executable, "-X", "utf8", str(HOME / "scripts/flow.py"),
                                   "review", str(template)], encoding="utf8")
    assert '"refs"' in out
    def local(*args):
        return subprocess.check_output(
            [sys.executable, "-X", "utf8", str(HOME / "scripts/flow.py"), *args],
            encoding="utf8")

    draft = HOME / "drafts/demo.md"
    draft.write_bytes(template.read_bytes())
    local("approve", str(draft), "--change", out.split()[-1], "--source", "isolated fixture")
    assert json.loads(local("next"))["next"] == "A"
    for key, file, content in [("A", "fields.txt", b"id,name"), ("D", "encoding.txt", b"utf-8"),
                               ("I", "out.csv", b"id,name")]:
        local("begin", key, "--action", "create fixture")
        Path(file).write_bytes(content)
        local("check", key, "--action", "inspect fixture")
    assert json.loads(local("next"))["next"] == "X"
    local("check", "X", "--action", "parse CSV")
    assert json.loads(local("finish"))["decision"] == "COMPLETE"
    assert json.loads(local("audit"))["count"] == 0
    template.write_text(template.read_text(encoding="utf8").replace("关联 A = R-FIELDS", "关联 A = missing"), encoding="utf8")
    run("review", str(template), rc=2)

