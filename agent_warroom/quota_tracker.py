#!/usr/bin/env python3
"""Cross-platform Native Token, Subscription & Balance Quota Tracker.

Reads native local telemetry read-only (zero secrets exposed):
- Codex CLI (`~/.codex/sessions/**/*.jsonl` native `rate_limits` remaining % & reset time + `state_5.sqlite`)
- Antigravity (`~/.gemini/antigravity/token_usage_archive_v2.json` plan tier, credits & monthly estimate)
- Claude Code (`~/.claude/stats-cache.json` + live `ANTHROPIC_BASE_URL` / `ANTHROPIC_MODEL` endpoint display)
- War-Room SQLite exact token usage ledger
- Optional official balance API polling (DeepSeek, SiliconFlow, OpenRouter) + manual budget countdown.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .config import get_warroom_dir
from .warroom_store import WarRoomStore

_API_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


def _fmt_tok(n: int | float) -> str:
    n = float(n or 0)
    if abs(n) >= 1_000_000_000:
        return f"{n / 1_000_000_000:.2f}B"
    if abs(n) >= 1_000_000:
        return f"{n / 1_000_000:.2f}M"
    if abs(n) >= 1_000:
        return f"{n / 1_000:.1f}k"
    return str(int(round(n)))


def _config_path() -> Path:
    return get_warroom_dir() / "quota_config.json"


def load_quota_config() -> dict[str, Any]:
    p = _config_path()
    if p.is_file():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"agents": {}}


def save_quota_config(cfg: dict[str, Any]) -> None:
    p = _config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def read_codex_native_quota(home_dir: Path | None = None) -> dict[str, Any]:
    """Read native ChatGPT/Codex subscription rate_limits from latest session JSONL."""
    home = home_dir or Path.home()
    res: dict[str, Any] = {
        "threads": 0,
        "total_tokens": 0,
        "plan_type": "",
        "used_percent": None,
        "remaining_pct": None,
        "window_minutes": 0,
        "resets_at_str": "",
    }
    dbp = home / ".codex" / "state_5.sqlite"
    if dbp.is_file():
        try:
            conn = sqlite3.connect(f"file:{dbp}?mode=ro", uri=True, timeout=3.0)
            row = conn.execute("SELECT COUNT(*), COALESCE(SUM(tokens_used), 0) FROM threads").fetchone()
            if row:
                res["threads"] = int(row[0] or 0)
                res["total_tokens"] = int(row[1] or 0)
            conn.close()
        except Exception:
            pass

    sdir = home / ".codex" / "sessions"
    if sdir.is_dir():
        try:
            files = sorted(sdir.rglob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[:6]
            for fp in files:
                lines = fp.read_text(encoding="utf-8", errors="ignore").splitlines()
                for line in reversed(lines):
                    if "rate_limits" not in line:
                        continue
                    try:
                        obj = json.loads(line)
                        rl = (obj.get("payload") or {}).get("rate_limits")
                        if not isinstance(rl, dict):
                            continue
                        res["plan_type"] = str(rl.get("plan_type") or "")
                        prim = rl.get("primary") or {}
                        if isinstance(prim, dict) and prim.get("used_percent") is not None:
                            used_p = float(prim["used_percent"])
                            res["used_percent"] = round(used_p, 1)
                            res["remaining_pct"] = round(max(0.0, 100.0 - used_p), 1)
                            res["window_minutes"] = int(prim.get("window_minutes") or 0)
                            if prim.get("resets_at"):
                                res["resets_at_str"] = dt.datetime.fromtimestamp(int(prim["resets_at"])).strftime("%m-%d %H:%M")
                        return res
                    except Exception:
                        continue
        except Exception:
            pass
    return res


def read_antigravity_native_quota(home_dir: Path | None = None) -> dict[str, Any]:
    """Read native Antigravity v2 plan tier, prompt credits, and monthly estimate."""
    home = home_dir or Path.home()
    v2 = home / ".gemini" / "antigravity" / "token_usage_archive_v2.json"
    res: dict[str, Any] = {
        "tier_name": "",
        "prompt_avail": None,
        "flow_avail": None,
        "month_tokens": 0,
        "month_cost_usd": 0.0,
    }
    if not v2.is_file():
        return res
    try:
        d = json.loads(v2.read_text(encoding="utf-8", errors="replace"))
        ps = d.get("planStatus") or {}
        res["tier_name"] = str(ps.get("tierName") or ps.get("planName") or "")
        ep = ps.get("effectivePromptCredits") or ps.get("promptCredits") or {}
        if isinstance(ep, dict) and ep.get("available") is not None:
            res["prompt_avail"] = int(ep.get("available") or 0)
        ef = ps.get("effectiveFlowCredits") or ps.get("flowCredits") or {}
        if isinstance(ef, dict) and ef.get("available") is not None:
            res["flow_avail"] = int(ef.get("available") or 0)
        cm = d.get("costEstimateCurrentMonth") or {}
        if isinstance(cm, dict):
            res["month_cost_usd"] = round(float(cm.get("pricedCostUSD", 0) or 0), 2)
            res["month_tokens"] = int(cm.get("pricedTokens", 0) or 0) + int(cm.get("unpricedTokens", 0) or 0)
    except Exception:
        pass
    return res


def _query_official_balance(provider: str, api_key: str, force: bool = False) -> dict[str, Any]:
    cache_key = f"{provider}:{api_key[:8]}"
    now = dt.datetime.now().timestamp()
    if not force and cache_key in _API_CACHE and (now - _API_CACHE[cache_key][0]) < 120:
        return _API_CACHE[cache_key][1]

    endpoints = {
        "deepseek": "https://api.deepseek.com/user/balance",
        "siliconflow": "https://api.siliconflow.cn/v1/user/info",
        "openrouter": "https://openrouter.ai/api/v1/credits",
    }
    url = endpoints.get(provider)
    if not url or not api_key:
        return {}

    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        out: dict[str, Any] = {"ok": True}
        if provider == "deepseek":
            infos = data.get("balance_infos") or []
            if infos:
                b = infos[0]
                cur = "¥" if b.get("currency") == "CNY" else "$"
                out["text"] = f"{cur}{float(b.get('total_balance', 0)):.2f}"
        elif provider == "siliconflow":
            d = data.get("data") or {}
            out["text"] = f"¥{float(d.get('totalBalance', 0)):.2f}"
        elif provider == "openrouter":
            d = data.get("data") or {}
            rem = float(d.get("total_credits", 0)) - float(d.get("total_usage", 0))
            out["text"] = f"${rem:.2f}"
        _API_CACHE[cache_key] = (now, out)
        return out
    except (urllib.error.URLError, TimeoutError, Exception) as exc:
        return {"ok": False, "error": str(exc)[:120]}


def get_all_quotas(
    store: WarRoomStore | None = None,
    force_api: bool = False,
    agent_ids: list[str] | None = None,
    home_dir: Path | None = None,
) -> dict[str, Any]:
    st = store or WarRoomStore()
    usage = st.summarize_usage_by_agent()
    cfg = load_quota_config()
    cfg_agents = cfg.get("agents") or {}

    codex_native = read_codex_native_quota(home_dir)
    agy_native = read_antigravity_native_quota(home_dir)

    ids = agent_ids or ["commander", "codex", "claude", "gemini", "ollama", "deepseek", "desktop-a", "desktop-b"]
    out_agents: dict[str, Any] = {}

    for aid in ids:
        u = usage.get(aid) or {}
        c = cfg_agents.get(aid) or {}
        tot_tok = int(u.get("total_tokens", 0))
        today_tok = int(u.get("today_tokens", 0))
        cost_usd = float(u.get("cost_usd", 0.0))

        billing_type = "local-ledger"
        balance_mode = "ledger"
        primary = f"Used {_fmt_tok(tot_tok)} tok" if tot_tok else "Ready · 0 tok"
        secondary = f"Today {_fmt_tok(today_tok)} tok · ${cost_usd:.4f}"
        pct_remaining: float | None = None
        api_error = ""

        # Native telemetry per agent type
        if aid in ("commander", "antigravity") and (agy_native["tier_name"] or agy_native["prompt_avail"] is not None):
            tier = agy_native["tier_name"] or "Subscription"
            billing_type = f"{tier} (native)"
            balance_mode = "subscription"
            if agy_native["prompt_avail"] is not None:
                primary = f"{tier} · {agy_native['prompt_avail']} credits"
            else:
                primary = f"{tier} · {_fmt_tok(agy_native['month_tokens'])} mo"
            secondary = f"Month {_fmt_tok(agy_native['month_tokens'])} tok (~${agy_native['month_cost_usd']:.2f})"
        elif aid == "codex" and codex_native.get("remaining_pct") is not None:
            plan = (codex_native.get("plan_type") or "ChatGPT").capitalize()
            billing_type = f"ChatGPT {plan}"
            balance_mode = "subscription"
            rst = f" · resets {codex_native['resets_at_str']}" if codex_native.get("resets_at_str") else ""
            primary = f"Plan {codex_native['remaining_pct']:.0f}% left{rst}"
            secondary = f"{plan} ({codex_native['used_percent']}% used) · Total {_fmt_tok(codex_native['total_tokens'] + tot_tok)}"
            pct_remaining = codex_native["remaining_pct"]
        elif aid == "claude":
            base = os.environ.get("ANTHROPIC_BASE_URL", "").strip()
            model = os.environ.get("ANTHROPIC_MODEL", "").strip()
            host = base.split("://")[-1].split("/")[0] if base else "api.anthropic.com"
            billing_type = f"API ({host})"
            balance_mode = "api_direct"
            primary = f"API · {_fmt_tok(tot_tok)} tok"
            secondary = f"{host}" + (f" · {model}" if model else "")
        elif aid == "ollama":
            billing_type = "Local Offline (Free)"
            balance_mode = "free"
            primary = "100% Local · $0.00"
            pct_remaining = 100.0

        # Optional official balance API overlay
        prov = c.get("balance_provider") or ""
        key = c.get("api_key") or os.environ.get(f"{aid.upper()}_API_KEY", "")
        if prov and key:
            api_res = _query_official_balance(prov, key, force=force_api)
            if api_res.get("ok") and api_res.get("text"):
                primary = f"Bal {api_res['text']}"
                balance_mode = "official_api"
                billing_type = prov
            elif api_res.get("error"):
                api_error = api_res["error"]

        # Optional user-calibrated money/token budget countdown overlay
        bmode = c.get("budget_mode") or ""
        if bmode == "money" and c.get("initial_amount") is not None:
            init_amt = float(c["initial_amount"])
            price = float(c.get("price_per_1m_tokens") or 0.0)
            spent = (tot_tok / 1_000_000.0) * price if price > 0 else cost_usd
            rem = max(0.0, init_amt - spent)
            sym = c.get("currency_symbol") or "$"
            primary = f"Est. {sym}{rem:.2f}"
            pct_remaining = round((rem / init_amt) * 100, 1) if init_amt > 0 else 0.0
            balance_mode = "calibrated_money"
        elif bmode == "tokens" and c.get("initial_tokens"):
            init_tok = float(c["initial_tokens"])
            rem_tok = max(0.0, init_tok - tot_tok)
            primary = f"Left {_fmt_tok(rem_tok)} tok"
            pct_remaining = round((rem_tok / init_tok) * 100, 1) if init_tok > 0 else 0.0
            balance_mode = "calibrated_tokens"

        out_agents[aid] = {
            "agent": aid,
            "billing_type": billing_type,
            "balance_mode": balance_mode,
            "primary_text": primary,
            "secondary_text": secondary,
            "pct_remaining": pct_remaining,
            "api_error": api_error,
            "has_api_key": bool(c.get("api_key")),
            "config": {k: v for k, v in c.items() if k != "api_key"},
        }

    return {
        "updated_at": dt.datetime.now().strftime("%H:%M:%S"),
        "agents": out_agents,
    }


def update_agent_quota_setting(
    agent: str,
    budget_mode: str = "",
    initial_amount: float | None = None,
    currency_symbol: str = "$",
    price_per_1m_tokens: float = 0.0,
    initial_tokens: float | None = None,
    balance_provider: str = "",
    api_key: str | None = None,
) -> dict[str, Any]:
    cfg = load_quota_config()
    agents = cfg.setdefault("agents", {})
    cur = agents.get(agent) or {}
    cur.update(
        {
            "budget_mode": budget_mode,
            "initial_amount": initial_amount,
            "currency_symbol": currency_symbol,
            "price_per_1m_tokens": price_per_1m_tokens,
            "initial_tokens": initial_tokens,
            "balance_provider": balance_provider,
        }
    )
    if api_key is not None and api_key.strip():
        cur["api_key"] = api_key.strip()
    agents[agent] = cur
    save_quota_config(cfg)
    return get_all_quotas(force_api=bool(balance_provider))
