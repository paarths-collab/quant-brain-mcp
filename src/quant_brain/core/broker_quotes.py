"""Owner-scoped NSE cash quotes. Each adapter issues one market-data GET."""
import json
import math
import os
import re
from datetime import datetime, timezone

import httpx

from quant_brain.core.http_security import authenticated_owner

# NSE cash pSymbol from Kotak's official quotes example.
KOTAK_TOKENS = {"RELIANCE": "2885"}
KOTAK_ORIGINS = {f"https://e{dc}.kotaksecurities.com" for dc in ("21", "22", "41", "43")}


def broker_quote(broker: str, ticker: str) -> dict:
    symbol = ticker.strip().upper().removesuffix(".NS")
    source = {"broker": broker, "exchange": "NSE", "symbol": symbol}

    def error(code):
        return {**source, "error": code}

    if broker not in {"kotak", "zerodha"} or not re.fullmatch(r"[A-Z0-9][A-Z0-9&-]{0,29}", symbol):
        return error("invalid_broker_or_symbol")
    if broker == "kotak" and symbol not in KOTAK_TOKENS:
        return error("unsupported_kotak_symbol")
    owner = authenticated_owner.get()
    if not owner:
        return error("broker_not_connected")
    try:
        accounts = json.loads(os.getenv("QUANT_BROKER_ACCOUNTS", "{}"))
        profile = accounts.get(owner, {}).get(broker, {})
        if not isinstance(profile, dict):
            return error("invalid_broker_configuration")
        fields = ("api_key", "access_token") if broker == "zerodha" else ("consumer_key", "base_url")
        if not all(isinstance(profile.get(k), str) and profile[k].strip() for k in fields):
            return error("broker_not_connected")
    except (ValueError, AttributeError):
        return error("invalid_broker_configuration")

    params = {}
    if broker == "zerodha":
        url = "https://api.kite.trade/quote/ltp"
        params = {"i": f"NSE:{symbol}"}
        headers = {"X-Kite-Version": "3", "Authorization": f"token {profile['api_key']}:{profile['access_token']}"}
    else:
        origin = profile["base_url"].rstrip("/")
        if origin not in KOTAK_ORIGINS:
            return error("invalid_kotak_base_url")
        url = f"{origin}/script-details/1.0/quotes/neosymbol/nse_cm%7C{KOTAK_TOKENS[symbol]}/ltp"
        headers = {"Authorization": profile["consumer_key"], "Content-Type": "application/json"}

    try:
        response = httpx.get(url, params=params, headers=headers, timeout=8, follow_redirects=False)
        if response.status_code in (401, 403):
            return error("broker_auth_or_entitlement_denied")
        if response.status_code == 429:
            return error("broker_rate_limited")
        if not response.is_success:
            return error("broker_unavailable")
        payload = response.json()
        if broker == "zerodha":
            if payload["status"] != "success":
                return error("broker_rejected_request")
            value = payload["data"][params["i"]]["last_price"]
        else:
            rows = payload.get("data") if isinstance(payload, dict) else payload
            if not isinstance(rows, list):
                return error("broker_rejected_request")
            matches = [row for row in rows if isinstance(row, dict) and row.get("exchange") == "nse_cm"
                       and str(row.get("exchange_token")) == KOTAK_TOKENS[symbol]]
            if len(matches) != 1:
                return error("quote_unavailable")
            value = matches[0]["ltp"]
        price = float(value)
        if isinstance(value, bool) or not math.isfinite(price) or price <= 0:
            return error("quote_unavailable")
    except httpx.HTTPError:
        return error("broker_unavailable")
    except (KeyError, TypeError, ValueError, OverflowError):
        return error("quote_unavailable")
    return {**source, "last_price": price, "currency": "INR", "market_timestamp": None,
            "fetched_at": datetime.now(timezone.utc).isoformat()}
