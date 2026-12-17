---
name: harness-project-plan
version: "2.1.0"
display_name: "项目计划与推进"
display_name_en: "Harness Project Plan"
description: 按用户目的规划并推进长期项目，追溯原话和规则，保存证据，区分本轮收尾、任务通过和真实人工验收。
description_zh: "规划、续做、纠偏和验收，以本地 SQLite 保存事实。"
description_en: "Plan, resume and review projects with versioned local evidence."
license: Apache-2.0
metadata:
  author: "zhonghaikun"
  repository: "https://github.com/QuanXiang-Coder/Harness-Project-Plan-v2"
---

# 项目计划与推进

再次阅读我的所有输入和想法，再开始动手。用户决定结果、业务细则与边界。只读请求不写入。原话先保存，处置必须有理由和关联。实现后按冻结判据核验。模型审查不得自称人工确认。

优先使用宿主已注册的 hpp_start、hpp_input、hpp_plan、hpp_work、hpp_review 工具，直接传结构化参数。它们由包内 core/mcp_server.py 提供，业务根由宿主固定。未注册时仍可调用 core/hpp.py。默认查询只读，初始化、迁移和重建视图显式写入。

| 场景 | 动作 | 按需读取 |
|---|---|---|
| 接手与查询 | start | cards/work_step.md |
| 输入、纠正、待决 | input | cards/input_triage.md |
| 规划、规则与批准 | plan | manuals/plan_boundary.md |
| 实施、校验、阻塞、恢复 | work | cards/work_step.md |
| 收尾、审查、人工验收 | review | manuals/verify_audit.md |

guidance 是当前操作提示，规则超预算时补读并确认完整摘要。ASK_USER、BLOCKED、PLAN_DISCUSS 可正常结束当前回合。最终项目验收另需有效证据和可信人工回执，没有通道时保持 WAITING_HUMAN。

操作参数见 manuals/interface.md，安装与边界见 README.md。原生工具注册见 manuals/native_tools.md，可选 Hook 见 hooks/README.md。规则摘要只作导航，不替代 Tier 1。
