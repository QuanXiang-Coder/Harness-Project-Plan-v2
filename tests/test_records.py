from pathlib import Path
import json

from test_flow import approve, run, task

HOME = Path("harness-project-plan")


def baseline(version):
    approve(dict(version=version, stages=[dict(goal="demo", tasks=[task("A")], gate=task("X"))]))


def test_revisions(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    baseline("v1")
    run("inbox", "R1", "--source", "message-1", "--action", "old requirement")
    run("inbox", "R2", "--source", "message-2", "--action", "independent")
    run("inbox", "R1", "--source", "message-3", "--action", "revised requirement")
    baseline("v2")
    run("next")
    run("next")
    assert not Path(".harness").exists()
    assert len(list((HOME / "current/requests").glob("*.md"))) == 2
    view = (HOME / "generated/views/INBOX.md").read_text(encoding="utf8")
    assert "old requirement" not in view and "independent" in view
    assert "old requirement" in run("log", "R1")
    archives = list((HOME / "archive").glob("*/*/*/*/record.json"))
    assert len(archives) == 2
    for manifest in archives:
        info = json.loads(manifest.read_bytes())
        assert info["archived"].endswith("+08:00")
        folder = manifest.parent
        md = (folder / "记录.md").read_text(encoding="utf8")
        assert all(info[k] in md for k in ("original", "source", "archived", "reason"))
        key = folder.relative_to(HOME).as_posix()
        run("restore", key)
        assert (HOME / "restored" / (folder.name + ".md")).read_bytes() == (folder / "original.md").read_bytes()
        run("restore", key, rc=2)


def test_retire(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    run("init")
    draft = HOME / "drafts/old.md"
    draft.write_bytes(b"  data  \r\n")
    args = ["--source", "user", "--action", "rejected"]
    for path in ("../other.md", "current/PLAN.md", "drafts/../old.md"):
        run("retire", path, *args, rc=2)
    key = run("retire", "drafts/old.md", *args).splitlines()[0]
    assert not draft.exists()
    old = HOME / key / "original.md"
    assert old.read_bytes() == b"  data  \r\n"
    old.write_bytes(b"modified")
    run("restore", key, rc=2)


def test_local_edits(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    baseline("v1")
    path = HOME / "current/PLAN.md"
    path.write_bytes(path.read_bytes() + b"draft")
    run("next", rc=2)
    assert path.read_bytes().endswith(b"draft")
    assert not list((HOME / "archive").rglob("record.json"))

