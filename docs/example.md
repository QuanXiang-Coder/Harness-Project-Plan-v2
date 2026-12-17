> v1 兼容参考。当前 2.0 使用 [五动作接口](../manuals/interface.md)。

# 从一条用户要求到跨会话交接

在安装目录运行以下演练。它只在临时目录写入模拟项目，每次调用都会启动新进程，结束时清理临时数据。示范授权只适用于演练。实际运行脚本位于安装目录 scripts/demo.py。

~~~powershell
python -X utf8 "$HOME/.agents/skills/harness-project-plan/scripts/demo.py"
~~~

## 第一轮 · 从意图提炼验收

用户说“交付编号 P01，换进程也能读到。”先确定成果为 UTF-8 的 id.txt，编号必须精确相等，不能多空格。若真实用户未明确空格是否有业务含义，先查格式约定，仍不明确就问一个有影响的问题。

> 下游按字节比对还是读取后去掉空格？建议按字节比对，能发现多余换行。这个决定会同时影响写入和验收。

示例约定按原始字节核对。首次接入在业务根运行安装路径下的 flow.py --json init。之后命令均使用本地脚本。下列省略公共前缀 python -X utf8 harness-project-plan/scripts/flow.py --json。

~~~text
doctor
audit
capture U1 --file - --source demo/1
inbox R1 --input U1 --action "编号为 P01"
review harness-project-plan/drafts/demo.md
~~~

capture 从标准输入读原话。demo.py 构造的草案把 R1 同时关联到实现任务 T1 和整体验收 G1。T1 按文本核验，G1 在独立进程按字节核验。真实项目先把 templates/PROJECT_V2.md 复制成草案，替换全部样例，再按 review 返回全文检查目标和真实命令。确认批准出处后使用返回的 sha256。

~~~text
approve harness-project-plan/drafts/demo.md --change <sha256> --source <真实授权出处>
next
begin T1 --action 写编号
~~~

此时程序只登记了开工。执行者需要实际写文件。演练故意提前 check，收到 code=2 和提交要求。随后故意写入 P00，submit 成功，check 返回 1，event.state 为 failed。记录现场，不修改判据。

~~~text
record L1 --input U1 --summary 尚未完成 --work 写入P00 --verification 编号不符，下一步改为P01 --related T1
~~~

## 第二轮 · 没有聊天历史的 AI 接手

读取 README、HARNESS、MEMO、PLAN、WORK_LIST、LOG。search L1 核对用户原话，next 显示 T1 的 failed。读取实际文件和 log T1 的失败依据。修复文件后重提。

~~~text
submit T1 --action 已改正
check T1 --action 复验 --change 更正P00为P01
finish
~~~

finish 返回 3，下一项为 G1。此时不能报告项目完成。

~~~text
submit G1 --action 准备交接
check G1 --action 独立读取
finish
record L2 --input U1 --summary 已验收P01 --work 修正文件 --verification T1和G1通过 --related G1
~~~

finish 返回 0 且 outcome=REVIEW_GOAL。对照原话，独立进程确实读取到 P01，才能报告该范围完成。若是人工验收，必须在提交后取得真实复核人和独立凭据再执行 confirm。无凭据时 block，不能仿造回执。

## 第三轮 · 用户更改条件

用户说“编号改成 P02”。保留 U1，新增 U2；R1 代表同一业务要求，沿用原编号。

~~~text
capture U2 --file - --source demo/2
inbox R1 --input U2 --action "编号为 P02"
impact R1
finish
~~~

结果涉及 T1、G1，finish 返回 4 和 REVIEW_INPUT。lookup R1 仍能查到批准口径 P01 及最新输入 P02。此时应修改草案中业务细则、需求、两项校验命令和版本，保留原 ID。核对授权后再批准新版本、重做并复验。演练特意停在变更断点，避免把演示的新口径当成已批准版本。

**可交给下一位 AI 的真实断点格式**

> v1 原口径 P01 曾通过。U2 要求改为 P02，影响 R1、T1 和 G1。已有 id.txt 只证明旧结果。先运行 lookup R1 和 impact R1，按新口径修订草案及两处验收，核对授权后重新执行。当前未验证 P02。
