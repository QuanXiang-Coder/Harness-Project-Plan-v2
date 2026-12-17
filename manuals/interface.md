# 五动作接口

入口为 python -X utf8 core/hpp.py，--project-root 指向业务目录。运行时包仅包含 core、cards、manuals、hooks 和入门文档。

同一用户回合中的各次写入使用相同 --turn-id，不同回合分配不同值。本轮收尾用该值查询。默认 local-turn 仅适合临时单回合练习，宿主接入必须传真实回合标识。没有完整对话捕获通道时，引擎只能核查已观察并登记的输入。

start --query schema 返回操作表。所有正常输出为一个 hpp/2 JSON。read 查询用物理只读连接，start --init / --migrate / --rebuild-views 为显式变更。所有写动作支持 request-id、expect-rev 和 turn-id。原话使用 input --file - --source 来源 --id U编号；其余结构化请求为 UTF-8 JSON 文件。

plan --rules 文件包含 rules 数组，每条有 rule_id、rule_rev、content、source_type、sources、confirm_source，可增加 scope、aliases 和 relation。relation 包含 type、target_id 和 target_rev。input --decision 文件包含 question、options、blocks，可关联 input_id 或任务。input --dispose 文件包含 input_id、disposition_type、reason、refs。resolve-decision 包含 decision_id、resolution、source。

plan --approve 文件需要 source。items 包含 id、parent_id、kind(plan/task/gate)、title、objective、required、order、rules 和 criteria。rules 为二元数组列表。criteria 每项包含 id、description、kind、command、expected、watch、rules。edges 每项包含 dependent、prerequisite、type。可先 plan --check 文件只读预检。

work 任务 --submit 文件提供 work 描述。work 任务 --check 运行冻结命令。规则展示超预算需 ack-rules。block 文件提供有选项的问题及影响范围。unlock 必须带 reason。recover 文件指定未完成 run_id 和现场核实 reason，不重跑业务命令。

review 默认或 dry-run 检查项目门禁。submit 文件包含 evidence_ids、comparison 数组和 gap_report，来源标记为模型。request-human 配合 review-id 发出 challenge。accept 文件为可信人工签发的回执。turn-end 配合 turn-id 和 mode 检查本轮能否结束。input --reply-summary 文本配合 input-ref 和 file(含 actions_and_checks 数组)补录答复。

退出码 0 表示请求已处理，2 表示门禁或参数问题，3 表示仍有可推进项，4 表示当前工作阻塞，5 表示已保存但投影失败。调用方还要检查 JSON 中三层完成结果。新实现不会自动唤醒模型。不要混用 v1 scripts/flow.py 和 v2 core/hpp.py 写同一个项目。


## 规则摘要

review --compact 或 review --compact --dry-run 只读预览。
保存为 JSON 时仅保留 source_digest 和 summaries，每条含 rule_id、rule_rev、summary，最多 160 字符。
review --compact JSON文件 保存导航摘要，原文、范围、例外和业务验收不变。
start --query summary 查询摘要状态。规则更新后旧摘要显示 stale，执行仍读取完整 Tier 1。

## 宿主自动记录

可选 adapter.py 使用 UserPromptSubmit 捕获原话，Stop 核对本轮收尾及补录宿主答复片段。
配置需主动合并，未接入时继续五动作。详见 hooks/README.md。
