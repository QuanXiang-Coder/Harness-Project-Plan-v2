import json
import subprocess
import sys
from pathlib import Path

from test_flow import run

ROOT = Path(__file__).resolve().parents[1]


def test_contract(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ops = json.loads(run("--json", "describe"))["data"]
    assert len(ops) >= 30 and ops["check"]["effect"] == "execute"
    for argv in [("unknown",), ("describe", "bad"), ("capture","U2"), ("next",)]:
        r = json.loads(run("--json", *argv, rc=2))
        assert r["code"] == 2 and r["error"]
    run("--json","init")
    home = Path("harness-project-plan")
    for name in ("guide","protocol","example"):
        assert (home / "docs" / (name + ".md")).is_file()
    assert not (home / "state/flow.db").exists()


def test_tutorial(tmp_path):
    out = subprocess.check_output([sys.executable,"-X","utf8",str(ROOT/"scripts/demo.py")],
                                  cwd=tmp_path, encoding="utf8")
    assert "PASS" in out and not list(tmp_path.iterdir())
