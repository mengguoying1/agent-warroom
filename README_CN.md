# 🛸 AgentWarRoom（多智能体作战室）

**零外部依赖、纯本机优先的多智能体协同作战室 · 共享记忆中心 · Git Worktree 隔离 · DAG 依赖流水线 · Agent 点对点消息总线。**

[![CI](https://github.com/mengguoying1/agent-warroom/actions/workflows/ci.yml/badge.svg)](https://github.com/mengguoying1/agent-warroom/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/agent-warroom.svg)](https://pypi.org/project/agent-warroom/)
[![M8ven Score](https://m8ven.ai/badge/mcp/mengguoying1-agent-warroom-kawxje?v=ab53920000b5a4db77e67de92c758d63)](https://m8ven.ai/mcp/mengguoying1-agent-warroom-kawxje?s=readme)
[![Glama MCP Server](https://glama.ai/mcp/servers/mengguoying1/agent-warroom/badges/score.svg)](https://glama.ai/mcp/servers/mengguoying1/agent-warroom)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)
[![零外部依赖](https://img.shields.io/badge/%E4%BE%9D%E8%B5%96-0%20(%E7%BA%AF%E6%A0%87%E5%87%86%E5%BA%93)-brightgreen.svg)](#)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![100% 本地优先](https://img.shields.io/badge/%E9%9A%90%E7%A7%81-100%25%20%E6%9C%AC%E6%9C%BA%E7%A6%BB%E7%BA%BF-purple.svg)](#)

[English](README.md) | [简体中文](README_CN.md) | [协作协议规范](docs/COLLABORATION_PROTOCOL.md)

<p align="center">
  <img src="docs/warroom-preview.svg" alt="AgentWarRoom 作战室界面预览" width="100%" />
</p>

---

## 为什么做 AgentWarRoom？

现在很多开发者电脑上同时装着 **Codex CLI、Claude Code、Antigravity、DeepSeek 以及各类桌面端 AI 助手**，但它们各自为战：记忆不互通、并行改代码互相覆盖、看不到彼此的进度和 Token 消耗。

**AgentWarRoom** 用纯 Python 标准库（**~20 MB 内存、零 Docker、零 Electron、仅监听 `127.0.0.1`**）把所有本机智能体拉进同一个实时协作作战室：

| 核心能力 | **AgentWarRoom** | 重型框架 (LangGraph / CrewAI) | 独立单端 CLI |
| :--- | :---: | :---: | :---: |
| **运行时依赖** | **0（纯 Python 标准库）** | 30+ pip 包 / Docker | 各家独立运行时 |
| **常驻内存占用** | **~20 MB（16G 笔记本无压力）** | 300 MB – 2 GB | 无统一面板 |
| **Git Worktree 自动隔离** | **内置（`agent/*` + 冲突自动回滚）** | 需手写 | 需手动建分支 |
| **DAG 依赖流水线** | **内置（Kahn 环检测 + 聊天箭头语法）** | 纯代码编排 | 不支持 |
| **CLI + 桌面端混合接力** | **内置（回传自动唤醒 DAG 下游）** | 仅支持 API | 不支持 |
| **跨端共享记忆** | **SQLite FTS5 + Markdown（MCP + CLI）** | 需外接向量库 | 各自孤岛 |
| **Agent 点对点消息总线** | **SQLite WAL + 自动上下文注入** | 需自行搭建 | 不支持 |

---

## 核心特性

- **🧠 AI 总管总体规划大脑与审批门控**：配置接口后，总管先输出「总体思路 + 分步选人理由 + `depends_on` 依赖图 + 验收标准」，带依赖自动跑 DAG，关闭「Auto-Run」可先审方案再一键放行。
- **🔌 声明式多 Agent CLI 适配器**：在 `roster.json` 里用 `command_template` 一行接入 **Codex、Claude Code、Gemini CLI、Aider、OpenCode、Ollama 本地模型** 及任意自定义 CLI，无需改一行 Python 代码（模板见 [examples/roster.adapters.example.json](examples/roster.adapters.example.json)）。
- **🖼️ 截图粘贴多模态（`Ctrl+V`）**：聊天室直接 `Ctrl+V` 贴图或上传本地截图，纯本机存储并自动透传给 Codex（`-i`）、视觉接口及桌面端接力卡。
- **📥 一键导出协作战报**：随时点击顶部 **Export Report**（`GET /api/export/report`）把 DAG 进度、成员产出、Agent Bus 私信与 Token 账单导出为结构化 Markdown 复盘报告。
- **🌿 Git Worktree 自动分支隔离**：开启写文件模式后，并行派单自动为每个智能体分配独立 `.agent-worktrees/<任务>-<成员>` 目录与 `agent/*` 分支，彻底告别写冲突；支持一键看 Diff、`--no-ff` 合并、冲突自动回滚与清理。
- **🔗 DAG 依赖流水线引擎**：支持 `depends_on` 多阶段编排、Kahn 拓扑排序环检测、上游失败自动阻断下游、上游交付物自动注入下游上下文；在群聊直接输入箭头语法（如 `@codex 分析架构 -> @desktop-b 写发布文案`）即可秒建流水线。
- **📨 Agent 点对点消息总线（Agent Bus）**：基于 SQLite WAL 的结构化跨智能体通信（`agent_send` / `agent_inbox`），同时提供 MCP / CLI / HTTP 接口，作战室实时留痕并在目标智能体领单时自动注入未读私信与最近群聊上下文。
- **🧠 跨端共享记忆（Markdown + SQLite FTS5）**：明文可读的 `CORE_PROFILE.md` 与 `notes/*.md`，支持中英文全文检索，所有支持 MCP 或终端的智能体即插即用。
- **⚖️ 智能负载均衡与协作协议**：空闲自动分流、重启自动清理遗留僵尸任务，完整遵循 [协作协议规范](docs/COLLABORATION_PROTOCOL.md)。
- **💰 Token 与余额监控**：汇总各端本机消耗，支持 DeepSeek / 硅基流动 / OpenRouter 官方余额直查与手动余额倒扣校准。

---

## 5 秒快速启动（零第三方依赖）

### 方式 A：`uvx` 一行免安装启动独立桌面窗口（零 Electron）
```bash
uvx agent-warroom start --app
```
> 自动以无地址栏独立桌面窗口 + 专属任务栏图标打开（基于 Edge/Chrome `--app` 模式），如需普通浏览器标签页改用 `--open`。

### 方式 B：直接从 PyPI 安装
```bash
pip install agent-warroom
agent-warroom init
agent-warroom start --open
```

### 方式 C：源码运行
```bash
git clone https://github.com/mengguoying1/agent-warroom.git
cd agent-warroom
pip install -e . --no-deps
agent-warroom start --open
```

---

## 运行自动化测试

```bash
python -m unittest discover -s tests -v
```

---

## 支持项目

你也可以在 [Glama MCP 目录页](https://glama.ai/mcp/servers/mengguoying1/agent-warroom) 浏览全部 13 个 MCP 工具、查看评分，并通过 [MCP Inspector](https://glama.ai/mcp/inspector) 在线测试。

如果 **AgentWarRoom** 帮你把本机多智能体彻底打通了，欢迎点一颗 ⭐ **Star** 支持一下，也欢迎提交 PR 适配更多本地智能体！

## 开源协议

[MIT License](LICENSE)
