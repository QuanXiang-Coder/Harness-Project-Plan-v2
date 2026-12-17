> v1 兼容参考。当前 2.0 使用 [五动作接口](../manuals/interface.md)。

# SQLite 数据库架构

分发包的 database/empty.db 是空白结构样本。用 SQLite 客户端以只读方式打开即可查看全部三张表。database/schema.sql 可在全新的空库上重建结构。业务库由程序独立创建，无需复制样本。

## 文件位置和生命周期

| 阶段 | 在哪里看 | 预期结果 |
|---|---|---|
| 解压分发包 | database/empty.db 和 database/schema.sql | 只有结构，所有表均为 0 行 |
| 在业务根执行 init | harness-project-plan/state/ | 只有目录，未写入用户内容 |
| 首次 capture、record 或 approve 成功 | harness-project-plan/state/flow.db | 从 1.1.0 起一次创建全部三张表 |
| 在新会话接手 | 同一个业务根下的 flow.db 与文档 | 查原话、计划、上次失败、当前可执行项 |
| 旧项目升级 | 先备份，再在副本中验证 | init 只补缺。旧脚本可能按需建表，不能用空库覆盖历史 |

## 数据怎样流动

~~~mermaid
flowchart TD
    A["用户原话"] -->|capture| U["user_inputs"]
    A -->|record 可同时保存原话| J["journal"]
    J -->|input_id 外键| U
    U -.->|inbox 引用输入 ID| E["log 需求事件"]
    P["计划草案"] -->|review 后获批| B["log 批准快照"]
    T["实际文件和验收结果"] -->|submit / check / confirm| V["log 执行事件"]
    E --> R["按 rowid 顺序读取 log"]
    B --> R
    V --> R
    R --> N["status / next / impact / finish"]
    R --> M["计划、任务与需求视图"]
    J --> L["LOG.md 近期日志"]
~~~

图中的三种 log 事件共用一张物理表。journal 记录一轮交流和工作，log 记录计划和任务的状态变化。写日志本身不等于验收通过。

## 实体关系与字段字典

~~~mermaid
erDiagram
    user_inputs ||--o{ journal : input_id
    user_inputs }o..o{ log : inputs_in_evidence
    user_inputs {
        TEXT id PK
        TEXT source
        TEXT body
        INTEGER redacted
        TEXT recorded
    }
    journal {
        TEXT id PK
        TEXT input_id FK
        TEXT summary
        TEXT work
        TEXT verification
        TEXT refs
        TEXT stamp
    }
    log {
        ANY version
        ANY id
        ANY state
        ANY action
        ANY evidence
        ANY stamp
    }
~~~

实线为 SQLite 外键。虚线是应用读取 JSON 时解析的引用，仅部分事件有该引用。ANY 表示建表时未声明列类型。log 没有显式主键，同一任务可有多行。程序按 SQLite 隐式 rowid 排序，不能把任务 ID 当成事件唯一键。

| 表 | 字段 | 含义 |
|---|---|---|
| user_inputs | id、source | U 编号和可定位的来源。纠正已有输入应另用新编号 |
| user_inputs | body、redacted | UTF-8 原文和脱敏标志 0 或 1。调用前自行脱敏，标志不会清洗文本 |
| user_inputs | recorded | 数据库写入时间，UTC |
| journal | id、input_id | L 编号及其对应的一个 U 编号。同一输入可以有多条工作记录 |
| journal | summary、work、verification | 最多 400 字符的答复摘要、实际动作、验证依据及尚未验证的范围 |
| journal | refs、stamp | 关联编号的 JSON 数组及 UTC 记录时间 |
| log | version、id | 计划版本或 @draft，事件对象可为 @plan、需求、任务、阶段等 |
| log | state、action | 事件类型或状态，以及相应操作、要求或批准出处 |
| log | evidence、stamp | JSON 序列化的证据与 UTC 时间。证据也可能是字符串、数组或 null |

## 计划和 TODO 在哪里

批准事件的 id 为 @plan，state 为 approved。evidence 保存批准时的完整计划。V2 的 contract 包含目的、预期结果、业务细则、边界和验收条件。stages 包含阶段与任务。需求变更写入 inbox 事件，显式关联写入 linked 事件。脚本将最新批准快照与后续事件结合起来计算状态。独立任务表和需求表不在这个设计中。

例如先提交 T1，校验失败后修复并再次提交，最后通过。历史失败仍能查到。用户后来纠正 R1，执行器需要登记新要求并检查 impact R1。只有已登记的关联能被追踪。新版本批准后从头复验，旧记录保留。

## 只读核查

以下查询用于已建齐三张表的数据库。空库的首条查询返回三个零，其余查询没有业务行。请以只读模式连接正确的文件，避免客户端在错误路径创建新库。

~~~sql
SELECT (SELECT count(*) FROM user_inputs) AS inputs,
       (SELECT count(*) FROM journal) AS entries,
       (SELECT count(*) FROM log) AS events;

SELECT j.id, u.id AS input_id, u.source, j.summary, j.work, j.verification
FROM journal AS j JOIN user_inputs AS u ON u.id = j.input_id
ORDER BY j.rowid DESC LIMIT 15;

SELECT version, action, evidence FROM log
WHERE id = '@plan' AND state = 'approved' ORDER BY rowid DESC LIMIT 1;

SELECT rowid, version, state, action, evidence, stamp FROM log
WHERE id = 'T1' ORDER BY rowid;

PRAGMA integrity_check;
PRAGMA foreign_key_check;
~~~

结构正常时 integrity_check 返回 ok，foreign_key_check 无结果。两项检查都不能证明业务验收通过。

## 运维与交接

- 在每个业务根使用其自己的脚本，写入串行执行。避免直接编辑数据库或按行合并两个库。
- 停止写入并关闭连接后备份整个管理目录及对应业务产物。恢复到独立副本后检查完整性，再核对批准版本、文件指纹和实际验收结果。
- 分发只带空库。业务库、草案、日志和生成文档可能含私有内容，不随 Skill 分发。
- 建表实现位于 scripts/flow.py 的 ensure_schema、scripts/intake.py 和 scripts/journal.py 的 ensure。tests/test_database.py 比较分发空库、SQL 和新项目的列及外键。
