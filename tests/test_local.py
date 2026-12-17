import json
from pathlib import Path

from test_flow import approve, check, run, status, task

HOME = Path("harness-project-plan")


def test_doctor(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    run("init")
    Path("sample.py").write_text("import json\nraise RuntimeError('must never run')", encoding="utf8")
    (HOME / "environment.json").write_text(json.dumps(
        dict(entry="sample.py", files=["missing.cfg"], modules=["nonexistent_harness_test_123"])))
    report = json.loads(run("doctor", rc=1))
    assert report["missing"] == ["missing.cfg", "module:nonexistent_harness_test_123"]
    assert "json" in report["modules"]
    assert not (HOME / "state/flow.db").exists()


def test_steps(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    approve(dict(version="v1", stages=[dict(goal="demo", tasks=[task("A"), task("B", "A")], gate=task("X"))]))
    run("split", "B", "--step", "read", "--step", "test", rc=2)
    run("split", "A", "--step", "read", "--step", "test")
    card = json.loads(run("next"))
    assert card["action"] == "read" and card["step_progress"] == [0, 2]
    Path("A").write_text("ok")
    check("A", 2)
    args = ["--source", "A", "--action", "verified"]
    run("step", "A", "--index", "1", *args)
    run("step", "A", "--index", "1", *args, rc=2)
    assert json.loads(run("next"))["action"] == "test"
    run("step", "A", "--index", "2", *args)
    assert status()["ready"] == ["A"]
    check("A")
    assert status()["ready"] == ["B"]
    run("reopen", "A", "--action", "review", "--change", "new data")
    assert "step_progress" not in json.loads(run("next"))


def test_loop_and_history(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    approve(dict(version="v1", stages=[dict(goal="demo", tasks=[dict(task("A"), watch=["A"])], gate=task("X"))]))
    Path("A").write_text("bad")
    check("A", 1)
    check("A", 1, "--change", "investigated input")
    assert "loop_warning" in json.loads(run("next"))
    run("begin", "A", "--action", "retry")
    check("A", 2, "--change", "same error")
    Path("diag").write_text("observed failure")
    check("A", 1, "--change", "diagnosis", "--source", "diag")
    check("A", 2, "--change", "renamed diagnosis", "--source", "diag")
    assert json.loads(run("lessons")) == []
    Path("A").write_text("ok")
    check("A", 0, "--change", "fixed input")
    assert json.loads(run("lessons", "A"))[0]["change"] == "fixed input"
    assert (HOME / "generated/views/LESSONS.md").is_file()
    Path("A").write_text("changed")
    assert json.loads(run("next"))["previous_fix"]["change"] == "fixed input"


def test_yield_to_independent_branch(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    approve(dict(version="v1", stages=[dict(goal="demo", tasks=[task("A"), task("D")], gate=task("X"))]))
    check("A", 1)
    assert status()["next"] == "A"
    check("A", 1, "--change", "inspected missing input")
    assert json.loads(run("next"))["next"] == "D"
    Path("D").write_text("ok")
    check("D")
    assert json.loads(run("finish", rc=3))["next"] == "A"
