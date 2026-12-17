# 内置工具接入

Skill 内包含 core/tool_api.py 和 core/mcp_server.py。前者把结构化参数交给原引擎，后者按 MCP stdio 提供五个可发现、可调用的工具。SQLite、证据与验收逻辑沿用原引擎。

## 注册

在安装目录运行下列命令，填入业务项目的实际路径：

~~~sh
python -X utf8 hooks/mcp_config.py --project-root /path/to/business
python -X utf8 hooks/mcp_config.py --project-root /path/to/business --format codex
~~~

第一条生成通用 mcpServers JSON，第二条生成 Codex TOML。由用户或获授权的安装助手按宿主要求合并。服务器名为 hpp，启动命令为本机 Python，args 指向包内 core/mcp_server.py 和业务根。生成配置不会创建业务库或写入宿主设置。重新加载后，检查宿主工具列表含以下五个名字。

| 工具 | 行为 |
|---|---|
| hpp_start | 只读恢复、查询，或显式初始化/迁移/重建 |
| hpp_input | 原话捕获、结构化处置、决策与摘要 |
| hpp_plan | 预检、批准、规则及版本激活 |
| hpp_work | 实施、提交、冻结校验、阻塞、解锁和恢复 |
| hpp_review | 三层完成检查、模型审查、人工回执和摘要 |

## 结构化示例

下列参数直接交给工具，不需要模型创建临时 JSON 文件或编写 shell。

hpp_start：

~~~json
{"operation":"query","turn_id":"host-turn-42"}
~~~

hpp_input：

~~~json
{"operation":"capture","turn_id":"host-turn-42","payload":{"input_id":"U42","raw_text":"编号必须保留前导零。","source_ref":"本轮用户输入"}}
~~~

hpp_work：

~~~json
{"operation":"check","task_id":"T1","turn_id":"host-turn-42","request_id":"check-T1-once"}
~~~

输入结构、操作枚举和字段说明由 tools/list 发布。违反依赖、前置、规则读取或验收要求，工具会返回错误，不靠模型自行宣布通过。模型不拥有填写 reviewer 字符串后升级身份的能力。

## 协议与边界

支持 MCP 2025-06-18 stdio 的初始化、工具列表和调用，返回文本及 structuredContent。采用顺序执行，不提供 HTTP、独立后台调度或长任务取消控制。冻结校验仍使用引擎超时，宿主终止执行后按断点恢复。

MCP 工具发现与调用本身仍由宿主和模型控制，不能保证模型永远不遗漏调用。自动捕获用户原话要配合支持的输入 Hook。没有 Hook 的宿主由模型显式调用 hpp_input，并在 review 中核查已登记输入。

适配器的 project root 固定在启动参数，不开放任意项目路径参数。信任配置由宿主管理，模型不能借工具注册自己的验收身份。当前测试覆盖 JSON-RPC 子进程和结构化调用，具体宿主 UI 中的发现、权限提示和会话续做需实际联调。
