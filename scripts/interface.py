"""Machine interface for flow.py. Preserve the original CLI for existing callers."""
import io
import json
import sys
import sqlite3
from contextlib import redirect_stdout, redirect_stderr

# Usage, effect, expected result. Angle brackets are required, square brackets optional.
OPS = {
    "describe": ("[operation]", "read", "发现命令、参数和副作用"),
    "init": ("", "write", "新项目补齐入口，保留已有文件"),
    "doctor": ("[entry]", "read", "环境、缺项与计划版本"),
    "audit": ("", "inspect", "批准基线和差异 issues"),
    "capture": ("<U> --source <来源> --file <路径或-> [--redacted]", "write", "登记用户原话"),
    "lookup": ("<U或R>", "inspect", "原话或需求沿革"),
    "record": ("<L> --input <U> --summary <答复> --work <事实> --verification <验证> [--related ID]... [--file 路径 --source 来源 [--redacted]]", "write", "记工作日志，不改变验收"),
    "search": ("<关键词或ID> [--limit 1..100]", "read", "摘要列表，精确 U 或 L 返回原话"),
    "inbox": ("<R> --action <完整口径> [--input U]... [--source 出处] [--related T]...", "write", "登记需求并重算影响。批准前需 input，批准后至少 input 或 source"),
    "impact": ("<R>", "inspect", "直接任务、下游和校验"),
    "backlog": ("<B> --source <出处> --action <未来事项>", "write", "加入暂缓池"),
    "review": ("<草案路径>", "read", "返回 plan 与 sha256，不批准"),
    "approve": ("<草案路径> --change <sha256> --source <授权出处>", "write", "建立新版本，从头验证"),
    "next": ("[--budget 512..32768]", "refresh", "下一步任务卡"),
    "status": ("", "refresh", "当前阶段、依赖和状态"),
    "trace": ("<T>", "inspect", "任务定义和需求"),
    "begin": ("<T> --action <下一动作>", "write", "开始实施"),
    "split": ("<T> --step <步骤> --step <步骤>...", "write", "拆成有序小步"),
    "step": ("<T> --index <序号> --source <证据文件> --action <结果>", "write", "按序记录一步"),
    "prepare": ("<T> --action <待集成事项>", "write", "准备就绪，等待集成"),
    "submit": ("<T> --action <成果>", "write", "V2 锁定成果指纹，待验"),
    "check": ("<T> --action <核验事项> [--change 修复] [--source 诊断文件]", "execute", "执行批准的命令并记录证据"),
    "confirm": ("<T> --action <结果> --reviewer <验收人> --source <独立证据>", "write", "登记真实人工验收"),
    "block": ("<T> --action <原因及解除条件>", "write", "暂停分支"),
    "unblock": ("<T> --change <解除依据> --action <下一动作>", "write", "恢复执行"),
    "reopen": ("<T> --change <原因> --action <下一动作>", "write", "重开已通过项及受影响项"),
    "recheck": ("<R> --change <原因> --action <下一动作>", "write", "重开需求关联任务"),
    "log": ("[ID]", "inspect", "计划事件数组，按时间正序"),
    "lessons": ("[T]", "inspect", "修复后复验通过的经验"),
    "sync": ("", "refresh", "按 SQLite 刷新快照，保留人工修改"),
    "finish": ("[--budget 512..32768]", "refresh", "任务卡与退出码"),
    "retire": ("<drafts/文件.md> --source <出处> --action <原因>", "write", "归档草案，返回归档键"),
    "restore": ("<archive/年/月/日/编号>", "write", "校验后恢复到 restored，不批准"),
}


def describe(key):
    if key and key not in OPS:
        raise ValueError("unknown operation")
    return {k: dict(usage=k + (" " + u if u else ""), effect=e, purpose=p)
            for k, (u, e, p) in OPS.items() if not key or k == key}


def run(main):
    op = sys.argv[1] if len(sys.argv) > 1 else None
    stdout, stderr = io.StringIO(), io.StringIO()
    reply = dict(protocol="hpp/1", op=op, data=None, error=None)
    try:
        with redirect_stdout(stdout), redirect_stderr(stderr):
            try:
                code = main() or 0
            except SystemExit as exc:
                raise ValueError(stderr.getvalue().strip() or "invalid command") from exc
        raw = stdout.getvalue().strip()
        if op == "review":
            plan, sha = raw.rsplit(" ", 1)
            data = dict(plan=json.loads(plan), sha256=sha)
        elif op == "log":
            data = [json.loads(line) for line in raw.split("\n") if line]
        elif op in ("init","retire","restore") or raw.startswith("legacy:"):
            data = raw
        elif op in ("begin","submit","prepare","block","unblock","check","confirm"):
            event, current = raw.split("\n", 1)
            data = dict(event=json.loads(event), current=json.loads(current))
            data["event"]["evidence"] = json.loads(data["event"]["evidence"])
        else:
            data = json.loads(raw) if raw else None
        reply.update(data=data, warning=stderr.getvalue().strip() or None)
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error) as exc:
        code = 2
        reply.update(error=str(exc), warning=None)
    print(json.dumps(dict(reply, code=code), ensure_ascii=False))
    return code
