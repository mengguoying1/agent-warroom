# 🛸 AgentWarRoom

**Zero-Dependency, Local-First Multi-Agent War-Room, Shared Memory Hub, Git Worktree Isolation & DAG Orchestrator.**

[![CI](https://github.com/mengguoying1/agent-warroom/actions/workflows/ci.yml/badge.svg)](https://github.com/mengguoying1/agent-warroom/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/agent-warroom.svg)](https://pypi.org/project/agent-warroom/)
[![M8ven Score](https://m8ven.ai/badge/mcp/mengguoying1-agent-warroom-kawxje?v=ab53920000b5a4db77e67de92c758d63)](https://m8ven.ai/mcp/mengguoying1-agent-warroom-kawxje?s=readme)
[![Glama MCP Server](https://glama.ai/mcp/servers/mengguoying1/agent-warroom/badges/score.svg)](https://glama.ai/mcp/servers/mengguoying1/agent-warroom)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)
[![Dependencies: Zero](https://img.shields.io/badge/dependencies-0%20(stdlib%20only)-brightgreen.svg)](#)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Local-First](https://img.shields.io/badge/privacy-100%25%20local--first-purple.svg)](#)

[English](README.md) | [简体中文](README_CN.md) | [Collaboration Protocol](docs/COLLABORATION_PROTOCOL.md)

<p align="center">
  <img src="docs/warroom-preview.svg" alt="AgentWarRoom UI Preview" width="100%" />
</p>

---

## Why AgentWarRoom?

Developers today juggle multiple AI coding & desktop agents — **Codex CLI, Claude Code, Antigravity, DeepSeek, and GUI-only desktop assistants** — each trapped in its own memory silo, fighting over the same Git working tree, with no shared task board or token/cost visibility.

**AgentWarRoom** unifies all your local agents into a single **~20 MB RAM, zero-dependency** command center bound strictly to `127.0.0.1`:

| Capability | **AgentWarRoom** | Heavy Multi-Agent Frameworks (LangGraph / CrewAI) | Single-Agent CLIs |
| :--- | :---: | :---: | :---: |
| **Runtime Dependencies** | **0 (Python stdlib only)** | 30+ pip packages / Docker | Node / binary per tool |
| **Idle Memory Footprint** | **~20 MB** | 300 MB – 2 GB | N/A |
| **Git Worktree Auto-Isolation** | **Built-in (`agent/*` + auto-abort on conflict)** | Manual | Manual |
| **DAG Dependency Pipelines** | **Built-in (Kahn topo sort + arrow syntax)** | Code-only | None |
| **Hybrid CLI + GUI Desktop Handoff** | **Built-in (auto-wakes downstream DAG)** | API-only | None |
| **Cross-Agent Shared Memory** | **SQLite FTS5 + Markdown (MCP + CLI)** | External Vector DB | Siloed |
| **Inter-Agent Messaging Bus** | **SQLite WAL + Auto Prompt Injection** | Custom wiring | None |

---

## Core Features

- **🧠 AI Master Planner & Plan Approval** — Optional LLM-powered Commander produces a structured strategy, step-by-step agent assignments with reasons, `depends_on` auto-DAG wiring, and acceptance criteria — with toggleable human-in-the-loop approval before execution.
- **🔌 Declarative Multi-Agent Adapters** — Plug in **Codex CLI, Claude Code, Gemini CLI, Aider, OpenCode, Ollama**, or any custom local CLI via JSON `command_template` in [examples/roster.adapters.example.json](examples/roster.adapters.example.json) — zero Python edits required.
- **🖼️ Multimodal Screenshot Paste (`Ctrl+V`)** — Paste or upload screenshots right into the War-Room composer; images are stored locally and forwarded to Codex (`-i`), Vision APIs, and desktop handoff cards.
- **📥 One-Click Collaboration Audit Export** — Export any session's DAG pipelines, worker runs, Agent Bus messages, and token/cost ledger as a clean Markdown report (`GET /api/export/report`).
- **🌿 Automatic Git Worktree Isolation** — Parallel `workspace-write` agents automatically run in isolated `.agent-worktrees/<task>-<agent>` branches (`agent/...`), eliminating concurrent write conflicts, with one-click diff inspection, `--no-ff` merge, auto-abort on conflict, and cleanup.
- **🔗 DAG Dependency Pipelines** — Orchestrate multi-stage workflows with `depends_on`, Kahn's topological sort cycle detection, transitive failure blocking, automatic upstream-to-downstream deliverable forwarding, and inline arrow syntax (`@codex analyze -> @desktop-b write summary`).
- **📨 Inter-Agent Messaging Bus (Agent Bus)** — Structured peer-to-peer messaging (`agent_send` / `agent_inbox`) backed by SQLite WAL, exposed via MCP + CLI + HTTP API, mirrored live in the War-Room chat, and auto-injected into target agent prompts along with recent group chat context.
- **🧠 Shared Cross-Agent Memory (SQLite FTS5 + Markdown)** — Human-readable `notes/*.md` + `CORE_PROFILE.md` with instant full-text & CJK substring search accessible to every agent via MCP stdio or CLI.
- **⚖️ Load-Balanced Commander & Safe Lifecycle** — Automatically balances tasks across idle CLI workers, cleans up orphaned `running` states on restart, and follows the formal [Collaboration Protocol](docs/COLLABORATION_PROTOCOL.md).
- **💰 Token & Balance Radar** — Tracks local token/cost usage per agent with optional direct balance queries (DeepSeek, SiliconFlow, OpenRouter) and manual budget countdown calibration.

---

## Architecture

```mermaid
flowchart TB
    User["👤 Developer (Browser / CLI)"] --> UI["🛸 Local War-Room UI (127.0.0.1:18790 · SSE)"]
    UI --> Engine["👑 Commander & DAG Pipeline Engine"]

    Engine --> WT["🌿 Git Worktree Manager<br/>(.agent-worktrees/ + agent/* branches)"]
    Engine --> Bus["📨 Inter-Agent Messaging Bus<br/>(SQLite WAL · agent_send / agent_inbox)"]
    Engine --> Mem["🧠 Shared Memory Hub<br/>(Markdown + SQLite FTS5 · MCP + CLI)"]
    Engine --> Quota["💰 Token & Balance Radar"]

    Engine -->|Parallel CLI| Codex["⚡ Codex CLI (Worktree A)"]
    Engine -->|Parallel CLI| Claude["🧠 Claude Code CLI (Worktree B)"]
    Engine -->|Handoff Card| Desktop["🛡️ GUI Desktop Agents<br/>(Auto-wakeup downstream DAG)"]

    Codex <--> Bus
    Claude <--> Bus
    Desktop <--> Mem
```

---

## Quick Start (5 Seconds, Zero Dependencies)

### Option A: Run Instantly as a Standalone Desktop App (Zero Electron, No Install)
```bash
uvx agent-warroom start --app
```
> Opens in a clean, chromeless standalone window with a dedicated taskbar icon (Edge / Chrome `--app` mode), or use `--open` for a regular browser tab.

### Option B: Install from PyPI
```bash
pip install agent-warroom
agent-warroom init
agent-warroom start --open
```

### Option C: From Source
```bash
git clone https://github.com/mengguoying1/agent-warroom.git
cd agent-warroom
pip install -e . --no-deps
agent-warroom start --open
```

---

## Key Workflows

### 1. Inline DAG Pipeline in Chat
Type directly in the War-Room composer:
```text
@codex Audit auth middleware for race conditions -> @desktop-b Draft concise release notes
```
AgentWarRoom builds a validated 2-node DAG, runs `codex` first, and automatically forwards its output into `desktop-b`'s task card as soon as step 1 completes.

### 2. Connect Any MCP-Capable Agent
Point your agent's MCP config (`claude`, `codex`, Antigravity, etc.) to the built-in stdio servers:
```json
{
  "mcpServers": {
    "shared-memory": {
      "command": "agent-warroom",
      "args": ["mcp-memory"]
    },
    "agent-orchestrator": {
      "command": "agent-warroom",
      "args": ["mcp-orchestrator"]
    }
  }
}
```

### 3. Peer-to-Peer Agent Messaging via CLI
```bash
agent-warroom orchestrator send \
  --from codex \
  --to claude \
  --subject "API Schema v2" \
  --body "Auth endpoint now returns {token, expires_at}."

agent-warroom orchestrator inbox --agent claude
```

---

## Running Tests

```bash
python -m unittest discover -s tests -v
```

---

## Star & Support

You can also browse all 13 MCP tools, inspect the quality score, and test the server online via [Glama MCP Server Listing](https://glama.ai/mcp/servers/mengguoying1/agent-warroom) and [MCP Inspector](https://glama.ai/mcp/inspector).

If **AgentWarRoom** helps you unify your local AI agents without Docker bloat, please consider giving it a ⭐ on GitHub — PRs and agent adapters are very welcome!

## License

[MIT](LICENSE)
