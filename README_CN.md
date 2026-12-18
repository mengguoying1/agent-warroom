# 🛸 AgentWarRoom（多智能体作战室）

**零外部依赖、纯本机优先的多智能体协同作战室 · 共享记忆中心 · Git Worktree 隔离 · DAG 依赖流水线 · Agent 点对点消息总线。**

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)
[![零外部依赖](https://img.shields.io/badge/%E4%BE%9D%E8%B5%96-0%20(%E7%BA%AF%E6%A0%87%E5%87%86%E5%BA%93)-brightgreen.svg)](#)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![100% 本地优先](https://img.shields.io/badge/%E9%9A%90%E7%A7%81-100%25%20%E6%9C%AC%E6%9C%BA%E7%A6%BB%E7%BA%BF-purple.svg)](#)

[English](README.md) | [简体中文](README_CN.md)

---

## 为什么做 AgentWarRoom？

现在很多开发者电脑上同时装着 **Codex CLI、Claude Code、Antigravity、DeepSeek 以及各类桌面端 AI 助手**，但它们各自为战：记忆不互通、并行改代码互相覆盖、看不到彼此的进度和 Token 消耗。

**AgentWarRoom** 用纯 Python 标准库（**~20 MB 内存、零 Docker、零 Electron、仅监听 `127.0.0.1`**）把所有本机智能体拉进同一个实时协作作战室：

- **🌿 Git Worktree 自动分支隔离**：开启写文件模式后，并行派单自动为每个智能体分配独立 `.agent-worktrees/<任务>-<成员>` 目录与 `agent/*` 分支，彻底告别写冲突；支持一键看 Diff、`--no-ff` 合并、冲突自动回滚与清理。
- **🔗 DAG 依赖流水线引擎**：支持 `depends_on` 多阶段编排、Kahn 拓扑排序环检测、上游失败自动阻断下游、上游交付物自动注入下游上下文；在群聊直接输入箭头语法（如 `@codex 分析架构 -> @desktop-b 写发布文案`）即可秒建流水线。
- **📨 Agent 点对点消息总线（Agent Bus）**：基于 SQLite WAL 的结构化跨智能体通信（`agent_send` / `agent_inbox`），同时提供 MCP / CLI / HTTP 接口，作战室实时留痕并在目标智能体领单时自动注入未读消息。
- **🧠 跨端共享记忆（Markdown + SQLite FTS5）**：明文可读的 `CORE_PROFILE.md` 与 `notes/*.md`，支持中英文全文检索，所有支持 MCP 或终端的智能体即插即用。
- **🤝 CLI 全自动 + 桌面端接力混合编排**：对 `codex` / `claude` 等 CLI 工人自动后台并发执行（默认并发上限 2，对 16 GB 笔记本极其友好）；对纯 GUI 桌面端自动生成任务卡，提交结果后自动唤醒 DAG 下游节点。
- **💰 Token 与余额监控**：汇总各端本机消耗，支持 DeepSeek / 硅基流动 / OpenRouter 官方余额直查与手动余额倒扣校准。

---

## 架构总览

```mermaid
flowchart TB
    User["👤 开发者（浏览器 / 终端）"] --> UI["🛸 本地作战室 UI (127.0.0.1:18790 · SSE)"]
    UI --> Engine["👑 总管与 DAG 流水线调度引擎"]

    Engine --> WT["🌿 Git Worktree 隔离器<br/>(.agent-worktrees/ + agent/* 分支)"]
    Engine --> Bus["📨 Agent 点对点消息总线<br/>(SQLite WAL · agent_send / agent_inbox)"]
    Engine --> Mem["🧠 跨端共享记忆库<br/>(Markdown + SQLite FTS5 · MCP + CLI)"]
    Engine --> Quota["💰 Token 与余额雷达"]

    Engine -->|并行自动派单| Codex["⚡ Codex CLI (隔离 Worktree A)"]
    Engine -->|并行自动派单| Claude["🧠 Claude Code CLI (隔离 Worktree B)"]
    Engine -->|任务卡接力| Desktop["🛡️ 桌面端 GUI 智能体<br/>(回传后自动唤醒 DAG 下游)"]

    Codex <--> Bus
    Claude <--> Bus
    Desktop <--> Mem
```

---

## 30 秒快速启动

```bash
# 1. 克隆仓库
git clone https://github.com/your-username/agent-warroom.git
cd agent-warroom

# 2. 安装（零第三方依赖）
pip install -e . --no-deps

# 3. 初始化本地数据中心 (~/.agent-warroom)
agent-warroom init

# 4. 启动本机作战室并打开浏览器
agent-warroom start --open
```

也可以不安装直接运行：
```bash
python -m agent_warroom.cli start
```

---

## 运行自动化测试

```bash
python -m unittest discover -s tests -v
```

---

## 开源协议

[MIT License](LICENSE)
