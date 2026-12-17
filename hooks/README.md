# 可选宿主 Hook

适配器面向支持命令型 Hook 的本地 Claude Code 和 Codex，不调用 LLM，不解析不稳定的会话文件。安装包不自动改写宿主设置。

## 启用

先显式初始化业务项目。在安装目录运行下列命令，生成包含本机绝对路径的配置，手动合并 hooks 到宿主设置。命令在业务根运行，子目录时为命令添加静态 --project-root 绝对路径。

~~~sh
python -X utf8 hooks/adapter.py --host claude --print-config
python -X utf8 hooks/adapter.py --host codex --print-config
~~~

Claude Code 命令 Hook 使用 stdin JSON，UserPromptSubmit 含 prompt。Codex 本地 Hook 支持相同事件并可提供 turn_id。云端编排支持范围和启用条件可能不同。请按实际版本验证。

[Claude Code 官方协议](https://code.claude.com/docs/en/hooks) · [Codex 官方协议](https://developers.openai.com/codex/hooks)

## 行为

| 事件 | 结果 |
|---|---|
| UserPromptSubmit | 保存原文、来源与 turn_id，保持 captured，返回给模型 input_ref。失败则返回 2 |
| Stop | 核查本轮原话和悬挂运行，不要求任务或项目完成 |
| Stop 有答复 | 保存最多 400 字符的宿主文本片段及已记录事件编号，不编造实际工作或验收 |
| 未初始化 | 显示未启用，不隐式建库 |
| 重复 Stop | 摘要幂等，stop_hook_active 限制重复阻断，避免死循环 |

开启 Hook 表示允许该项目交互落盘。完全只读的会话应停用。敏感原话需在宿主侧先脱敏。本适配器不提供真实人工回执签发。

Codex 用稳定 turn_id 去重。Claude 没有稳定回合编号时，每个输入回调生成新回合，Stop 找会话最近输入。因此不能保证去重重复投递，也不支持同一 Claude 会话的并发回合。

原话保存失败拦截提交。Stop 遇到读取或配置故障时显示警告并允许退出，悬挂写首次提示恢复，重复 Stop 不无限续跑。用户主动中断由宿主处理。没有 Hook 的工具继续用五动作。

本轮测试使用模拟宿主事件调用真实 CLI，真实宿主设置加载和回调仍需在使用环境验证。配置示例不会自动安装到当前电脑。
