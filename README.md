# Harness Project Plan

**English** · [简体中文](README.zh-CN.md) · **v2.1.0** · [Apache-2.0](LICENSE)

**Keep the request, the work, and the evidence connected across sessions.**

HPP is a local SQLite project planning skill for AI agents and harnesses. It records original requests, versioned rules, plans and verification results so the next agent can inspect what happened and continue.

[Prompts (中文)](使用指引与提示词.md) · [Five-action protocol](manuals/interface.md) · [Worked example](manuals/example.md) · [Optional hooks](hooks/README.md)

## Bundled native tools

The skill includes an MCP stdio adapter. After registration, the host exposes hpp_start, hpp_input, hpp_plan, hpp_work and hpp_review. Models pass structured arguments. The engine checks rules and state transitions, without requiring generated shell commands or temporary request files.

~~~sh
python -X utf8 hooks/mcp_config.py --project-root /path/to/business
python -X utf8 hooks/mcp_config.py --project-root /path/to/business --format codex
~~~

Merge the generated configuration into a supported host and reload it. The host starts the bundled Python subprocess with a fixed project root. Automatic input capture still needs the optional hook. Tool registration cannot guarantee every model call is made. See the [native tool guide](manuals/native_tools.md).

## What HPP adds

Your harness handles reasoning, editing and tool calls. HPP provides shared project records and explicit gates for planning, verification and acceptance. It is useful when requirements change or work is handed to another session.

| Need | HPP capability |
|---|---|
| Establish scope | Original inputs, recorded dispositions, recursive plans and frozen acceptance criteria |
| Resume safely | Current task, dependencies, prior attempts, blockers and evidence |
| Respond to changes | Typed dependency edges and local invalidation |
| Check work | Actual command output, artifact fingerprints and version-bound evidence |
| Keep context short | Navigation summaries that preserve full original rules and exceptions |
| Integrate with a host | Optional prompt/stop hooks, with the same five actions available directly |

```mermaid
flowchart TD
 U["User goals and corrections"] --> A["Harness + LLM"]
 A --> H["HPP five actions"]
 A --> F["Files and tests"]
 F --> E["Outputs and fingerprints"]
 H --> DB[("Project SQLite")]
 E --> DB
 DB --> M["Markdown projections"]
 DB --> N["Next action and gates"]
 M --> A
 N --> A
```

## Install and run

Place the folder directly containing SKILL.md in a skills directory supported by your host, named harness-project-plan. Preserve existing installations and project data. Reload skills if needed. Initialize a business project explicitly.

```sh
python -X utf8 /path/to/harness-project-plan/core/hpp.py start --query schema
python -X utf8 /path/to/harness-project-plan/core/hpp.py start --project-root /path/to/business --init
```

The distribution contains no business database. Initialization creates .hpp/state.db with empty business tables. The user must authorize recording project messages. Redact sensitive content before storage.

## Three separate outcomes

A turn can end after its observed input is saved and writes are closed, even while waiting for a user. Task verification requires valid dependencies, checks, rule coverage and fingerprints. Project acceptance additionally requires processed inputs, resolved blockers and a verified human receipt. A model cannot grant itself human identity. Without a trusted signing channel, the project stays WAITING_HUMAN.

## Source layout

core, cards, manuals and hooks are the current runtime. tests and tools support development. scripts, templates, database and legacy docs remain for v1 compatibility and migration testing. Do not use the old writer on .hpp databases. The current schema is core/schema.sql. database/empty.db is only a v1 reference.

```sh
python -B -m pytest -p no:cacheprovider -q tests
python tools/build_runtime.py /new/path/harness-project-plan.zip
```

Tests require pytest. Runtime code uses Python 3 and its standard library. Reuse an available interpreter and keep the business environment separate. Hook protocols were tested with simulated local events. Live host callbacks, real human-signing integration and other platforms still need environment-specific validation. Detailed manuals are in Simplified Chinese.

Runtime builds from this public source retain its attribution files. The separately supplied colleague package has internal-facing documentation and no author or license metadata. Both use identical core code.

---

Created by [ZhongHaikun / 钟海琨](https://github.com/QuanXiang-Coder) · [Authors](AUTHORS.md) · [Notice](NOTICE)

Copyright © 2026 ZhongHaikun. Licensed under the [Apache License 2.0](LICENSE).
