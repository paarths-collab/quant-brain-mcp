"""Reject crypto instruments before equity-only, 252-session calculations."""
from __future__ import annotations

import re
import unicodedata

UNSUPPORTED_ASSET_CLASS = "unsupported_asset_class"
_CRYPTO_BASES = {
    "BTC", "XBT", "ETH", "ETHEREUM", "BITCOIN", "SOL", "XRP", "DOGE", "ADA",
    "BNB", "LTC", "BCH", "DOT", "AVAX", "LINK", "SHIB", "USDT", "USDC",
}
_CRYPTO_FUTURES = {"BTC", "ETH", "MBT", "MET", "XRP", "SOL"}
_BARE_CRYPTO_NAMES = {"BTC", "XBT", "ETH", "BITCOIN", "ETHEREUM", "USDT", "USDC"}
_QUOTES = "(?:USD|USDT|USDC|EUR|GBP|INR|JPY|BTC|ETH)"
_MESSAGE = (
    "Crypto instruments are outside the supported equity research scope. "
    "These calculations assume 252 stock-market sessions per year; no data was fetched."
)


def is_crypto_symbol(value: object) -> bool:
    if not isinstance(value, str):
        return False
    symbol = unicodedata.normalize("NFKC", value).strip().upper()
    symbol = re.sub(r"[\u2010-\u2015\u2212]", "-", symbol)
    symbol = re.sub(r"\s+", "", symbol)
    # Exchange-prefixed pairs and the .NS fallback must not bypass this check.
    symbol = symbol.rsplit(":", 1)[-1]
    symbol = re.sub(r"\.(?:NS|BO)$", "", symbol)
    # Yahoo futures/FX forms (BTC=F, BTCUSD=X) and perpetual-swap suffixes.
    futures = symbol.endswith("=F")
    symbol = re.sub(r"(?:=F|=X|[-_.]?PERP|[-_]SWAP|\.P)$", "", symbol)
    if futures and symbol in _CRYPTO_FUTURES:
        return True
    if re.fullmatch(rf"[A-Z0-9]+[-/_]{_QUOTES}", symbol):
        return True
    # Symbols such as LINK and SOL also identify listed equities: only the
    # unambiguous currency-pair form is rejected for these overlapping names.
    return symbol in _BARE_CRYPTO_NAMES or any(
        re.fullmatch(re.escape(base) + _QUOTES, symbol) for base in _CRYPTO_BASES
    )


def equity_scope_error(symbols: object) -> dict | None:
    items = [symbols] if isinstance(symbols, str) else symbols if isinstance(symbols, (list, tuple, set)) else []
    if any(is_crypto_symbol(item) for item in items):
        return {"error": _MESSAGE, "error_type": UNSUPPORTED_ASSET_CLASS, "code": UNSUPPORTED_ASSET_CLASS}
    for item in items:
        if isinstance(item, str):
            symbol = item.strip().upper()
            if symbol.endswith((".BO", ".L", ".TO", ".HK", ".AX", ".SS", ".SZ")):
                return {"error": "This release supports NSE and US company research; this exchange is unsupported.",
                        "error_type": "unsupported_market", "code": "unsupported_market"}
    return None


def require_equity_symbols(symbols: object) -> None:
    if equity_scope_error(symbols):
        raise ValueError(_MESSAGE)
