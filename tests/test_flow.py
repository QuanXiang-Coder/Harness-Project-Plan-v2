import json
from pathlib import Path
import subprocess
import sys


HERE = Path(__file__).resolve().parents[1] / "scripts"


def run(*args, rc=0):
    result = subprocess.run([sys.executable, "-X", "utf8", str(HERE / "flow.py"), *args],
                            capture_output=True, encoding="utf8")
    assert result.returncode == rc, result.stderr + result.stdout
    return result.stdout


def status():
    return json.loads(run("status"))


def task(key, *deps):
    return dict(id=key, start=deps, accept="verify " + key,
                cmd=[sys.executable, "-c", f"from pathlib import Path; assert Path('{key}').read_text() == 'ok'"])


def approve(plan):
    Path("plan.json").write_text(json.dumps(plan))
    sha = run("review", "plan.json").split()[-1]
    run("approve", "plan.json", "--change", sha, "--source", "approval-1")


def check(key, rc=0, *args):
    run("check", key, "--action", "inspect " + key, *args, rc=rc)


def test_flow(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert "legacy" in run("status") and not Path(".harness").exists()
    plan = dict(version="v1", stages=[
        dict(goal="export", tasks=[task("A"), task("B", "A"), task("C", "B"), task("D"),
                                   task("I", "D", "C")], gate=task("X")),
        dict(goal="review", tasks=[dict(id="M", reviewer="Lee", accept="layout")], gate=task("Y"))])
    approve(plan)
    run("inbox", "Q", "--source", "request", "--action", "pending")
    assert "pending" in run("log", "Q")
    assert status()["ready"] == ["A", "D"]
    run("block", "A", "--action", "missing data")
    assert status()["ready"] == ["D"]
    Path("D").write_text("ok")
    check("D")
    assert status()["ready"] == [] and not status()["complete"]
    run("unblock", "A", "--change", "data arrived", "--action", "read")
    for key in "ABC":
        assert status()["next"] == key
        Path(key).write_text("ok")
        check(key)
    for key in "IX":
        check(key, 1)
        current = status()
        assert current["next"] == key and current["items"][key]["action"] == "inspect " + key
        assert json.loads(current["items"][key]["evidence"])["exit"] == 1
        run("begin", "M", "--action", "early", rc=2)
        check(key, 2)
        Path(key).write_text("ok")
        check(key, 0, "--change", "fixed file")
    assert status()["next"] == "M"
    for source in ("approval-1", "review-2"):
        run("confirm", "M", "--reviewer", "Lee", "--source", source, "--action", "layout",
            rc=2 if source == "approval-1" else 0)
    Path("Y").write_text("ok")
    check("Y")
    assert status()["complete"]
    run("reopen", "B", "--change", "regression", "--action", "inspect")
    assert status()["ready"] == ["B"]
    plan["version"] = "v2"
    approve(plan)
    assert status()["ready"] == ["A", "D"]
    assert "pending" in run("log", "Q")


def test_review(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    plan = dict(version="v1", stages=[dict(goal="g", tasks=[task("A", "A")], gate=task("G"))])
    p = Path("p.json")
    p.write_text(json.dumps(plan))
    run("review", "p.json", rc=2)
    plan["stages"][0]["tasks"] = [dict(task("A"), integrate=["D"]), task("D")]
    p.write_text(json.dumps(plan))
    sha = run("review", "p.json").split()[-1]
    plan["scope"] = "revised"
    p.write_text(json.dumps(plan))
    run("approve", "p.json", "--change", sha, "--source", "old", rc=2)
    approve(plan)
    assert status()["ready"] == ["A", "D"]
    check("A", 2)
    run("prepare", "A", "--action", "integrate")
    assert status()["ready"] == ["D"]
