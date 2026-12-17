# Harness Project Plan

[English](README.md) · **简体中文** · **v2.1.0** · [Apache-2.0](LICENSE)

**让 AI 知道用户要求是什么、哪些成果经过验证，以及下一步怎么继续。**

HPP 是一款本地 SQLite 项目管理 Skill，将原话、规则、计划、执行和验收证据关联起来。它与能操作文件和运行 Python 的 AI/Harness 配合使用。

[使用指引与提示词](使用指引与提示词.md) · [五动作协议](manuals/interface.md) · [最小示例](manuals/example.md) · [可选 Hook](hooks/README.md)

## 为什么增加这套记录

一个任务跨越多个会话后，文件已生成、测试曾通过、用户后来又修改要求，这三件事可能属于不同版本。HPP 保存这些联系，便于接手者核查，避免把旧结论用于新要求。

现有 Harness 可以继续负责推理、工具调用和编辑。HPP 提供项目本地的规则、状态和证据协议。一次会话能完成的小改动可以继续用自带清单，需求反复变化或多人接手时更适合启用。

## 内置原生工具

Skill 内置 MCP stdio 工具适配器，注册后宿主直接提供 hpp_start、hpp_input、hpp_plan、hpp_work、hpp_review。模型传结构化参数，由代码执行状态、规则和验收约束，不需要临时拼 CLI 或参数文件。

~~~sh
python -X utf8 hooks/mcp_config.py --project-root /path/to/business
python -X utf8 hooks/mcp_config.py --project-root /path/to/business --format codex
~~~

合并到宿主支持的 MCP 设置并重新加载。工具服务由宿主启动包内 Python 子进程，业务根在启动时固定。自动记录原话需另外启用 Hook。注册工具不保证模型永远不会漏调用。详见 [原生工具指南](manuals/native_tools.md)。

## 当前能力

| 工作 | 对应机制 |
|---|---|
| 规划 | 用户原话与处置记录、递归大小计划、冻结判据、明确不做的事项 |
| 推进 | 五动作、三类依赖、局部失效、三次同类失败锁定与恢复 |
| 校验 | 原始 stdout/stderr、文件摘要、规则版本和运行证据绑定 |
| 交接 | 本地 SQLite、两份单向 Markdown 投影、明确断点 |
| 摘要 | 保留完整原文、范围及例外，仅压缩导航展示 |
| 宿主适配 | 可选输入与收尾 Hook，没有 Hook 时直接调用五动作 |

```mermaid
flowchart TD
 U["用户目的、边界与变更"] --> A["Harness + LLM"]
 A --> H["HPP 五动作"]
 A --> F["项目文件与测试"]
 F --> E["实际输出和文件指纹"]
 H --> DB[("项目 SQLite")]
 E --> DB
 DB --> M["CURRENT_STATE / GLOSSARY"]
 DB --> N["下一动作、门禁与历史查询"]
 M --> A
 N --> A
```

## 安装与开始

将直接包含 SKILL.md 的目录放入宿主支持的用户技能目录，并命名为 harness-project-plan。已有安装先比较差异，保留项目数据。刷新技能列表后，在业务根显式初始化。

```sh
python -X utf8 /path/to/harness-project-plan/core/hpp.py start --query schema
python -X utf8 /path/to/harness-project-plan/core/hpp.py start --project-root /path/to/business --init
```

安装包不带业务库。初始化建立 .hpp/state.db、两份 Markdown 和证据目录，表内没有业务记录。原话与输出可能含内部信息，敏感内容先脱敏。

## 三层完成

本轮原话已登记且无悬挂写，可以结束回复。任务通过还需依赖、判据、规则覆盖和指纹有效。项目接受另需无未处理输入与待决阻塞，以及真实人工回执。模型提交保持 model_submitted_review，默认没有可信签发服务时保持 WAITING_HUMAN。

## 源码与运行包

core、cards、manuals、hooks 构成 2.0 运行程序。tests 和 tools 用于开发及打包。scripts、templates、database 与部分 docs 保留 v1 兼容测试和迁移参考，不能用旧入口写 .hpp。当前结构看 core/schema.sql，database/empty.db 仅为 v1 三表样本。

```sh
python -B -m pytest -p no:cacheprovider -q tests
python tools/build_runtime.py /new/path/harness-project-plan.zip
```

开发测试需要 pytest，运行程序使用 Python 3 标准库。优先复用现有解释器，不要求升级业务环境。本地 Hook 已按官方协议模拟验证，真实宿主回调、人工签发服务和其他系统仍需接入验证。

从本公开源码构建的运行包保留公开署名信息。同事包另用内部指引，并去掉作者和许可证元数据，两者核心代码相同。

---

作者 [ZhongHaikun / 钟海琨](https://github.com/QuanXiang-Coder) · [作者信息](AUTHORS.md) · [署名声明](NOTICE)

Copyright © 2026 ZhongHaikun · [Apache License 2.0](LICENSE)
