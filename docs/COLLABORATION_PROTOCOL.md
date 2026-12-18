# Multi-Agent Collaboration Protocol (v1.0)

AgentWarRoom standardizes how a Lead Commander and specialized CLI / GUI agents collaborate safely in one shared local workspace.

## 1. Unified Task Card Schema
Every task card (`~/.agent-warroom/orchestrator/tasks/T-YYYYMMDD-XXX.md`) captures:
- **Task ID**: Unique sequential identifier (`T-YYYYMMDD-XXX` for worker tasks, `DAG-YYYYMMDD-HHMMSS` for pipelines).
- **Goal & Prompt**: Clear single-sentence objective plus concrete acceptance criteria.
- **Owner & Mode**: Assigned agent + permission scope (`readonly` by default; `workspace-write` automatically enables Git Worktree isolation on Git repos).
- **Dependencies**: Explicit `depends_on` node IDs with Kahn topological cycle validation.
- **Deliverable**: File paths, Git branch (`agent/<task>-<agent>`), test outputs, or structured summary.

## 2. Deterministic Task Lifecycle
```text
pending  ──►  running / pending_handoff  ──►  completed
   │                     │
   └─────────────────────┴──►  failed / stopped  ──►  downstream nodes: blocked
```
- When any upstream DAG node fails, downstream nodes transition immediately to `blocked` so partial or broken artifacts never propagate silently.
- When the server restarts, orphaned `running` records are automatically transitioned to `stopped`.

## 3. Role Boundaries
- **Commander**: Decomposes goals, balances load across idle CLI workers, arbitrates write conflicts via Git Worktrees, and performs final review/synthesis. Direct `@commander` questions are answered directly without unnecessary re-delegation.
- **Worker Agents**: Execute strictly inside their assigned working directory or isolated worktree, consume unread `agent_inbox` messages + recent group chat context, and never report completion without verified output.

## 4. Privacy & Acceptance Checklist
Before merging an agent's worktree branch or marking a milestone complete:
1. **Goal Coverage**: Does the deliverable satisfy every requirement?
2. **Clean Diff**: Are edits isolated to the expected files on `agent/*`?
3. **Verification**: Did automated tests / smoke checks pass?
4. **Privacy & Safety**: Zero hardcoded local paths, secrets, or unapproved external pushes (`127.0.0.1` local-only by default).
