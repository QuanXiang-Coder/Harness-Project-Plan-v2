import json
from pathlib import Path

from test_flow import run
from test_planning import TEMPLATE


def test_intake(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    body = "  请保留 P01。\r\n  负责人李明。\n"
    Path("u.txt").write_bytes(body.encode("utf8"))
    args = ("capture", "U01", "--source", "session 1", "--file", "u.txt")
    run(*args)
    run(*args)
    run("inbox", "R1", "--action", "编号为 P01", "--input", "U01")
    run("inbox", "R2", "--action", "负责人为李明", "--input", "U01")
    data = json.loads(run("lookup", "U01"))
    assert data["original"]["body"] == body
    assert [r["id"] for r in data["history"]] == ["R1","R2"]
    assert json.loads(run("audit"))["version"] is None
    Path("u.txt").write_bytes("更正为 P02".encode())
    run(*args, rc=2)
    sha = run("review", str(TEMPLATE)).split()[-1]
    run("approve", str(TEMPLATE), "--source", "test", "--change", sha)
    assert json.loads(run("next"))["input_ids"]["R1"] == ["U01"]
    run("inbox", "R1", "--action", "wrong", "--input", "U9", rc=2)
    run("capture","U02","--source","session 2","--file","u.txt","--redacted")
    run("inbox","R1","--action","编号为 P02","--input","U01","--input","U02")
    r = json.loads(run("lookup","R1"))
    assert r["approved"] == "编号为 P01"
    assert len(r["history"]) == 2 and r["history"][-1]["provenance"]["inputs"] == ["U01","U02"]
    assert json.loads(run("lookup","U02"))["original"]["redacted"]
    assert json.loads(run("next"))["next"] == "B"
    d = Path("harness-project-plan/generated/views/REQUIREMENTS.md").read_text(encoding="utf8")
    assert "U01, U02" in d and "P01" in d and "P02" in d and "请保留" not in d

