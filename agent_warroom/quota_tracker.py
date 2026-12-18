#!/usr/bin/env python3
"""Cross-platform local Token & Balance Quota Tracker for AgentWarRoom.

Reads local CLI session logs (Codex, Claude Code) + War-Room SQLite usage ledger,
supports manual balance/token calibration, and optional direct queries to official
balance endpoints (DeepSeek, SiliconFlow, OpenRouter). Zero external dependencies.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .config import get_warroom_dir
from .warroom_store import WarRoomStore

_API_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


def _fmt_tok(n: int | float) -> str:
    n = float(n or 0)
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


def get_all_quotas(store: WarRoomStore | None = None, force_api: bool = False, agent_ids: list[str] | None = None) -> dict[str, Any]:
    st = store or WarRoomStore()
    usage = st.summarize_usage_by_agent()
    cfg = load_quota_config()
    cfg_agents = cfg.get("agents") or {}

    ids = agent_ids or ["commander", "codex", "claude", "deepseek", "desktop-a", "desktop-b"]
    out_agents: dict[str, Any] = {}

    for aid in ids:
        u = usage.get(aid) or {}
        c = cfg_agents.get(aid) or {}
        tot_tok = int(u.get("total_tokens", 0))
        today_tok = int(u.get("today_tokens", 0))
        cost_usd = float(u.get("cost_usd", 0.0))

        primary = f"Used {_fmt_tok(tot_tok)} tok" if tot_tok else "Ready · 0 tok"
        secondary = f"Today {_fmt_tok(today_tok)} tok · ${cost_usd:.4f}"
        balance_mode = "ledger"
        pct_remaining: float | None = None
        api_error = ""

        prov = c.get("balance_provider") or ""
        key = c.get("api_key") or os.environ.get(f"{aid.upper()}_API_KEY", "")
        if prov and key:
            api_res = _query_official_balance(prov, key, force=force_api)
            if api_res.get("ok") and api_res.get("text"):
                primary = f"Bal {api_res['text']}"
                balance_mode = "official_api"
            elif api_res.get("error"):
                api_error = api_res["error"]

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
            "billing_type": prov or (bmode or "local-ledger"),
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
