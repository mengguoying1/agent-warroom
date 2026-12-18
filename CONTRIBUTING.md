# Contributing to AgentWarRoom

Thanks for your interest in contributing! AgentWarRoom is built around three core principles:

1. **Zero Runtime Dependencies**: Keep the core package 100% Python 3.10+ standard library so anyone can run it anywhere without dependency hell or heavy Docker/Electron overhead.
2. **Local-First & Privacy-Respecting**: Never send user code, memory notes, or API keys to third-party relays. Bind local HTTP servers to `127.0.0.1` by default.
3. **Cross-Platform Parity**: Every path, CLI lookup, and symlink/junction operation must work cleanly on Windows, macOS, and Linux.

## Running Tests

```bash
python -m unittest discover -s tests -v
```

## Submitting a Pull Request

1. Fork the repository and create a feature branch (`git checkout -b feat/your-feature`).
2. Add or update unit tests under `tests/`.
3. Verify the full `unittest` suite passes with zero external packages installed.
4. Open a concise PR describing the motivation and test evidence.
