import json
from pathlib import Path

from test_flow import run, check, status
HERE = Path(__file__).resolve().parents[1] / "scripts"


def test_bad_rows(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    original = (HERE.parent / "templates/FLOW_PLAN.md").read_text(encoding="utf8")
    for before, after in [
        ("| D |", " D |"),
        ("| D |", "| A |"),
        ("| A,D |", "| A,Q |"),
        ("| X | 整块", "| X | 任务"),
        ("| fields.txt |", "| ../outside.txt |"),
    ]:
        Path("bad.md").write_text(original.replace(before, after), encoding="utf8")
        run("review", "bad.md", rc=2)
    assert not Path(".harness").exists()


def test_end_to_end(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    run("init")
    home = Path("harness-project-plan")
    assert (home / "scripts/flow.py").is_file()
    plan = home / "drafts/demo.md"
    plan.write_bytes((HERE.parent / "templates/FLOW_PLAN.md").read_bytes())
    sha = run("review", str(plan)).split()[-1]
    run("approve", str(plan), "--change", sha, "--source", "demo")
    assert not plan.exists() and (home / "archive/INDEX.md").exists()
    assert json.loads(run("next"))["next"] == "A"
    assert json.loads(run("finish", rc=3))["decision"] == "CONTINUE"
    root = Path("harness-project-plan/generated/views")
    work = root / "WORK_LIST.md"
    work.write_text(work.read_text(encoding="utf8").replace("todo", "passed"), encoding="utf8")
    assert status()["ready"] == ["A", "D"]
    assert "passed" not in work.read_text(encoding="utf8")
    run("inbox", "R1", "--action", "pending", "--source", "customer")
    assert "R1" in (root / "INBOX.md").read_text(encoding="utf8")
    for key in ("A", "D"):
        run("block", key, "--action", "missing files")
    assert json.loads(run("finish", rc=4))["decision"] == "BLOCKED"
    for key in ("A", "D"):
        run("unblock", key, "--change", "available", "--action", "write")
    check("A", 2)
    Path("fields.txt").write_bytes(b"id,name")
    Path("encoding.txt").write_bytes(b"utf-8")
    check("D")
    check("A")
    Path("out.csv").write_bytes(b"id,name,extra")
    check("I", 1)
    assert not plan.exists() and (home / "archive/INDEX.md").exists()
    assert json.loads(run("next"))["last_failure"]["exit"] == 1
    Path("out.csv").write_bytes(b"id,name")
    check("I", 0, "--change", "removed extra")
    check("X")
    assert len(list((home / "generated/reports").rglob("*.md"))) == 5
    assert json.loads(run("finish"))["decision"] == "COMPLETE"
    Path("fields.txt").write_bytes(b"name,id")
    assert json.loads(run("finish", rc=3))["next"] == "A"
    assert status()["ready"] == ["A"]
    assert "| D | passed" in work.read_text(encoding="utf8")
    assert "| X | todo" in work.read_text(encoding="utf8")
    assert "| I | todo" in work.read_text(encoding="utf8")
    assert "CONTINUE" in (root / "NEXT.md").read_text(encoding="utf8")
