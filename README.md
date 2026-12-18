# 🛸 AgentWarRoom

**Zero-Dependency, Local-First Multi-Agent War-Room, Shared Memory Hub, Git Worktree Isolation & DAG Orchestrator.**

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)
[![Dependencies: Zero](https://img.shields.io/badge/dependencies-0%20(stdlib%20only)-brightgreen.svg)](#)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Local-First](https://img.shields.io/badge/privacy-100%25%20local--first-purple.svg)](#)

[English](README.md) | [简体中文](README_CN.md)

---

## Why AgentWarRoom?

Developers today juggle multiple AI coding & desktop agents — **Codex CLI, Claude Code, Antigravity, DeepSeek, and GUI-only desktop assistants** — each trapped in its own memory silo, fighting over the same Git working tree, with no shared task board or token/cost visibility.

**AgentWarRoom** unifies all your local agents into a single **~20 MB RAM, zero-dependency** command center bound strictly to `127.0.0.1`:

- **🌿 Automatic Git Worktree Isolation** — Parallel `workspace-write` agents automatically run in isolated `.agent-worktrees/<task>-<agent>` branches (`agent/...`), eliminating concurrent write conflicts, with one-click diff inspection, `--no-ff` merge, auto-abort on conflict, and cleanup.
- **🔗 DAG Dependency Pipelines** — Orchestrate multi-stage workflows with `depends_on`, Kahn's topological sort cycle detection, transitive failure blocking, automatic upstream-to-downstream deliverable forwarding, and inline arrow syntax (`@codex analyze -> @desktop-b write summary`).
- **📨 Inter-Agent Messaging Bus (Agent Bus)** — Structured peer-to-peer messaging (`agent_send` / `agent_inbox`) backed by SQLite WAL, exposed via MCP + CLI + HTTP API, mirrored live in the War-Room chat, and auto-injected into target agent prompts on dispatch.
- **🧠 Shared Cross-Agent Memory (SQLite FTS5 + Markdown)** — Human-readable `notes/*.md` + `CORE_PROFILE.md` with instant full-text & CJK substring search accessible to every agent via MCP stdio or CLI.
- **🤝 Hybrid CLI + Desktop Handoff** — Auto-dispatches headless CLI agents (`codex`, `claude`) in parallel (with configurable concurrency cap for 16 GB laptops) while seamlessly generating structured Handoff Task Cards for GUI-only desktop agents that auto-wake downstream DAG nodes upon completion.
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

## Quick Start (30 Seconds, Zero `pip` Deps)

```bash
# 1. Clone the repository
git clone https://github.com/your-username/agent-warroom.git
cd agent-warroom

# 2. Install in editable mode (zero third-party packages!)
pip install -e . --no-deps

# 3. Initialize your local hub (~/.agent-warroom)
agent-warroom init

# 4. Launch the local War-Room UI
agent-warroom start --open
```

> Or run directly without installing:
> ```bash
> python -m agent_warroom.cli start
> ```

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

## License

[MIT](LICENSE)
