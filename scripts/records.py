"""Maintain current documents and a recoverable, date-partitioned recycle bin."""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import uuid

HOME = Path("harness-project-plan")
LEGACY = Path(".harness")
ZONE = dt.timezone(dt.timedelta(hours=8))
MARK = "<!-- harness-record-v1 "


def within(path, root):
    """Equivalent to Path.is_relative_to on already resolved paths, including Python 3.8."""
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def safe(root, path):
    if root.absolute().resolve() != root.absolute() or path.absolute().resolve() != path.absolute():
        raise ValueError(f"linked path denied: {path}")
    if not within(path.absolute().resolve(), root.absolute().resolve()):
        raise ValueError(f"outside plan: {path}")
    return path


def init():
    for name in ("current/requests", "drafts", "decisions", "generated/views",
                 "generated/reports", "state", "archive", "restored"):
        safe(HOME, HOME / name).mkdir(parents=True, exist_ok=True)


def localize():
    scripts = safe(HOME, HOME / "scripts")
    scripts.mkdir(exist_ok=True)
    for name in ("flow.py", "records.py", "workbook.py", "context_map.py", "local_ops.py", "planning.py", "intake.py", "journal.py", "interface.py"):
        target = safe(HOME, scripts / name)
        if not target.exists():
            shutil.copyfile(Path(__file__).parent / name, target)


    base = Path(__file__).absolute().resolve().parents[1]
    for local, installed in (("README.md", "templates/README.md"),
                             ("LICENSE", "LICENSE"), ("NOTICE", "NOTICE"),
                             ("HARNESS.md", "templates/HARNESS.md"),
                             ("MEMO.md", "templates/MEMO.md"),
                             ("templates/PROJECT_V2.md", "assets/templates/PROJECT_V2.md"),
                             ("docs/guide.md", "references/guide.md"),
                             ("docs/database.md", "references/database.md"),
                             ("docs/protocol.md", "references/protocol.md"),
                             ("docs/example.md", "references/example.md"),
                             ("docs/v2.md", "references/v2.md"),
                             ("docs/flow.md", "references/flow.md"),
                             ("templates/FLOW_PLAN.md", "assets/templates/FLOW_PLAN.md")):
        source = base / installed if (base / installed).is_file() else base / local
        dest = safe(HOME, HOME / local)
        if not dest.exists() and source.is_file():
            dest.parent.mkdir(exist_ok=True)
            shutil.copyfile(source, dest)


def request_path(key):
    name = re.sub(r"[^\w-]", "_", key)[:40] + "-" + sha(key.encode())[:12]
    return HOME / "current/requests" / ("REQ-" + name + ".md")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def write(path, data):
    safe(HOME, path)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temp.write(data)
    os.replace(temp.name, path)


def recycle(path, source, reason, replacement):
    safe(HOME, path)
    content = path.read_bytes()
    now = dt.datetime.now(ZONE)
    folder = safe(HOME, HOME / "archive" / now.strftime("%Y/%m/%d") / uuid.uuid4().hex)
    folder.mkdir(parents=True)
    info = dict(original=path.relative_to(HOME).as_posix(), source=source,
                archived=now.isoformat(timespec="seconds"), reason=reason,
                replacement=replacement, sha256=sha(content))
    record = (f"# 归档记录\n\n- 原路径：{info['original']}\n- 来源：{source}\n"
              f"- 归档时间：{info['archived']}\n- 原因：{reason}\n"
              f"- 替代版本：{replacement}\n- SHA-256：{info['sha256']}\n")
    write(folder / "record.json", json.dumps(info, ensure_ascii=False).encode())
    write(folder / "记录.md", record.encode())
    path.rename(folder / "original.md")
    index = safe(HOME, HOME / "archive/INDEX.md")
    with index.open("a", encoding="utf-8") as stream:
        rel = folder.relative_to(HOME / "archive").as_posix()
        stream.write(f"- {info['archived']} [{info['original']}]({rel}/记录.md) · {reason} · {source}\n")
    return folder.relative_to(HOME).as_posix()


def restore(key):
    if not key or not re.fullmatch(r"archive/\d{4}/\d{2}/\d{2}/[a-f0-9]{32}", key):
        raise ValueError("expected archive/YYYY/MM/DD/id")
    folder = HOME / key
    info = json.loads(safe(HOME, folder / "record.json").read_bytes())
    data = safe(HOME, folder / "original.md").read_bytes()
    if sha(data) != info["sha256"]:
        raise ValueError("archive checksum mismatch")
    target = safe(HOME, HOME / "restored" / (folder.name + ".md"))
    with target.open("xb") as stream:
        stream.write(data)
    return target


def retire(key, source, reason):
    if not all(isinstance(v, str) and v.split() for v in (key, source, reason)):
        raise ValueError("need draft path, source and reason")
    path = HOME / key
    if ".." in Path(key).parts or path.parent != HOME / "drafts" or path.suffix.lower() != ".md":
        raise ValueError("only drafts/name.md can be retired manually")
    return recycle(path, source, reason, "无，草案已撤回")


def publish(path, body, source, revision, reason):
    data = body.encode("utf-8")
    header = dict(source=source, revision=revision, digest=sha(data))
    raw = (MARK + json.dumps(header, ensure_ascii=True) + " -->\n").encode() + data
    safe(HOME, path)
    if path.exists():
        old = path.read_bytes()
        if old == raw:
            return
        head, _, previous = old.partition(b"\n")
        line = head.decode("utf-8")
        if not line.startswith(MARK) or not line.endswith(" -->"):
            raise ValueError(f"unmanaged file: {path}")
        meta = json.loads(line[len(MARK):-4])
        if sha(previous) != meta["digest"]:
            raise ValueError(f"local changes preserved; move edits to drafts: {path}")
        recycle(path, meta["source"], reason, revision)
    write(path, raw)


def report(row):
    stamp = dt.datetime.fromisoformat(row["stamp"]).astimezone(ZONE)
    folder = safe(HOME, HOME / "generated/reports" / stamp.strftime("%Y/%m/%d"))
    folder.mkdir(parents=True, exist_ok=True)
    name = stamp.strftime("%H%M%S-%f") + "-" + row["id"] + ".md"
    path = safe(HOME, folder / name)
    evidence = json.loads(row["evidence"])
    summary = (f"# {row['id']} · {row['state']}\n\n版本：{row['version']}\n\n"
               f"时间：{stamp.isoformat()}\n\n退出码：{evidence.get('exit', '人工或未启动')}\n\n"
               f"输出摘要：{evidence.get('sha256', '见验收记录')}\n")
    if not path.exists():
        write(path, summary.encode())


def refresh(rows):
    init()
    approved = next(r for r in reversed(rows) if r["state"] == "approved")
    plan = json.loads(approved["evidence"])
    body = plan.get("markdown") or "# 当前计划\n\n    " + json.dumps(plan, ensure_ascii=False)
    publish(HOME / "current/PLAN.md", body, approved["action"], plan["version"],
            "新版计划获批，替换上一批准版本")
    latest = {}
    for row in rows:
        if row["state"] == "inbox":
            latest[row["id"]] = row
    for key, row in latest.items():
        path = request_path(key)
        source = json.loads(row["evidence"])
        body = f"# {key}\n\n{row['action']}\n\n来源：{source}\n记录时间：{row['stamp']}\n"
        publish(path, body, source, key + " @ " + row["stamp"], "同一需求 ID 的新版记录替换旧记录")

