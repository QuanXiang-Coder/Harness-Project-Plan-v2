"""Self-contained tutorial. Only writes fixtures inside a new temporary directory."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def demo():
    with tempfile.TemporaryDirectory(prefix="hpp-demo-") as folder:
        root = Path(folder)
        home = root / "harness-project-plan"
        flow = Path(__file__).resolve().with_name("flow.py")

        def call(*args, code=0, body=None):
            proc = subprocess.run([sys.executable, "-X", "utf8", str(flow), "--json", *args],
                                  cwd=root, input=body, capture_output=True, encoding="utf8")
            result = json.loads(proc.stdout)
            if proc.returncode != code or result["code"] != code or result["op"] != args[0]:
                raise RuntimeError((args, result))
            print(code, " ".join(args[:2]), result["error"] or "")
            return result["data"]

        call("init")
        flow = home / "scripts/flow.py"
        assert call("doctor")["missing"] == []
        assert call("audit")["version"] is None
        assert not (home / "state/flow.db").exists()
        call("capture","U1","--file","-","--source","demo/1",body="交付编号 P01，换进程也能读到。")
        call("inbox","R1","--input","U1","--action","编号为 P01")
        plan = """# 编号交接
管理模式 = v2
版本 = v1
项目目的 = 其他进程可以读出编号
预期结果 = id.txt
业务细则 = 编号为 P01
范围边界 = 仅限临时目录
最终验收 = 从新进程独立读取编号
需求 R1 = 编号为 P01
关联 T1 = R1
关联 G1 = R1
## 阶段 1 文件交接
| ID | 类型 | 动作 | 开工 | 集成 | 验收 | 命令或人工 | 复验文件 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| T1 | 任务 | 写编号 | - | - | 内容严格相等 | CHECK1 | id.txt |
| G1 | 整块 | 从接手方读取 | - | - | 独立读取原始字节 | CHECK2 | id.txt |
"""
        for i, expr in enumerate(["p.read_text(encoding='utf8')!='P01'", "p.read_bytes()!=b'P01'"], 1):
            command = [sys.executable, "-c", "import sys,pathlib;p=pathlib.Path('id.txt');sys.exit(" + expr + ")"]
            plan = plan.replace("CHECK" + str(i), json.dumps(command))
        draft = "harness-project-plan/drafts/demo.md"
        (root / draft).write_text(plan, encoding="utf8")
        reviewed = call("review",draft)
        assert reviewed["plan"]["version"] == "v1"
        call("approve",draft,"--change",reviewed["sha256"],"--source","demo-only")
        assert call("next")["next"] == "T1"
        call("begin","T1","--action","写编号")
        call("check","T1","--action","未提交",code=2)
        file = root / "id.txt"
        file.write_text("P00",encoding="utf8")
        call("submit","T1","--action","写完")
        assert call("check","T1","--action","比对",code=1)["event"]["state"] == "failed"
        call("record","L1","--input","U1","--summary","尚未完成","--work","写入 P00",
             "--verification","编号不符，下一步改为 P01","--related","T1")
        assert call("search","L1")[0]["original"].startswith("交付编号")
        assert call("next")["state"] == "failed"
        file.write_text("P01",encoding="utf8")
        call("submit","T1","--action","已改正")
        call("check","T1","--action","复验","--change","更正 P00 为 P01")
        assert call("finish",code=3)["next"] == "G1"
        call("submit","G1","--action","准备交接")
        call("check","G1","--action","独立读取")
        assert call("finish")["outcome"] == "REVIEW_GOAL"
        call("record","L2","--input","U1","--summary","已验收 P01","--work","修正文件",
             "--verification","T1 和 G1 通过","--related","G1")
        call("capture","U2","--file","-","--source","demo/2",body="编号改成 P02")
        call("inbox","R1","--input","U2","--action","编号为 P02")
        assert call("impact","R1")["direct"] == ["T1","G1"]
        assert call("finish",code=4)["outcome"] == "REVIEW_INPUT"
        call("record","L3","--input","U2","--summary","旧结果失效","--work","重开 R1 相关项",
             "--verification","待修订为 P02，未复验","--related","R1")
        assert call("lookup","R1")["approved"] == "编号为 P01"
        print("PASS · v1 通过后收到变更，保留历史，等待修订。")


if __name__ == "__main__":
    demo()
