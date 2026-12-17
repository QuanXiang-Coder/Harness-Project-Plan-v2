> v1 兼容参考。当前 2.0 使用 [五动作接口](../manuals/interface.md)。

# Harness 调用协议 hpp/1

## 启动规则

先确定本轮操作。阅读文档、讨论需求和起草计划不依赖 Python。调用 flow.py 时优先使用现有可用的 Python 3，以下 python 表示所选解释器，也可写绝对路径。管理脚本使用标准库（含 sqlite3）。业务项目用什么语言、什么版本，由该项目自己决定。

本机 Windows 已用 Python 3.8.16、3.10.9、3.12.8 跑通过程演练。版本号仅说明测试范围，其他环境按实际调用结果判断。

在业务根运行 describe 检查接口。已接入项目用 doctor 查看实际解释器和缺项，区分管理程序缺件、业务模块缺失和验收命令不可用。仅在实际发生不兼容时，先查找已有可用解释器，不因版本号要求升级、重建或切换业务环境。无法执行时保留可做的只读分析，说明尚未验证的操作。

只读查询只需相应的读取权限。建档、记录和刷新需要项目管理目录的写权限，check 和演练需要启动子进程。只有在真实验收环境中完成校验才能报告对应结果。

禁止把用户文本拼接成命令，参数按数组传递，原话按 UTF-8 字节通过 stdin 传递。每个项目按顺序提交写操作。不要同时使用两个版本的写入脚本。

~~~text
python -X utf8 <flow.py> --json <operation> [对象ID或路径] [--参数 值]...
python -X utf8 <flow.py> --json describe
python -X utf8 <flow.py> --json describe submit
~~~

describe 是与解析器共用的命令目录。usage 中尖括号表示必填，方括号表示可选，省略号表示可重复，实际传参去掉括号。effect 分为 read 只读、inspect 打开可写库且可能补表、refresh 重新核实状态并写视图、write 写记录或文件、execute 实际执行验收命令。只有 read 可用于只读调查。命令行 --help 面向人。旧脚本不带 --json 时仍使用原有输出格式。

## 返回值

一次调用从 stdout 读取一个 JSON 对象。先检查协议、操作名与进程退出码。启动失败、超时、空输出、编码错误、无法解析或协议不符时停止该操作，核对实际状态后再决定是否重试。

~~~json
{"protocol":"hpp/1","op":"describe","data":{"submit":{"usage":"submit <T> --action <成果>","effect":"write","purpose":"V2 锁定成果指纹，待验"}},"error":null,"warning":null,"code":0}
~~~

| 字段 | 解释 |
|---|---|
| protocol / op | 协议版本及本次操作 |
| code | 与进程退出码一致。不能用非零一律抛错的方式处理 |
| data | 结果对象、列表、路径字符串或 null。批准前 inbox 可为空 |
| error | 调用错误说明，业务校验失败时可为空 |
| warning | 保留本地编辑等提示。另检查 data.preserved |

| code | 适用场景 | 调用方动作 |
|---|---|---|
| 0 | 命令已处理 | 还须检查状态。audit 看 issues，next 看 decision，submit 仅为提交 |
| 1 | doctor 缺项，或 check / confirm 未通过或证据变化 | 核对 missing、event.evidence 和 current；修复或阻塞 |
| 2 | 参数、输入、前置、存储或运行错误 | 阅读 error。若状态已保存而视图失败，先核实已有事件，修复视图后 sync |
| 3 | finish 有可做工作 | 按 next 继续 |
| 4 | finish 暂无可执行项 | 查 blocked、pending、waiting 和解除条件 |

## 选择操作

