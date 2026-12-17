from pathlib import Path
import sqlite3

from test_flow import run

ROOT = Path(__file__).resolve().parents[1]


def schema(db):
    return {name: (db.execute("pragma table_info("+name+")").fetchall(),
                   db.execute("pragma foreign_key_list("+name+")").fetchall())
            for name, in db.execute("select name from sqlite_master where type='table'")}


def test_distribution_schema(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    template = (ROOT / "database/empty.db").as_uri() + "?mode=ro"
    with sqlite3.connect(template, uri=True) as db:
        expected = schema(db)
        assert set(expected) == {"log", "user_inputs", "journal"}
        assert db.execute("pragma integrity_check").fetchone() == ("ok",)
        assert all(db.execute("select count(*) from "+name).fetchone() == (0,) for name in expected)
    with sqlite3.connect(":memory:") as db:
        db.executescript((ROOT / "database/schema.sql").read_text(encoding="utf8"))
        assert schema(db) == expected
    run("init")
    home = Path("harness-project-plan")
    live = home / "state/flow.db"
    assert not live.exists() and (home / "docs/database.md").is_file()
    Path("input.txt").write_text("只写本项目", encoding="utf8")
    run("capture", "U1", "--source", "test", "--file", "input.txt")
    with sqlite3.connect(live) as db:
        assert schema(db) == expected
        assert db.execute("select body from user_inputs").fetchall() == [("只写本项目",)]
        assert not db.execute("pragma foreign_key_check").fetchall()
