"""Opt-in command hooks for local Claude Code and Codex. No model calls."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import shlex
import sys
import uuid

sys.dont_write_bytecode = True
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from core import db as store
from core.common import Reject, canonical, path_in, sha, text

CLI = Path(__file__).resolve().parents[1] / "core/hpp.py"


def invoke(root, args, body=None):
    proc = subprocess.run([sys.executable,"-X","utf8",str(CLI),*args,"--project-root",str(root)],
        input=None if body is None else body.encode("utf8"), capture_output=True, timeout=30)
    value=json.loads(proc.stdout.decode("utf8"))
    if value.get("protocol") != "hpp/2" or value.get("code") != proc.returncode:
        raise Reject("unexpected HPP response")
    return value


def last_input(root, prefix, host_turn=None):
    connection=store.connect(root/".hpp/state.db",readonly=True)
    try:
        return store.one(connection,"SELECT i.input_id,r.turn_id FROM inputs i JOIN runs r ON r.run_id=i.capture_run "
            "WHERE substr(i.source_ref,1,?)=?" + (" AND r.turn_id=?" if host_turn else "")+
            " ORDER BY i.rowid DESC LIMIT 1", (len(prefix),prefix,*([host_turn] if host_turn else [])))
    finally:
        connection.close()


def process(host, payload, project_root=None):
    if not isinstance(payload,dict) or not text(payload.get("cwd")) or not text(payload.get("session_id")):
        raise Reject("hook needs cwd and session_id")
    root=Path(project_root or payload["cwd"]).absolute().resolve()
    event=payload.get("hook_event_name")
    if event not in ("UserPromptSubmit","Stop"):
        return 0,{},""
    db_path=path_in(root,".hpp/state.db",True)
    if not db_path.is_file():
        return 0, {"systemMessage":"HPP 尚未启用；先显式初始化业务项目。"}, ""
    prefix="hpp-hook/"+host+"/"+sha(payload["session_id"])+"/"
    raw_turn=payload.get("turn_id")
    if raw_turn is not None and not text(raw_turn):
        raise Reject("invalid turn_id")
    host_turn=prefix+raw_turn if raw_turn else None
    if event=="UserPromptSubmit":
        if not text(payload.get("prompt")):
            raise Reject("prompt text missing")
        # Codex supplies a stable turn_id. Claude callbacks without one get a new turn.
        # Repeated human messages remain distinct. No unstable transcript parsing.
        turn=host_turn or prefix+uuid.uuid4().hex
        uid="UH"+sha(turn)
        value=invoke(root,["input","--file","-","--source",prefix+"prompt/"+sha(turn),"--id",uid,
                           "--capture-only","--turn-id",turn,"--request-id","hook-capture-"+sha(turn)],payload["prompt"])
        if value["code"] not in (0,5):
            return 2,{},"HPP 未能登记本轮原话，请检查项目记录后重试。"+str(value.get("error",value.get("errors")))
        info=canonical(dict(hpp_turn_id=turn,input_ref=uid,recorded=True,
            input_status="captured",next="根据用户意图处置输入；收尾检查只针对本轮，不要求项目完成。"))
        return 0,{"hookSpecificOutput":{"hookEventName":"UserPromptSubmit","additionalContext":info}},""
    current=last_input(root,prefix,host_turn)
    if not current:
        return 0,{"systemMessage":"HPP 未找到本轮捕获记录，本次无法证明原话完整性。"},""
    turn,uid=current["turn_id"],current["input_id"]
    # No inference of completion from prose. Only the current turn's persisted machine events matter.
    report=invoke(root,["review","--turn-end","--turn-id",turn])
    allowed=report.get("data",{}).get("turn_end",{}).get("allowed",False)
    if not allowed:
        if payload.get("stop_hook_active"):
            return 0,{"systemMessage":"HPP 本轮仍有悬挂记录；已限制重复 Stop，需核实并显式恢复。"},""
        if report.get("error_type")=="read_unavailable":
            return 0,{"systemMessage":"HPP 活跃 WAL 暂不可只读检查，请待写入完成后复核收尾。"},""
        return 2,{},"HPP 本轮尚未安全收尾。请核查该 turn_id 的未完成写操作，保存断点；无需完成整个项目。"
    message=payload.get("last_assistant_message")
    warning=None
    if text(message):
        connection=store.connect(db_path,readonly=True)
        try:
            observed=store.rows(connection,"SELECT event_id,event_type FROM events WHERE turn_id=? "
                 "AND event_type NOT IN('operation_started','operation_completed','turn_summary') ORDER BY event_id",(turn,))
        finally:
            connection.close()
        # This is a labelled excerpt, never an invented summary or an acceptance claim.
        data=canonical(dict(actions_and_checks=[dict(source="persisted_events",event_ids=[r["event_id"] for r in observed],
                                               reply_source="host_message_excerpt")]))
        r=invoke(root,["input","--reply-summary",message[:400],"--input-ref",uid,"--file","-","--turn-id",turn,
                    "--request-id","hook-summary-"+sha(dict(turn=turn,message=message[:400]))],data)
        if r["code"] not in (0,5):
            warning="HPP 已允许本轮结束，但答复摘要补录失败，请回查日志。"
    return 0, {"systemMessage":warning} if warning else {}, ""


def configuration(host, python=None):
    # Static commands only. User prompts are passed as bytes through stdin by the host.
    interpreter=str(python or sys.executable)
    script=str(Path(__file__).resolve())
    command=shlex.join([interpreter,script,"--host",host]) if hasattr(shlex,"join") else " ".join(shlex.quote(x) for x in [interpreter,script,"--host",host])
    # PowerShell uses single-quoted literal arguments; embedded apostrophes are doubled.
    windows="powershell.exe -NoProfile -NonInteractive -Command \"& '"+interpreter.replace("'","''")+"' '"+script.replace("'","''")+"' --host "+host+"\""
    return {"hooks":{event:[{"hooks":[{"type":"command","command":windows if os.name=="nt" else command,"timeout":30}]}]
                     for event in ("UserPromptSubmit","Stop")}}


def main():
    sys.stdout.reconfigure(encoding="utf8")
    sys.stderr.reconfigure(encoding="utf8")
    parser=argparse.ArgumentParser()
    parser.add_argument("--host",choices=("claude","codex"),required=True)
    parser.add_argument("--project-root")
    parser.add_argument("--print-config",action="store_true")
    args=parser.parse_args()
    if args.print_config:
        print(canonical(configuration(args.host)))
        return 0
    payload=None
    try:
        payload=json.loads(sys.stdin.buffer.read().decode("utf8"))
        code,value,error=process(args.host,payload,args.project_root)
        if value:
            print(canonical(value))
        if error:
            print(error,file=sys.stderr)
        return code
    except (Reject,ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError) as exc:
        # Block a prompt that was not saved; never force endless Stop retries on I/O failures.
        if isinstance(payload,dict) and payload.get("hook_event_name")=="UserPromptSubmit":
            print("HPP 原话记录失败："+str(exc),file=sys.stderr)
            return 2
        print(canonical(dict(systemMessage="HPP 收尾检查未完成："+str(exc))))
        return 0


if __name__=="__main__":
    sys.exit(main())
