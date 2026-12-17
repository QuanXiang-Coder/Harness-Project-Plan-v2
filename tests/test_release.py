from pathlib import Path
from test_flow import run


def test_project_attribution(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    run("init")
    home = Path("harness-project-plan")
    assert "QuanXiang-Coder" in (home / "README.md").read_text(encoding="utf8")
    for name in ("LICENSE", "NOTICE"):
        assert (home / name).read_bytes() == (Path(__file__).resolve().parents[1] / name).read_bytes()
    assert not (home / "state/flow.db").exists()
