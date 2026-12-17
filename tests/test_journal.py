import json
import sqlite3
from pathlib import Path

from test_flow import run
from test_planning import start

HOME = Path("harness-project-plan")


def test_empty_and_history(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    run("init")
    assert {p.stem for p in HOME.glob("*.md")} == set("README PLAN HARNESS WORK_LIST LOG MEMO".split())
    db = HOME / "state/flow.db"
    run("sync")
    assert json.loads(run("search", "hello")) == [] and not db.exists()
    body = "  轻量化\r\n保留我的原话。  "
    Path("message").write_bytes(body.encode())
    args = ("record","L01","--input","U01","--source","turn1","--file","message",
            "--work","仅讨论","--verification","未运行","--related","R1","--summary","保留日志")
    run(*args)
    run(*args)
    run(*args[:-1], "改写", rc=2)
    run("init")
    assert json.loads(run("search","轻量化"))[0]["original"] is None
    assert json.loads(run("search","L01"))[0]["original"] == body
    assert json.loads(run("search","R1"))[0]["refs"] == ["R1"]
    assert "保留我的原话" not in (HOME / "LOG.md").read_text(encoding="utf8")
    with sqlite3.connect(db) as c:
        assert c.execute("select count(*) from journal").fetchone()[0] == 1
        assert c.execute("select count(*) from log").fetchone()[0] == 0
    (HOME / "LOG.md").write_text("mine")
    assert "LOG" in run("sync")
    assert (HOME / "LOG.md").read_text() == "mine"


def test_record_cannot_finish(tmp_path, monkeypatch):
    start(tmp_path, monkeypatch)
    run("capture","U01","--file","id.txt","--source","test")
    assert json.loads(run("search","U01"))[0]["original"] == "P01"
    run("record","L01","--input","U01","--summary","ok","--work","A","--verification","passed")
    assert json.loads(run("next"))["next"] == "A"
    run("submit","A","--action","file")
    run("check","A","--action","verified")
    assert "[通过] A" in (HOME / "WORK_LIST.md").read_text(encoding="utf8")
    assert "G1" in (HOME / "PLAN.md").read_text(encoding="utf8")
    assert "L01" in (HOME / "LOG.md").read_text(encoding="utf8")
