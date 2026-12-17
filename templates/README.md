# 项目入口

再次阅读我的所有输入和想法，再开始动手。

从业务根用现有可用的 Python 3 调用管理脚本，业务运行环境按本项目约定。先读 [执行约定](HARNESS.md)、[计划](PLAN.md)、[工作清单](WORK_LIST.md)，再按需查 [业务词典与决策](MEMO.md) 和 [近期日志](LOG.md)。保留用户已有修改。

- 当前计划和工作清单由程序维护，改计划请另写草案。无批准计划时先核对现状和用户目的。
- 业务规则与重要决定写入 MEMO，注明来源。原话保存在项目本地 SQLite，按 ID 回查。
- 初次使用运行 doctor、audit。没有数据库表示尚未写入，不能把示例当作真实工作。
- 跨工具交接时将本文件路径交给下一位执行者。详见 [命令说明](docs/v2.md)。

## 按角色进入

| 我要做什么 | 先读 |
|---|---|
| AI 首次接手、制定计划、继续工作或纠偏 | [项目工作手册](docs/guide.md) |
| 给 LLM 或 Harness 写工具调用 | [hpp/1 接口契约与 Python 示例](docs/protocol.md) |
| 跟着做一遍，理解失败和恢复 | [从原话到交接的完整示范](docs/example.md) |
| 核对模板字段、需求追溯和旧项目 | [V2 操作说明](docs/v2.md) |


---

项目管理工具 · [Harness Project Plan](https://github.com/QuanXiang-Coder/Harness-Project-Plan) · [ZhongHaikun / 钟海琨 (@QuanXiang-Coder)](https://github.com/QuanXiang-Coder) · [Apache-2.0](LICENSE)