| 场景 | 操作 | 关键数据或约束 |
|---|---|---|
| 接入 | init、doctor、audit | init 只补缺，不升级。doctor.baseline 为空时查 audit 的 NO_BASELINE |
| 输入 | capture、inbox、lookup、impact、backlog | U 为完整原话，R 为可变口径，B 为暂缓事项。inbox 可能使旧结果失效 |
| 规划 | review、approve | review 返回 plan 和 sha256，approve 需完全相同的文件与授权出处 |
| 读取 | next、status、trace、log、lessons | next 返回任务卡，status 为当前阶段，trace 为单任务定义，log 为原始事件数组 |
| 执行 | begin、prepare、split、step、submit | begin、prepare、submit 返回 event 与 current。split、step 返回阶段状态 |
| 验收 | check、confirm | 自动校验与人工校验互斥。event.state 可为 passed 或 failed。程序不会鉴定人工证据真假 |
| 纠偏 | block、unblock、reopen、recheck | reopen 作用于已通过的任务，recheck 从 R 出发，均需原因和下一动作 |
| 交接 | record、search、sync、finish | L 是追加式答复日志，区别于 log 的任务事件。sync 刷新快照，finish 返回任务卡 |
| 草案 | retire、restore | retire 使用相对管理目录的 drafts/文件名，restore 用归档键恢复副本，不自动生效 |

### 任务卡处理顺序

1. truncated 为真时不要依据不完整的 action 或 accept 执行。用 status、trace、log 补齐。--budget 按 JSON 字符计算，默认 4096。
2. outcome=REVIEW_INPUT 时先核对 pending 和 impact。仍可推进独立工作。decision=CONTINUE 时 next 为可执行 ID，核对 state 再动作。BLOCKED 时查原因。COMPLETE 只覆盖已批准范围。
3. outcome=REVIEW_GOAL 提醒复核用户最终结果。没有 outcome 的旧计划同样需要人工或 AI 回查。不得仅根据退出码关闭项目。
4. 同一输入、日志编号和内容可安全重放，改写已有 U 或 L 会被拒绝。其他操作尤其 check 和 approve 不应盲目重试。运行时用 log ID、status 确认是否已生效。

### 参数实例

以下 ID 和来源用于说明参数。先通过 describe 查询，依据当前状态选择一条。用户原话通过 --file - 传入，--redacted 只标记调用前已经脱敏。

~~~text
capture U3 --file - --source 会话3
inbox R1 --input U1 --input U3 --action 编号为P02 --related T1
impact R1
split T1 --step 检查源文件 --step 生成结果
step T1 --index 1 --source source.txt --action 已查证源编号
prepare T1 --action 等待数据集成
block T1 --action 缺少样本，收到样本后继续
unblock T1 --change 已收到样本 --action 比对
confirm G1 --reviewer 业务 --source 审核单实际编号 --action 业务验收结果
reopen T1 --change 发现回退 --action 重现问题
recheck R1 --change 来源修订 --action 核查编号
backlog B1 --source U3 --action 未来增加网页视图
record L3 --input U3 --summary 已登记 --work 核对关联 --verification 尚未复验 --related R1
search L3
~~~

## Python 调用示范

~~~python
import json
import subprocess
import sys
from pathlib import Path

def flow(root, *args, body=None):
    exe = Path(root).resolve() / "harness-project-plan/scripts/flow.py"
    p = subprocess.run([sys.executable, "-X", "utf8", str(exe), "--json", *args],
                       cwd=root, input=body, capture_output=True, timeout=660)
    r = json.loads(p.stdout.decode("utf8"))
    if (r["protocol"], r["op"], r["code"]) != ("hpp/1", args[0], p.returncode):
        raise RuntimeError("接口不匹配，检查实际状态")
    if r["warning"]:
        print(r["warning"], file=sys.stderr)
    return r

# 由调用方传入业务根。只有已批准版本才调用 next。
def resume(root):
    audit = flow(root, "audit")
    if audit["code"] or audit["data"]["issues"]:
        return audit
    return flow(root, "next")
~~~

执行器负责提供真实输入和实际成果、读取错误、在授权范围内继续或暂停。安装 Skill 本身不会自动采集所有对话。
