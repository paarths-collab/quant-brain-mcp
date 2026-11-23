from __future__ import annotations

import json
import logging
import os
from importlib.resources import files
from typing import Any, Callable, Literal
import base64
import functools
import asyncio
import inspect
import threading
import contextvars

from pydantic import BaseModel, Field

from quant_brain.core.broker_quotes import broker_quote
from quant_brain.core.http_security import authenticated_owner

import plotly.graph_objects as go
import mcp.types as types
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from mcp.server.fastmcp import FastMCP
from mcp.server.streamable_http import StreamableHTTPServerTransport
from mcp.server.transport_security import TransportSecuritySettings

from quant_brain.core import quant_settings  # noqa: F401  (252-day annualization, applied on import)
from quant_brain.core import telemetry
from quant_brain.core.symbols import equity_scope_error
from quant_brain.core.tool_policy import annotations_for, WRITE_TOOLS, require_policy
from quant_brain.core.data_loader import fetch_data
from quant_brain.core.indicator_registry import run_group
from quant_brain.mcp.legacy import run_generate_optimized_verdict, serialize_output
from quant_brain.tools.intelligence.company_profile import get_company_info
from quant_brain.tools.intelligence.plotly_dashboard import build_chart_pack
from quant_brain.tools.trading.alerts import manage_alert
from quant_brain.tools.trading.news import get_ticker_news
from quant_brain.tools.trading.quotes import get_quotes as run_get_quotes
from quant_brain.tools.trading.trade_plan import compute_risk_scenario
from quant_brain.tools.trading.watchlist import scan_watchlist as run_scan_watchlist
from quant_brain.tools.strategies.sector_pipeline import analyze_sector_intelligence, find_sector_stock_pipeline

# Shared type aliases so tool schemas expose a real enum (visible to MCP
# clients) instead of a bare string documented only in prose.
Period = Literal["1d", "5d", "1mo", "3mo", "6mo", "1y", "2y", "5y", "10y", "ytd", "max"]
OptimizeType = Literal[
    "mvo", "hrp", "max_sharpe", "min_volatility", "black_litterman", "cvar", "semivariance"
]


def _enable_mcpjam_compatibility() -> None:
    """Relax strict Accept checks for browser-based MCP clients.

    Some web clients cannot reliably set a fully custom Accept header and may
    send `*/*` or only one media type. This shim keeps FastMCP functional while
    remaining strict enough for JSON-RPC content-type validation.
    """

    original = StreamableHTTPServerTransport._check_accept_headers

    def _patched_check_accept_headers(self, request):  # type: ignore[override]
        accept_header = request.headers.get("accept", "")

        # Browser clients and some MCP UIs may use wildcard or generic Accept values.
        # Handle these first so strict upstream checks cannot raise and surface as HTTP 500.
        if not accept_header or "*/*" in accept_header:
            return True, True

        try:
            has_json, has_sse = original(self, request)
        except Exception:
            # Fallback for stricter FastMCP versions that may throw on non-MCP Accept values.
            lowered = accept_header.lower()
            has_json = "application/json" in lowered or "application/*" in lowered
            has_sse = "text/event-stream" in lowered or "text/*" in lowered
            if not has_json and not has_sse:
                return True, True

        # Treat either media type as acceptable for compatibility.
        if has_json and not has_sse:
            has_sse = True
        if has_sse and not has_json:
            has_json = True

        return has_json, has_sse

    StreamableHTTPServerTransport._check_accept_headers = _patched_check_accept_headers


_enable_mcpjam_compatibility()


def _load_server_instructions() -> str:
    policy_prefix = (
        "MANDATORY STYLE POLICY: Use professional quantitative language. "
        "Do not use emojis. Do not use decorative symbols.\n\n"
    )
    instructions_path = files("quant_brain.resources").joinpath("mcp-instructions.md")
    try:
        return policy_prefix + instructions_path.read_text(encoding="utf-8").strip()
    except Exception:
        return (
            policy_prefix
            + "Institutional quant MCP server. Use risk-adjusted metrics, "
            "alpha/beta decomposition, regime checks, and VaR-aware verdicts."
        )

mcp = FastMCP(
    "mcp-quant-brain",
    instructions=_load_server_instructions(),
    host=os.getenv("HOST", "127.0.0.1"),
    port=int(os.getenv("PORT", "8000")),
    streamable_http_path="/mcp",
    stateless_http=True,
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=["127.0.0.1", "localhost", "[::1]", "127.0.0.1:*", "localhost:*", "[::1]:*",
                       *[host.strip() for host in os.getenv("MCP_ALLOWED_HOSTS", "").split(",") if host.strip()]],
        allowed_origins=[origin.strip() for origin in os.getenv("MCP_ALLOWED_ORIGINS", "").split(",") if origin.strip()],
    ),
)


# A prompt is guidance for any MCP-capable client; it does not execute tools.
from quant_brain.core.dashboard_prompt import company_dashboard
mcp.prompt(name='company_dashboard')(company_dashboard)
from quant_brain.core.research_prompts import setup_my_rules, research_company, verify_claim
mcp.prompt(name='setup_my_rules')(setup_my_rules)
mcp.prompt(name='research_company')(research_company)
mcp.prompt(name='verify_claim')(verify_claim)

_TOOL_SLOTS = threading.BoundedSemaphore(4)


# The active MCP request (context, event loop), visible to tool worker threads so a
# tool can ask the user a question through the client when it supports elicitation.
_REQUEST = contextvars.ContextVar("quant_brain_mcp_request", default=None)


def _ask_user(message: str, schema):
    """Ask the user directly through the MCP client; None when unsupported or unanswered."""
    pair = _REQUEST.get()
    if pair is None:
        return None
    ctx, loop = pair
    try:
        capabilities = ctx.session.client_params.capabilities if ctx.session.client_params else None
        if capabilities is None or capabilities.elicitation is None:
            return None
        return asyncio.run_coroutine_threadsafe(ctx.elicit(message, schema), loop).result(timeout=600)
    except Exception:
        return None


def tracked_tool(category: str):
    """Register an MCP tool with usage telemetry attached.

    Single entry point for tool permissions, equity scope and optional
    aggregate telemetry. Inputs and request identifiers are never recorded.
    """

    def decorator(fn):
        require_policy(fn.__name__)
        @functools.wraps(fn)
        def guarded(*args, **kwargs):
            require_policy(fn.__name__)
            if fn.__name__ in WRITE_TOOLS and os.getenv("QUANT_READ_ONLY", "").lower() in {"1", "true", "yes"}:
                return {"error": "This server is configured for read-only research; the tool can change stored state.", "code": "read_only_mode"}
            bound = inspect.signature(fn).bind(*args, **kwargs)
            for parameter in ("ticker", "tickers", "company_ticker"):
                refusal = equity_scope_error(bound.arguments.get(parameter))
                if refusal:
                    return refusal
            return fn(*args, **kwargs)

        instrumented = telemetry.instrument(guarded, category, mcp.get_context)

        @functools.wraps(fn)
        async def dispatch(*args, **kwargs):
            # Reject oversized workloads before network calls or numerical work.
            bound = inspect.signature(fn).bind(*args, **kwargs)
            for name in ("tickers", "indicators"):
                value = bound.arguments.get(name)
                if value is not None and len(value) > 25:
                    raise ValueError(f"{name} accepts at most 25 entries")
            # Yahoo, solvers, and chart rendering are synchronous. Run them off
            # the event loop so health checks and other clients remain responsive.
            if not _TOOL_SLOTS.acquire(blocking=False):
                raise ValueError("Analysis capacity reached; retry when current jobs finish")
            def run_bounded():
                try:
                    return instrumented(*args, **kwargs)
                finally:
                    _TOOL_SLOTS.release()
            # Cancellation of HTTP must not free a slot while its thread still
            # runs. The worker itself owns/relinquishes its capacity token.
            try:
                request = (mcp.get_context(), asyncio.get_running_loop())
            except Exception:
                request = None
            token = _REQUEST.set(request)
            try:
                task = asyncio.create_task(asyncio.to_thread(run_bounded))
            finally:
                _REQUEST.reset(token)
            task.add_done_callback(lambda done: done.exception() if not done.cancelled() else None)
            return await asyncio.shield(task)

        mcp.tool(annotations=annotations_for(fn.__name__))(dispatch)
        return guarded

    return decorator


@mcp.custom_route("/health", methods=["GET"])
async def health_check(_request: Request) -> Response:
    return JSONResponse({"status": "ok"})


@mcp.custom_route("/metrics/summary", methods=["GET"])
async def metrics_summary(request: Request) -> Response:
    import asyncio
    import secrets
    from datetime import datetime, timezone

    expected_token = os.getenv("METRICS_TOKEN")
    if not expected_token:
        return JSONResponse({"error": "metrics endpoint not configured"}, status_code=503)

    auth_header = request.headers.get("authorization", "")
    provided = auth_header[7:] if auth_header.startswith("Bearer ") else ""
    if not provided or not secrets.compare_digest(provided, expected_token):
        return JSONResponse({"error": "unauthorized"}, status_code=401)

    try:
        summary = await asyncio.to_thread(telemetry.fetch_summary)
    except Exception:
        return JSONResponse({"error": "metrics storage unavailable"}, status_code=503)

    if summary is None:
        return JSONResponse({"error": "DATABASE_URL not configured"}, status_code=503)

    summary["latency_unit"] = "ms"
    summary["generated_at"] = datetime.now(timezone.utc).isoformat()
    return JSONResponse(summary)


@tracked_tool("optimization")
def generate_optimized_verdict(
    tickers: list[str],
    amount: float = 10000,
    optimize_type: OptimizeType = "mvo",
    period: Period = "2y",
) -> dict:
    """Fit historical portfolio weights and report held-out risk metrics with neutral labels.

    Args:
        tickers: List of ticker symbols (e.g. ["AAPL", "RELIANCE.NS"])
        amount: User-supplied notional for historical risk arithmetic
        optimize_type: Optimization mode. Supported values are:
            "mvo", "hrp", "max_sharpe", "min_volatility",
            "black_litterman", "cvar", "semivariance".
        period: History window for price data, e.g. "1y", "2y", "5y", "10y"
            (default "2y"). Longer windows give the optimizer and backtest
            more data at the cost of a slower fetch.
    """
    result = run_generate_optimized_verdict(tickers, amount, optimize_type, period=period)
    return serialize_output(result)


@tracked_tool("intelligence")
def get_company_profile(ticker: str) -> dict:
    """Return a full company snapshot with business, valuation, and market metadata."""
    return serialize_output(get_company_info(ticker))


@tracked_tool("quote")
def nse_broker_quote(broker: str, ticker: str) -> dict:
    """Get an INR last-traded price from the caller's connected kotak or zerodha account.
    Use RELIANCE for the cross-broker demo. Kotak currently supports RELIANCE only.
    """
    return broker_quote(broker, ticker)


@tracked_tool("quote")
def get_quote(tickers: list[str]) -> dict:
    """Current price snapshot for one or more tickers (US and Indian).

    Returns last price, day change %, day and 52-week ranges, position within
    the 52-week range, and volume vs 3-month average. `as_of` and `fetched_at`
    record retrieval time, not market observation time. `market_timestamp`
    is null and freshness is unknown. The provider delay note is approximate;
    web search is not a real-time quote feed.
    """
    return serialize_output(run_get_quotes(tickers))


@tracked_tool("trade")
def build_trade_plan(
    ticker: str,
    equity: float,
    risk_pct: float = 1.0,
    direction: Literal["long", "short"] = "long",
    period: Period = "1y",
) -> dict:
    """Describe a historical risk scenario using user-supplied notional and direction.

    Returns the last close, a historical swing/ATR reference, distance per unit,
    volatility and the user's arithmetic risk budget. The legacy tool name is
    retained for compatibility; it recommends no shares, orders, targets or
    entry/exit actions. Gaps, fees and slippage can exceed any modeled distance.
    """
    from quant_brain.core.data_loader import resolve_ticker

    df, err, resolved = resolve_ticker(ticker, period=period)
    if err:
        return {"error": err, **({"error_type": err.error_type} if getattr(err, "error_type", None) else {})}
    return serialize_output(
        compute_risk_scenario(df, resolved, equity=equity, risk_pct=risk_pct, direction=direction)
    )


@tracked_tool("trade")
def scan_watchlist(tickers: list[str], period: Period = "1y") -> dict:
    """Scan a watchlist and report historical threshold matches.

    For each ticker: last close, day change, gap, distance from the
    20/50/200-day averages and the 52-week high, ATR%, and volume vs its
    20-day average -- plus which rules fired (near_52w_high, volume_spike,
    crossed_above/below_200dma, at_20dma, gapped_over_1atr). Sorted
    by number of matching rules. These observations are not trade recommendations.
    """
    return serialize_output(run_scan_watchlist(tickers, period=period))


@tracked_tool("trade")
def price_alert(
    action: Literal["set", "list", "delete", "check"],
    ticker: str | None = None,
    level: float | None = None,
    direction: Literal["above", "below"] | None = None,
    alert_id: int | None = None,
    note: str | None = None,
) -> dict:
    """Persistent price alerts stored server-side (survive restarts, one-shot).

    Actions:
      set    -- watch a level: price_alert("set", ticker="RELIANCE.NS",
                level=1270, direction="below", note="stop level")
      list   -- show all active alerts
      delete -- remove an alert by alert_id
      check  -- fetch current prices for every active alert and return which
                fired; fired alerts deactivate so they never spam.

    A server cannot push messages into Claude, so pair this with a scheduled
    task that calls action='check' on a cadence (e.g. every 30 minutes during
    market hours) and notifies the user only when 'triggered' is non-empty.
    """
    return serialize_output(
        manage_alert(
            action, ticker=ticker, level=level, direction=direction, alert_id=alert_id, note=note,
            owner_id=authenticated_owner.get()
        )
    )


@tracked_tool("quote")
def get_news(ticker: str, limit: int = 8) -> dict:
    """Recent news headlines for a ticker via Yahoo Finance's news feed.

    Returns structured articles (title, publisher, url, published_at,
    summary). Empty or failed ticker feeds use a bounded Yahoo Search fallback
    restricted to the exact ticker. Check status: ok, no_coverage or unavailable;
    an empty list does not establish that a company has no news. Source attempts
    and warnings disclose degraded coverage.
    """
    return serialize_output(get_ticker_news(ticker, limit=limit))


@tracked_tool("intelligence")
def find_sector_stock_pipeline_tool(
    market: str = "india",
    top_n_sectors: int = 3,
    top_n_stocks: int = 3,
) -> dict:
    """Run a multi-step pipeline: sector performance -> stock ranking -> strategy selection."""
    return serialize_output(
        find_sector_stock_pipeline(
            market=market,
            top_n_sectors=top_n_sectors,
            top_n_stocks=top_n_stocks,
        )
    )


@tracked_tool("intelligence")
def analyze_sector_intelligence_tool(
    market: str = "india",
    timeframe: str = "1y",
) -> dict:
    """Analyze sector return, risk, momentum, drawdown and correlation; select best sector."""
    return serialize_output(analyze_sector_intelligence(market=market, timeframe=timeframe))


def _run_strategy_module(
    ticker: str,
    module_path: str,
    runner_name: str,
    period: Period = "2y",
    **kwargs: Any,
) -> dict:
    """Load strategy module lazily and run the requested entrypoint."""
    import importlib

    df, err = fetch_data(ticker, period=period)
    if err:
        return {"error": err, **({"error_type": err.error_type} if getattr(err, "error_type", None) else {})}

    try:
        module = importlib.import_module(module_path)
        runner: Callable[..., dict] = getattr(module, runner_name)
    except Exception as exc:
        return {
            "error": (
                f"Failed to load strategy module '{module_path}.{runner_name}': {exc}"
            )
        }

    try:
        return serialize_output(runner(df, **kwargs))
    except Exception as exc:
        return {
            "error": (
                f"Strategy execution failed for '{module_path}.{runner_name}': {exc}"
            )
        }


def _image_contents_from_chart_pack(chart_pack: dict[str, Any], limit: int = 8) -> list[types.Content]:
    """Convert chart figures into MCP content blocks that clients can render."""
    contents: list[types.Content] = []
    chart_order = chart_pack.get("default_display", {}).get("pinned", [])
    charts = chart_pack.get("charts", {})

    if not chart_order:
        chart_order = list(charts.keys())[:limit]

    for chart_id in chart_order[:limit]:
        figure_json = charts.get(chart_id)
        if not figure_json:
            continue

        try:
            figure = go.Figure(figure_json)
            image_bytes = figure.to_image(format="png", width=1280, height=720, scale=2)
            image_b64 = base64.b64encode(image_bytes).decode("ascii")
            title = chart_pack.get("chart_specs", {}).get(chart_id, {}).get("title", chart_id)
            contents.append(types.TextContent(type="text", text=f"### {title}"))
            contents.append(
                types.ImageContent(
                    type="image",
                    data=image_b64,
                    mimeType="image/png",
                )
            )
        except Exception as exc:
            contents.append(types.TextContent(type="text", text=f"{chart_id}: chart image unavailable ({exc})"))

    if not contents:
        contents.append(types.TextContent(type="text", text="No chart images could be generated."))

    return contents


@tracked_tool("backtest")
def backtest_macd_momentum(ticker: str, period: Period = "2y") -> dict:
    """Run MACD momentum strategy backtest for one ticker.

    `period`: history window, e.g. "1y","2y","5y","10y" (default "2y").
    """
    return _run_strategy_module(ticker, "quant_brain.tools.strategies.macd_momentum", "run_strategy", period=period)


@tracked_tool("backtest")
def backtest_macd_trend_follower(
    ticker: str,
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
    period: Period = "2y",
) -> dict:
    """Run MACD trend follower strategy backtest for one ticker.

    `period`: history window, e.g. "1y","2y","5y","10y" (default "2y").
    """
    return _run_strategy_module(
        ticker,
        "quant_brain.tools.strategies.macd_trend_follower",
        "run_backtest",
        period=period,
        fast=fast,
        slow=slow,
        signal=signal,
    )


@tracked_tool("backtest")
def backtest_mean_reversion_rsi_bb(
    ticker: str,
    rsi_lower: int = 30,
    rsi_upper: int = 70,
    period: Period = "2y",
) -> dict:
    """Run RSI + Bollinger Band mean-reversion strategy backtest.

    `period`: history window, e.g. "1y","2y","5y","10y" (default "2y").
    """
    return _run_strategy_module(
        ticker,
        "quant_brain.tools.strategies.mean_reversion_rsi_bb",
        "run_strategy",
        period=period,
        rsi_lower=rsi_lower,
        rsi_upper=rsi_upper,
    )


@tracked_tool("backtest")
def backtest_rsi_mean_reversion(
    ticker: str,
    length: int = 14,
    lower: int = 30,
    upper: int = 70,
    period: Period = "2y",
) -> dict:
    """Run RSI mean-reversion strategy backtest.

    `period`: history window, e.g. "1y","2y","5y","10y" (default "2y").
    """
    return _run_strategy_module(
        ticker,
        "quant_brain.tools.strategies.rsi_mean_reversion",
        "run_backtest",
        period=period,
        length=length,
        lower=lower,
        upper=upper,
    )


@tracked_tool("backtest")
def backtest_sma_crossover(ticker: str, fast: int = 50, slow: int = 200, period: Period = "2y") -> dict:
    """Run SMA crossover strategy backtest.

    `period`: history window, e.g. "1y","2y","5y","10y" (default "2y").
    """
    return _run_strategy_module(
        ticker,
        "quant_brain.tools.strategies.sma_crossover_bt",
        "run_backtest",
        period=period,
        fast=fast,
        slow=slow,
    )


@tracked_tool("backtest")
def backtest_trend_crossover(ticker: str, fast: int = 50, slow: int = 200, period: Period = "2y") -> dict:
    """Run trend crossover strategy backtest.

    `period`: history window, e.g. "1y","2y","5y","10y" (default "2y").
    """
    return _run_strategy_module(
        ticker,
        "quant_brain.tools.strategies.trend_crossover",
        "run_strategy",
        period=period,
        fast=fast,
        slow=slow,
    )


@tracked_tool("backtest")
def backtest_volatility_breakout(ticker: str, length: int = 20, period: Period = "2y") -> dict:
    """Run volatility breakout strategy backtest.

    `period`: history window, e.g. "1y","2y","5y","10y" (default "2y").
    """
    return _run_strategy_module(
        ticker,
        "quant_brain.tools.strategies.volatility_breakout",
        "run_backtest",
        period=period,
        length=length,
    )


@tracked_tool("chart")
def generate_chart_pack(
    tickers: list[str],
    amount: float = 10000,
    market: str = "us",
    company_ticker: str = "",
    timeframe: str = "2y",
) -> dict:
    """Generate the full institutional chart suite for dashboard rendering."""
    target_company = company_ticker.strip() if company_ticker else None
    return serialize_output(
        build_chart_pack(
            tickers=tickers,
            amount=amount,
            market=market,
            company_ticker=target_company,
            timeframe=timeframe,
        )
    )


@tracked_tool("chart")
def generate_charts(
    tickers: list[str],
    amount: float = 10000,
    market: str = "us",
    company_ticker: str = "",
    timeframe: str = "2y",
) -> list[types.Content]:
    """Generate charts for portfolio, strategy, quant, fundamentals, and sector pipeline."""
    target_company = company_ticker.strip() if company_ticker else None
    chart_pack = build_chart_pack(
        tickers=tickers,
        amount=amount,
        market=market,
        company_ticker=target_company,
        timeframe=timeframe,
    )
    summary = serialize_output({
        "status": chart_pack.get("status"),
        "chart_count": chart_pack.get("chart_count"),
        "timeframe": chart_pack.get("meta", {}).get("timeframe"),
        "pinned": chart_pack.get("default_display", {}).get("pinned", []),
    })
    return [types.TextContent(type="text", text=json.dumps(summary, indent=2))] + _image_contents_from_chart_pack(chart_pack)


@tracked_tool("chart")
def plot_charts(
    tickers: list[str],
    amount: float = 10000,
    market: str = "us",
    company_ticker: str = "",
    timeframe: str = "2y",
) -> list[types.Content]:
    """Alias for chart generation; kept for natural plotting language in clients."""
    target_company = company_ticker.strip() if company_ticker else None
    chart_pack = build_chart_pack(
        tickers=tickers,
        amount=amount,
        market=market,
        company_ticker=target_company,
        timeframe=timeframe,
    )
    summary = serialize_output({
        "status": chart_pack.get("status"),
        "chart_count": chart_pack.get("chart_count"),
        "timeframe": chart_pack.get("meta", {}).get("timeframe"),
        "pinned": chart_pack.get("default_display", {}).get("pinned", []),
    })
    return [types.TextContent(type="text", text=json.dumps(summary, indent=2))] + _image_contents_from_chart_pack(chart_pack)


@tracked_tool("indicator")
def analyze_momentum(ticker: str, indicators: list[str] | None = None, period: Period = "2y") -> dict:
    """Momentum indicators: rsi, macd, roc, cci, stoch, stochrsi, tsi, willr.

    Runs all momentum indicators for the ticker, or only the subset named in
    `indicators` (e.g. ["rsi", "macd"]). `period` sets the history window:
    "1d","5d","1mo","3mo","6mo","1y","2y","5y","10y","ytd","max" (default "2y").
    """
    return run_group("momentum", ticker, indicators, period=period)


@tracked_tool("indicator")
def analyze_technical_levels(
    ticker: str, indicators: list[str] | None = None, period: Period = "2y"
) -> dict:
    """Moving averages and price levels: sma, ema, hma, kama, ichimoku, supertrend, vwap, vwma.

    Runs all level indicators for the ticker, or only the subset named in
    `indicators`. `period` sets the history window: "1d","5d","1mo","3mo",
    "6mo","1y","2y","5y","10y","ytd","max" (default "2y").
    """
    return run_group("technical_levels", ticker, indicators, period=period)


@tracked_tool("indicator")
def analyze_trend(ticker: str, indicators: list[str] | None = None, period: Period = "2y") -> dict:
    """Trend strength and direction: adx, aroon, chop, psar, vortex, zigzag.

    Runs all trend indicators for the ticker, or only the subset named in
    `indicators`. `period` sets the history window: "1d","5d","1mo","3mo",
    "6mo","1y","2y","5y","10y","ytd","max" (default "2y").
    """
    return run_group("trend", ticker, indicators, period=period)


@tracked_tool("indicator")
def analyze_volatility(ticker: str, indicators: list[str] | None = None, period: Period = "2y") -> dict:
    """Volatility and bands: atr, bbands, donchian, kc, stdev, ui.

    Runs all volatility indicators for the ticker, or only the subset named in
    `indicators`. `period` sets the history window: "1d","5d","1mo","3mo",
    "6mo","1y","2y","5y","10y","ytd","max" (default "2y").
    """
    return run_group("volatility", ticker, indicators, period=period)


@tracked_tool("indicator")
def analyze_volume(ticker: str, indicators: list[str] | None = None, period: Period = "2y") -> dict:
    """Volume confirmation: obv, cmf, mfi, ad, pvt.

    Runs all volume indicators for the ticker, or only the subset named in
    `indicators`. `period` sets the history window: "1d","5d","1mo","3mo",
    "6mo","1y","2y","5y","10y","ytd","max" (default "2y").
    """
    return run_group("volume", ticker, indicators, period=period)


@tracked_tool("indicator")
def analyze_statistics(ticker: str, indicators: list[str] | None = None, period: Period = "2y") -> dict:
    """Statistical behavior: log_return, zscore, skew, kurtosis, entropy.

    Runs all statistical indicators for the ticker, or only the subset named in
    `indicators`. `period` sets the history window: "1d","5d","1mo","3mo",
    "6mo","1y","2y","5y","10y","ytd","max" (default "2y").
    """
    return run_group("statistics", ticker, indicators, period=period)



def _research_call(method: str, **kwargs) -> dict:
    owner = authenticated_owner.get()
    if not owner:
        return {"error": "Authentication required for research jobs"}
    from quant_brain.core.research_service import get_research_service
    try:
        return getattr(get_research_service(), method)(owner, **kwargs)
    except (ValueError, ImportError) as exc:
        # These are local validation/configuration errors, not provider output.
        result = {"error": str(exc) if isinstance(exc, ValueError) else "Historical research storage is unavailable"}
        if getattr(exc, "code", None):
            # Additive machine-readable code (e.g. unsupported_symbol); `error` is unchanged.
            result["code"] = exc.code
        return result


@tracked_tool("research")
def start_research(question: str, tickers: list[str], depth: Literal["quick", "standard", "deep"] = "standard") -> dict:
    """Retired model-job interface. Returns legacy_runtime_retired; use deterministic tools."""
    return _research_call("start", question=question, tickers=tickers, depth=depth)


@tracked_tool("research")
def get_research_status(job_id: str) -> dict:
    """Read historical owned job state without starting or recovering a worker."""
    return _research_call("status", job_id=job_id)


@tracked_tool("research")
def get_research_report(job_id: str) -> dict:
    """Retrieve the owner's completed evidence report, disagreements, limitations and stage history.

    Verification claims are agent assessments; independently inspect sources before
    relying on conclusions. Incomplete or failed jobs never return a fabricated report.
    """
    return _research_call("report", job_id=job_id)


@tracked_tool("research")
def cancel_research(job_id: str) -> dict:
    """Retired model-job control. No worker is started; migrate unfinished historical jobs explicitly."""
    return _research_call("cancel", job_id=job_id)


_fact_logger = logging.getLogger("mcp-quant-brain.facts")
_FACT_OPERATIONS = ("ratio", "difference", "pct_change")
_FACT_ID_MAX = 200
_FACT_STRING_MAX = 2000
_FACT_NODE_MAX = 200
_FACT_FX_MAX = 20


def _fact_bounded(value: Any, name: str, depth: int = 0, count: list[int] | None = None) -> None:
    """Reject oversized or deeply nested JSON before any validation or storage work."""
    count = count if count is not None else [0]
    count[0] += 1
    if count[0] > _FACT_NODE_MAX or depth > 3:
        raise ValueError(f"{name} is too large or too deeply nested")
    if isinstance(value, str):
        if len(value) > _FACT_STRING_MAX:
            raise ValueError(f"{name} contains a string longer than {_FACT_STRING_MAX} characters")
    elif isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str) or len(key) > _FACT_ID_MAX:
                raise ValueError(f"{name} has an invalid key")
            _fact_bounded(item, name, depth + 1, count)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _fact_bounded(item, name, depth + 1, count)
    elif not (value is None or isinstance(value, (bool, int, float))):
        raise ValueError(f"{name} must contain only JSON values")


def _fact_id(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > _FACT_ID_MAX:
        raise ValueError(f"{name} must be a non-empty string of at most {_FACT_ID_MAX} characters")
    return value


def _fact_timestamp(value: Any, name: str):
    """Parse ISO-8601 with an explicit offset; naive timestamps are refused, never assumed UTC."""
    from datetime import datetime, timezone

    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError(f"{name} must be an ISO-8601 timestamp with a UTC offset, e.g. 2025-05-11T00:00:00+05:30")
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        raise ValueError(f"{name} must be an ISO-8601 timestamp with a UTC offset, e.g. 2025-05-11T00:00:00+05:30") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{name} must include an explicit UTC offset (e.g. +05:30 or Z); naive timestamps are not accepted")
    try:
        return parsed.astimezone(timezone.utc)
    except (OverflowError, ValueError):
        raise ValueError(f"{name} out of supported range") from None


def _fact_arguments(method: str, kwargs: dict) -> dict:
    """Bound and convert raw tool inputs into FactService arguments."""
    args = dict(kwargs)
    for name in ("fact_id", "old_fact_id", "new_fact_id"):
        if name in args:
            _fact_id(args[name], name)
    if args.get("job_id") is not None or method == "get_run_evidence":
        _fact_id(args.get("job_id"), "job_id")
    if method == "record_fact":
        for name in ("fact", "snapshot"):
            value = args.get(name)
            if value is None and name == "snapshot":
                continue
            if not isinstance(value, dict):
                raise ValueError(f"{name} must be an object")
            _fact_bounded(value, name)
        if args["fact"].get("extraction_status", "unverified") != "unverified":
            raise ValueError(
                "extraction_status cannot be set through this tool: the server cannot verify a fact "
                "against its source, so every recorded fact is 'unverified'"
            )
    if "operation" in args and args["operation"] not in _FACT_OPERATIONS:
        raise ValueError("operation must be one of: " + ", ".join(_FACT_OPERATIONS))
    if "fact_ids" in args:
        ids = args["fact_ids"]
        if not isinstance(ids, (list, tuple)) or len(ids) != 2:
            raise ValueError("fact_ids must contain exactly two fact ids")
        args["fact_ids"] = [_fact_id(item, "fact_ids entry") for item in ids]
    if "save" in args and not isinstance(args["save"], bool):
        raise ValueError("save must be true or false")
    if "as_of" in args:
        args["as_of"] = _fact_timestamp(args["as_of"], "as_of")
        rates = args.pop("fx_rates", None)
        source = args.pop("fx_rate_source", None)
        rate_as_of = _fact_timestamp(args.pop("fx_rate_as_of", None), "fx_rate_as_of")
        if rates is not None:
            if not isinstance(rates, dict) or len(rates) > _FACT_FX_MAX:
                raise ValueError(f"fx_rates must be an object of at most {_FACT_FX_MAX} entries")
            for key, rate in rates.items():
                if not isinstance(key, str) or len(key) > 20 or not isinstance(rate, str) or len(rate) > 40:
                    raise ValueError("fx_rates must map pairs such as 'USD->INR' to decimal strings")
        if source is not None and (not isinstance(source, str) or len(source) > _FACT_STRING_MAX):
            raise ValueError("fx_rate_source must be a string")
        if rates or source or rate_as_of is not None:
            args["policy"] = {"fx_rates": rates or {}, "fx_rate_source": source, "fx_rate_as_of": rate_as_of}
    return args


def _fact_call(method: str, **kwargs) -> dict:
    owner = authenticated_owner.get()
    if not owner:
        return {"error": "Authentication required for fact tools"}
    import sqlite3

    from pydantic import ValidationError

    from quant_brain.core.fact_runtime import get_fact_service
    from quant_brain.core.fact_store import FactStoreError
    from quant_brain.core.financial_facts import FactContractError

    try:
        service = get_fact_service()
        args = _fact_arguments(method, kwargs)
        result = getattr(service, method)(owner, **args)
        if method == "record_fact":
            result = {"recorded": True, **service.get_fact(owner, result.id)}
        return result
    except FactContractError as exc:
        # Typed refusal: the message and code are the answer; no value is ever supplied.
        return {"error": exc.message, "code": exc.code, "details": exc.to_dict()["details"]}
    except ValidationError as exc:
        what = "fact" if method == "record_fact" else "input"
        problems = "; ".join(
            f"{'.'.join(str(part) for part in item['loc']) or what}: {item['msg'].removeprefix('Value error, ')}"
            for item in exc.errors(include_url=False, include_input=False, include_context=False)[:10]
        )
        return {"error": f"Invalid {what}: {problems}"[:1000]}
    except ValueError as exc:
        return {"error": str(exc)[:1000]}
    except (FactStoreError, sqlite3.Error, OSError):
        _fact_logger.warning("fact storage failure in %s", method, exc_info=True)
        return {"error": "Fact storage is unavailable or unreadable; no data was returned"}
    except Exception:
        # Never surface exception text: it can contain paths, SQL or credentials.
        _fact_logger.exception("unexpected failure in fact tool %s", method)
        return {"error": "Fact storage is unavailable; no data was returned"}


@tracked_tool("facts")
def record_fact(fact: dict, snapshot: dict | None = None, job_id: str | None = None) -> dict:
    """Store one financial fact with its source snapshot for later deterministic calculation.

    The server validates shape, units and consistency, NOT truth against the source: it
    cannot open the filing. Every fact is therefore stored extraction_status "unverified"
    (setting "verified" is rejected). Keep the original number and unit in raw_value/raw_unit;
    value is a decimal string in `scale` units (ones, thousand, lakh, million, crore, billion);
    floats are rejected. A confirmed zero is a value ("0"); an unknown value is null and needs
    missing_reason. Monetary facts need an ISO currency; percent/ratio use scale "ones". Facts
    are immutable per id. `snapshot` (id, provider or url, aware retrieved_at, optional
    published_at) is required unless already stored; its id must equal fact.source_id.
    available_at (aware ISO-8601) is when the figure became public; calculations with as_of
    refuse a fact that is not provably public by then. Fact ids are per caller. Optional
    job_id is a caller-chosen label that groups this fact for get_run_evidence; it is not
    verified to be an existing research job. Errors: {"error", optional "code", "details"}.
    """
    return _fact_call("record_fact", fact=fact, snapshot=snapshot, job_id=job_id)


@tracked_tool("facts")
def get_fact(fact_id: str) -> dict:
    """Return a stored fact: original raw_value/raw_unit, scale, currency, period, basis, availability,
    source locator and snapshot, plus normalized_value (decimal string in base units: scale applied,
    e.g. 2.5 crore -> "25000000") or missing_reason. Never a guessed number for a missing fact.
    Unknown ids and other callers' ids both return code insufficient_evidence.
    """
    return _fact_call("get_fact", fact_id=fact_id)


@tracked_tool("facts")
def compare_periods(
    old_fact_id: str,
    new_fact_id: str,
    as_of: str | None = None,
    fx_rates: dict[str, str] | None = None,
    fx_rate_source: str | None = None,
    fx_rate_as_of: str | None = None,
    job_id: str | None = None,
    save: bool = True,
) -> dict:
    """Compare the same metric across two periods: returns {"pct_change", "difference"} calculations.

    pct_change is (new - old) / |old| x 100 in percent; difference is new - old in base units
    (percentage points for percent facts). Each calculation echoes both facts' original units.
    `as_of` (ISO-8601 with explicit offset, e.g. 2025-05-11T00:00:00+05:30; naive is rejected)
    refuses any fact not provably public by then. Currencies must match or be converted with
    explicit fx_rates {"USD->INR": "83.5"} (decimal strings) plus fx_rate_source and fx_rate_as_of;
    no rate is ever assumed. Results are saved (idempotent) unless save=false. job_id is a
    caller-chosen label that groups the saved calculations for get_run_evidence; it is not
    verified to be an existing research job.
    Refusals return {"error", "code", "details"} with code: basis_mismatch (standalone vs
    consolidated), period_mismatch (e.g. quarter vs year), fx_required, not_available_as_of,
    insufficient_evidence (missing/unknown fact, zero old value), unit_mismatch, entity_mismatch.
    """
    return _fact_call(
        "compare_periods", old_fact_id=old_fact_id, new_fact_id=new_fact_id, as_of=as_of,
        fx_rates=fx_rates, fx_rate_source=fx_rate_source, fx_rate_as_of=fx_rate_as_of,
        job_id=job_id, save=save,
    )


@tracked_tool("facts")
def calculate_metric(
    operation: Literal["ratio", "difference", "pct_change"],
    fact_ids: list[str],
    as_of: str | None = None,
    fx_rates: dict[str, str] | None = None,
    fx_rate_source: str | None = None,
    fx_rate_as_of: str | None = None,
    job_id: str | None = None,
    save: bool = True,
) -> dict:
    """Deterministic arithmetic over exactly two stored facts, in exact decimals (no floats).

    ratio = first / second (ratio, same period); difference = first - second (base units, or
    percentage points); pct_change takes [old, new] -> (new - old) / |old| x 100 (percent).
    Scales are normalized first (INR 100 crore / INR 20,000 lakh = "0.5") and the result's
    `inputs` echo each fact's original raw value and unit beside the normalized one. `as_of`
    (ISO-8601 with explicit offset; naive rejected) refuses facts not provably public by then.
    Different currencies need explicit fx_rates {"USD->INR": "83.5"} (decimal strings) with
    fx_rate_source and fx_rate_as_of; inverse rates are not derived. Saved unless save=false. job_id is a caller-chosen label that
    groups the saved calculation for get_run_evidence; it is not verified to be an existing
    research job.
    Refusals return {"error", "code", "details"}: basis_mismatch, period_mismatch, fx_required,
    not_available_as_of, insufficient_evidence (missing value, zero denominator, unknown fact),
    unit_mismatch, entity_mismatch. A missing value is never treated as zero.
    """
    return _fact_call(
        "calculate_metric", operation=operation, fact_ids=fact_ids, as_of=as_of,
        fx_rates=fx_rates, fx_rate_source=fx_rate_source, fx_rate_as_of=fx_rate_as_of,
        job_id=job_id, save=save,
    )


@tracked_tool("facts")
def get_run_evidence(job_id: str) -> dict:
    """Evidence behind one of your research jobs: sources, retrieval states and counts, claims,
    verification basis, execution trace, linked facts (with normalized values) and calculations.

    Report-derived sections (evidence, source_retrievals, retrieval_counts, claims,
    verified_claim_ids, verification_basis, execution_trace, warnings) are null and
    report_available is false until the job is completed. Verification is a model review, not
    independent confirmation. Unknown job ids and other callers' jobs both return code
    insufficient_evidence.
    """
    return _fact_call("get_run_evidence", job_id=job_id)




def _filing_call(persist: bool, documents: list[dict], comparisons: list[dict] | None, as_of: str | None, question: str, company_type: str | None = None) -> dict:
    owner = authenticated_owner.get()
    if not owner:
        return {"error": "Authentication required for filing tools"}
    from quant_brain.core.filing_service import FilingService, inspect_filings
    from quant_brain.core.financial_facts import FactContractError
    from pydantic import ValidationError
    try:
        if persist:
            from quant_brain.core.fact_runtime import get_fact_service
            path = get_fact_service().store.path
            if company_type is not None:
                return FilingService(path).review_earnings(owner,documents[0],company_type,as_of=as_of)
            return FilingService(path).analyze(owner, documents, comparisons, as_of=as_of, question=question)
        return inspect_filings(documents, comparisons, as_of=as_of, question=question)
    except FactContractError as exc:
        return {"error": exc.message, "code": exc.code}
    except ValidationError:
        return {"error": "Invalid filing document or comparison fields; check the tool schema", "code": "invalid_input"}
    except ValueError as exc:
        return {"error": str(exc)[:500], "code": "invalid_input"}
    except Exception:
        _fact_logger.exception("filing workflow failed")
        return {"error": "Filing analysis unavailable; no completed run was saved", "code": "filing_unavailable"}


@tracked_tool("filings")
def inspect_filing(document: dict, comparisons: list[dict] | None = None, as_of: str | None = None,
                   question: str = "Inspect supplied annual filing") -> dict:
    """Read-only India/US annual-filing extraction and deterministic comparisons; no model or storage writes.

    document: market IN/US, entity_id IN:<issuer> or US:<10-digit CIK>, entity_name,
    and either official HTTPS url OR content_base64 (PDF/SEC inline XBRL/companyfacts JSON).
    Optional source_url, timezone-aware available_at, pages (1-based PDF pages, max 100),
    basis (consolidated/standalone). Omit pages for bounded automatic primary statement
    discovery (up to 1000 source pages); default prefers explicit consolidated statements.
    Omit comparisons and ask a supported financial question to plan metric/date selectors.
    Supports annual income/cash-flow values, instant balances and basic/diluted EPS.
    US SEC JSON can establish market/CIK/name automatically; choose an explicit accession
    or name one unique filing year (e.g. 'the 2024 10-K') in the question. Indian PDFs need
    market IN and a defensible available_at; name may be read from a supported audit cover.
    URL/CLI PDFs may be up to 40 MiB; JSON/HTML retain 20 MiB. Public HTTP upload requests are limited to
    8 MiB including base64 and metadata (about 6 MiB raw total); use URLs for larger files.
    SEC JSON requires accession. No raw server paths. Supported source rows and a complete three-component revenue block are parsed;
    derived revenue totals are labelled and include component fact IDs and equations.
    comparisons: [{operation: ratio/difference/pct_change/compare_periods,
    inputs: [{document:0, metric:revenue, period_end:YYYY-MM-DD}, {...}]}].
    Selectors optionally include basis, currency, period_start. Old input first for pct_change.
    Extracted inputs are unverified. Scans, ambiguous tables, conflicting facts and unavailable
    as-of figures are refused. Source locations, checks, refusals and warnings must accompany answers.
    """
    return _filing_call(False, [document], comparisons, as_of, question)


@tracked_tool("filings")
def analyze_filings(documents: list[dict], comparisons: list[dict] | None = None, as_of: str | None = None,
                    question: str = "Compare the supplied annual financial statements") -> dict:
    """Run and save an India/US filing-to-answer evidence pack; accepts 1-3 documents and 1-20 comparisons.

    Uses the same document/selector schema as inspect_filing. Each selector's document is its
    zero-based documents index. Pure deterministic extraction and calculations; no paid models.
    Enable QUANT_THESIS_ENABLED=1 or the existing research setup. Returns job_id
    usable with get_run_evidence and the evidence exporter.
    Omit comparisons to plan a supported English financial question. The visible plan selects
    exact metrics and periods from the selected documents; ambiguous requests ask for clarification.
    Explicit comparisons bypass planning. lookup takes one input; arithmetic takes two.
    No valuation judgment or document instructions are executed. Refusals stay visible.
    """
    return _filing_call(True, documents, comparisons, as_of, question)


@tracked_tool("filings")
def review_filing_earnings(document: dict, company_type: str, as_of: str | None = None) -> dict:
    """Save an annual earnings checklist with source-backed review flags for an Indian/US filing.

    Supply the same document schema as analyze_filings and explicitly assert company_type:
    non_financial or financial. Banks/lenders/insurers are refused by this non-financial
    cash-conversion checklist. Reports compare annual revenue/profit/CFO and CFO/profit
    and net-margin ratios where supported. Flags carry calculation and source fact IDs.
    Missing metrics produce partial coverage, not a clean bill of health. Uploaded documents,
    availability and sector identity remain caller assertions. No buy/sell, fraud, price-target,
    current-quarter, earnings-surprise or trade-profitability claim is produced.
    Enable QUANT_THESIS_ENABLED=1 or the existing research setup; job_id supports
    owner-scoped evidence retrieval and export. No model is invoked.
    """
    return _filing_call(True,[document],None,as_of,"Annual earnings evidence review",company_type)


def _thesis_call(method: str, **kwargs) -> dict:
    owner = authenticated_owner.get()
    if not owner:
        return {"error": "Authentication required for thesis tools", "code": "authentication_required"}
    import sqlite3
    from pydantic import ValidationError
    from quant_brain.core.financial_facts import FactContractError
    from quant_brain.core.thesis_runtime import get_thesis_service
    from quant_brain.core.thesis_service import ThesisStoreError

    try:
        # Bound every input before opening SQLite. Twenty six-field rules fit
        # within the existing node cap; unknown nested structures are refused.
        _fact_bounded(kwargs, "thesis input")
        history_limit = kwargs.pop("history_limit", None)
        if history_limit is not None and (type(history_limit) is not int or not 1 <= history_limit <= 10):
            raise ValueError("history_limit must be an integer from 1 to 10")
        result = getattr(get_thesis_service(), method)(owner, **kwargs)
        if method == "get_thesis":
            result["total_checkpoints"] = len(result["checkpoints"])
            result["checkpoints"] = result["checkpoints"][-(history_limit or 3):]
            result["history_truncated"] = result["total_checkpoints"] > len(result["checkpoints"])
        return result
    except FactContractError as exc:
        return {"error": exc.message, "code": exc.code}
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in item['loc'])}: {item['msg'].removeprefix('Value error, ')}"
            for item in exc.errors(include_url=False, include_input=False, include_context=False)[:5]
        )
        return {"error": f"Invalid thesis input: {problems}"[:1000], "code": "invalid_input"}
    except ValueError as exc:
        return {"error": str(exc)[:1000], "code": "invalid_input"}
    except (ThesisStoreError, sqlite3.Error, OSError):
        _fact_logger.warning("thesis storage unavailable in %s", method, exc_info=True)
        return {"error": "Thesis storage is unavailable or unreadable; no completed result was returned",
                "code": "storage_unavailable"}
    except Exception:
        _fact_logger.exception("thesis workflow failed in %s", method)
        return {"error": "Thesis evaluation unavailable; inspect configuration and retry", "code": "thesis_unavailable"}


@tracked_tool("theses")
def create_thesis(entity_id: str, title: str, hypothesis: str, assumptions: list[dict], as_of: str) -> dict:
    """Save an immutable thesis and 1-20 measurable assumptions over stored baseline facts.

    Enable QUANT_THESIS_ENABLED=1. No model, scheduler, quote fetch or trade is invoked.
    First use record_fact with source snapshots, or analyze_filings to save extracted facts.
    entity_id must exactly match stored facts (filing issuers use IN:/US: identifiers).
    Each assumption: {id,label,baseline_fact_id,measure:value/pct_change/difference,
    operator:gte/lte,threshold:decimal string}. Thresholds use normalized ones for money,
    percentage points for percent differences, percent for growth, and ratio for ratios.
    Annual, quarterly, instant and supported derived TTM facts; growth requires
    a positive, non-percent baseline. Rolling TTM comparisons label window overlap.
    as_of must include a UTC offset, cannot be future, and bounds public fact availability.
    created_at records actual registration; a historical as_of does not prove prior commitment.
    Rules are caller assertions. Unverified inputs remain unverified, regardless of status.
    """
    return _thesis_call("create_thesis", entity_id=entity_id, title=title, hypothesis=hypothesis,
                        assumptions=assumptions, as_of=as_of)


@tracked_tool("theses")
def evaluate_thesis(thesis_id: str, observations: list[dict], as_of: str) -> dict:
    """Append an evidence-backed 'what changed?' checkpoint for an owned thesis.

    observations: [{assumption_id,fact_id}], at most one per assumption, max20. Inputs are
    already stored financial facts, never invented/automatically downloaded observations.
    Omitted, unknown, future, incompatible or unavailable evidence becomes unknown; it
    cannot become a passing assumption. Each report shows met/breached/unknown, exact
    arithmetic, sources, coverage, new breaches, recoveries and evidence that became unknown.
    Growth/difference compare with the immutable saved baseline, not the last checkpoint.
    Repeating identical observations/as_of returns the original checkpoint. New checkpoints
    advance as_of; stale periods/revisions cannot overwrite newer observations. This is an
    on-demand check of selected rules, not an investment recommendation or proactive alert.
    """
    return _thesis_call("evaluate_thesis", thesis_id=thesis_id, observations=observations, as_of=as_of)


@tracked_tool("theses")
def get_thesis(thesis_id: str, history_limit: int = 3) -> dict:
    """Retrieve the owner's saved thesis, latest report and last 1-10 checkpoints (default3).

    Includes total_checkpoints and history_truncated. Sources, fact IDs, assumptions and
    server-created timestamps preserve how each reported breach/recovery was calculated.
    Unknown or foreign thesis IDs return the same not-found result.
    """
    return _thesis_call("get_thesis", thesis_id=thesis_id, history_limit=history_limit)


@tracked_tool("theses")
def list_theses(limit: int = 20) -> dict:
    """List the authenticated owner's thesis summaries, newest registered first; limit1-100."""
    return _thesis_call("list_theses", limit=limit)


def _desk_call(surface: str, method: str, **kwargs) -> dict:
    owner = authenticated_owner.get()
    if not owner:
        return {"error": "Authentication required for company research", "code": "authentication_required"}
    import json
    import sqlite3
    from pydantic import ValidationError
    from quant_brain.core.financial_facts import FactContractError
    from quant_brain.core.fact_store import FactStoreError
    from quant_brain.core.thesis_runtime import get_thesis_service
    from quant_brain.core.thesis_service import ThesisStoreError
    try:
        encoded = json.dumps(kwargs, allow_nan=False).encode()
        if len(encoded) > (8 * 1024 * 1024 if method in {"ingest_company_filings","preprocess_filing"} else 64 * 1024):
            raise ValueError("company research request exceeds its size limit")
        path = get_thesis_service().store.path
        if surface == "financials":
            from quant_brain.core.company_financials import CompanyFinancials
            service = CompanyFinancials(path)
        elif surface == "analytics":
            from quant_brain.core.research_analytics import ResearchAnalytics
            service = ResearchAnalytics(path)
        elif surface == "documents":
            from quant_brain.core.filing_documents import FilingDocuments
            service = FilingDocuments(path)
        elif surface == "rules":
            from quant_brain.core.rule_sets import RuleSets
            service = RuleSets(path)
        elif surface == "workflows":
            from quant_brain.core.workflows import Workflows
            service = Workflows(path)
        elif surface == "operations":
            from quant_brain.core.selfhost_status import SelfhostStatus
            service = SelfhostStatus(path)
        else:
            from quant_brain.core.filing_monitor import FilingMonitor
            service = FilingMonitor(path)
        result = getattr(service, method)(owner, **kwargs)
        if method == "get_company_financials":
            result["total_rows"] = len(result["rows"])
            result["rows"] = result["rows"][:200]
            result["rows_truncated"] = result["total_rows"] > len(result["rows"])
        return result
    except FactContractError as exc:
        return {"error": exc.message, "code": exc.code}
    except ValidationError:
        return {"error": "Invalid company research fields; check period, source and unit requirements", "code": "invalid_input"}
    except ValueError as exc:
        return {"error": str(exc)[:800], "code": "invalid_input"}
    except (FactStoreError, ThesisStoreError, sqlite3.Error, OSError) as exc:
        if getattr(exc,'code',None)=='archive_capacity_exceeded':
            return {'error':'Local archive capacity exceeded; retained evidence was preserved. Review archive usage and local storage settings.','code':'archive_capacity_exceeded'}
        _fact_logger.warning("company research storage failure in %s", method, exc_info=True)
        return {"error": "Research storage is unavailable or unreadable", "code": "storage_unavailable"}
    except Exception:
        _fact_logger.exception("company research failed in %s", method)
        return {"error": "Company research unavailable; stored evidence was not replaced", "code": "research_unavailable"}


@tracked_tool("company_research")
def get_company_financials(entity_id: str, as_of: str, basis: str = "consolidated", currency: str | None = None) -> dict:
    """Read stored annual/quarterly financials, aligned QoQ/YoY changes and derived TTM.

    Requires QUANT_THESIS_ENABLED=1. Facts are owner-scoped and available by an aware,
    nonfuture as_of. Same-period revisions are selected by availability; ambiguous
    definitions/currencies are refused. TTM needs four contiguous additive quarters;
    EPS, percentages and balances are never summed. Derived values retain source IDs.
    Returns up to 200 rows and explicit truncation metadata. No provider fetch occurs.
    """
    return _desk_call("financials", "get_company_financials", entity_id=entity_id, as_of=as_of, basis=basis, currency=currency)


@tracked_tool("company_research")
def ingest_company_filings(documents: list[dict], as_of: str) -> dict:
    """Save all available supported facts from 1-3 filings, then update matching owned theses.

    Use the existing analyze_filings document schema: official HTTPS URL or content_base64,
    market/entity identity, known available_at, optional pages/basis and SEC accession.
    SEC JSON/inline XBRL supports quarterly/YTD/annual facts. Indian PDFs support
    bounded explicit interim headings; ambiguous tables are refused. Originals are retained.
    Refused/unsupported evidence is never replaced with guessed values. No paid model.
    Returns imports, updated_fact_ids, thesis_updates and source warnings.
    """
    return _desk_call("monitor", "ingest_company_filings", documents=documents, as_of=as_of)


@tracked_tool("company_research")
def sync_company_filings(entity_id: str, as_of: str | None = None, max_filings: int = 8,
                         allow_cached: bool = False, max_cache_age_hours: int = 24) -> dict:
    """Sync recent US SEC filings and independently configured US/Indian official documents.

    entity_id is US:########## (CIK). Requires operator QUANT_SEC_USER_AGENT identification.
    Uses public SEC submissions/companyfacts plus configured official report links;
    max_filings 1-12, default8. Uses
    conservative filed-date availability and as_of; older submissions files, custom tags
    and unsupported issuers remain explicit gaps. Configured links do not discover
    new URLs automatically. No NSE scraping or paid feeds. allow_cached defaults false;
    opt-in copies up to max_cache_age_hours old (1-8760) cannot add facts/checkpoints.
    Configured RSS/Atom feeds discover new report URLs. Omit as_of for a live refresh;
    explicit historical cutoffs exclude reports first observed after that cutoff.
    Existing facts survive provider failures. Repeated unchanged imports are idempotent.
    """
    return _desk_call("monitor", "sync_company_filings", entity_id=entity_id, as_of=as_of, max_filings=max_filings,
                      allow_cached=allow_cached, max_cache_age_hours=max_cache_age_hours)


@tracked_tool("company_research")
def configure_filing_sources(entity_id: str, documents: list[dict]) -> dict:
    """Save zero to four reviewed official report links for the authenticated owner.

    documents use the filing schema with url, market, matching entity_id, entity_name,
    known available_at, expected_period_end and optional accession/pages/basis.
    PDF currency_hint is an explicit caller-confirmed INR/USD unit for unreadable
    graphical labels and remains warned as such. No content_base64. Empty
    list removes configured links. Allowed domains are reviewed in filing_fetch.py;
    private/unreviewed URLs are refused. Caller-selected links are bounded document
    coverage, not automatic issuer-wide discovery. No fetch occurs in this call.
    """
    return _desk_call("monitor", "configure_filing_sources", entity_id=entity_id, documents=documents)


@tracked_tool("company_research")
def get_filing_source_status(entity_id: str) -> dict:
    """Read owned source configuration, last attempts, last live check and reported periods.

    Distinguishes live_checked, checked_no_updates, partial, cached_only and failed. Download recency is
    separate from publication time and latest stored financial period; none proves
    every issuer disclosure was discovered. Does not fetch or update financial facts.
    """
    return _desk_call("monitor", "get_filing_source_status", entity_id=entity_id)


@tracked_tool("company_research")
def get_filing_original(entity_id: str, archive_id: str) -> dict:
    """Verify the owner's retained original hash and return bounded provenance metadata.

    Includes byte_count and retrieval/source context. Upload associations remain
    caller-asserted. Export actual bytes locally with scripts/ops/export_filing_original.py;
    this metadata call never emits a large base64 document or filesystem path.
    """
    return _desk_call("monitor", "get_filing_original", entity_id=entity_id, archive_id=archive_id)


@tracked_tool("company_research")
def watch_company_filings(entity_id: str, thesis_id: str, interval_minutes: int = 60) -> dict:
    """Register an owned US or configured Indian issuer thesis for 15-10080 minute checks.

    Registration persists a watch, not a background thread. Run scripts/ops/monitor_filings.py
    or call poll_filing_watches from your scheduler. Updates appear in thesis history and
    watch results. This does not send Telegram/email messages or execute broker actions.
    """
    return _desk_call("monitor", "watch_company_filings", entity_id=entity_id, thesis_id=thesis_id, interval_minutes=interval_minutes)


@tracked_tool("company_research")
def poll_filing_watches(as_of: str | None = None) -> dict:
    """Claim and check at most three due owned watches; leases prevent duplicate workers.

    Existing research is preserved on failures; results include safe errors and next due
    times are retained by list_filing_watches. Local worker provides recurring polling.
    """
    return _desk_call("monitor", "poll_filing_watches", as_of=as_of)


@tracked_tool('company_research')
def configure_filing_feed(entity_id: str, entity_name: str, market: str, feed_url: str,
                          basis: str | None = None, currency_hint: str | None = None,
                          feed_timezone: str | None = None, enabled: bool = True) -> dict:
    """Configure an owned reviewed official RSS/Atom feed to discover new report URLs.

    market IN/US, full issuer name and canonical issuer ID required. Timezone is an
    explicit source-format setting for feeds without offsets, e.g. Asia/Kolkata
    for NSE RSS. First-observed content dates prevent historical lookahead. Missing
    dates/identity/unsupported entries remain needs_review. enabled=false removes
    this issuer's feed configuration; retained facts and observations remain.
    """
    return _desk_call('monitor','configure_filing_feed',entity_id=entity_id,entity_name=entity_name,
                     market=market,feed_url=feed_url,basis=basis,currency_hint=currency_hint,
                     feed_timezone=feed_timezone,enabled=enabled)


@tracked_tool('company_research')
def list_filing_feeds(entity_id: str | None = None) -> dict:
    """Read the authenticated owner's configured discovery feeds; no network access."""
    return _desk_call('monitor','list_filing_feeds',entity_id=entity_id)


@tracked_tool('company_research')
def discover_company_filings(entity_id: str) -> dict:
    """Read an owned RSS/Atom feed and retain first-seen observations, without writing financial facts.

    Returns bounded candidates, review-required entries, source/publication metadata
    and coverage/truncation. Feed and issuer association are checked; actual financial
    document identity, units and periods are validated during sync_company_filings.
    """
    return _desk_call('monitor','discover_company_filings',entity_id=entity_id)


@tracked_tool('company_research')
def register_listings(listings: list[dict]) -> dict:
    """Register 1–100 owned local listing assertions without downloading a directory.

    Each item requires exchange (NSE/NYSE/NASDAQ), symbol, entity_id (IN:key or
    US:ten-digit-CIK) and security_type=EQUITY. Optional name, currency, source_url,
    security_id and share_class. No provider permission or verification is implied.
    Local facts and imported filings work independently of optional market data.
    """
    from quant_brain.core.market_identity import ListingStore
    from quant_brain.core.thesis_runtime import get_thesis_service
    try:
        return ListingStore(get_thesis_service().store.path).register_local(authenticated_owner.get(), listings)
    except ValueError as exc:
        return {"error": str(exc), "code": "invalid_input"}


@tracked_tool('company_research')
def register_companies(companies: list[dict]) -> dict:
    """Atomically register 1-100 {entity_id,entity_name,market} issuers in the owner's catalog.

    At most 500 registered issuers. Registration is metadata, not financial coverage;
    importing supported reports populates facts. No universe or market data is invented.
    """
    return _desk_call('monitor','register_companies',companies=companies)


@tracked_tool('company_research')
def search_companies(query: str = '', limit: int = 50, offset: int = 0, as_of: str | None = None) -> dict:
    """Search the owned issuer catalog with bounded pages and explicit fact readiness.

    limit1-100, offset0-500. Optional as_of filters financial evidence availability
    and periods. Coverage counts mean registered issuers, never all exchange listings.
    """
    return _desk_call('monitor','search_companies',query=query,limit=limit,offset=offset,as_of=as_of)


@tracked_tool('company_research')
def lookup_listed_companies(market: str, query: str = '', limit: int = 50, offset: int = 0, refresh: bool = False) -> dict:
    """Search fixed official NSE/SEC listing directories with source hashes and pagination.

    market IN/US, limit1-100, offset0-20000. First request/refresh fetches the official
    directory; otherwise searches the owner's archived metadata. SEC requires local
    operator identification. Entries/ticker aliases are listing metadata, not usable
    financial coverage. Select issuers for register_companies and source ingestion.
    Failure fallback is explicitly cached_only; no invented directory rows or facts.
    """
    return _desk_call('monitor','lookup_listed_companies',market=market,query=query,limit=limit,offset=offset,refresh=refresh)


@tracked_tool('company_research')
def screen_universe(rules: list[dict], as_of: str, query: str = '', limit: int = 25, offset: int = 0) -> dict:
    """Screen one page of the owner's catalog using explainable screen_companies rules.

    Follow catalog.next_offset for additional registered issuers. Missing metrics
    remain unknown; source coverage is explicit. No claim of complete exchange data.
    """
    return _desk_call('monitor','screen_universe',rules=rules,as_of=as_of,query=query,limit=limit,offset=offset)


@tracked_tool('company_research')
def preprocess_filing(entity_id: str, content_base64: str | None = None, repair: bool = False, ocr: bool = False,
                      pages: list[int] | None = None, source_url: str | None = None, archive_id: str | None = None) -> dict:
    """Locally repair a PDF or OCR selected pages, retaining original/derived hashes.

    Supply exactly one of content_base64, a reviewed official source_url or owned
    archive_id. URLs/archive references avoid putting full PDF bytes in model context.
    Requires optional PDF libraries/Tesseract and enforced resource controls. Choose
    repair or ocr. OCR text is paginated needs_review material, never automatic facts.
    Passwords are intentionally not MCP arguments: decrypt locally using the secure
    scripts/ops/preprocess_pdf.py --decrypt prompt, then provide the reviewed document.
    """
    return _desk_call('documents','preprocess_filing',entity_id=entity_id,content_base64=content_base64,
                     repair=repair,ocr=ocr,pages=pages,source_url=source_url,archive_id=archive_id)


@tracked_tool('company_research')
def get_preprocessed_filing(processing_id: str, page: int | None = None, offset: int = 0, limit: int = 5000) -> dict:
    """Read owned preprocessing provenance and bounded OCR review text; never PDF bytes.

    Default returns short page previews. Select page and offset for up to 10000
    characters. Original/derived archive IDs and hashes remain linked for inspection.
    """
    return _desk_call('documents','get_preprocessed_filing',processing_id=processing_id,page=page,offset=offset,limit=limit)


@tracked_tool('company_research')
def ingest_preprocessed_filing(processing_id: str, document: dict, as_of: str, reviewed: bool = False) -> dict:
    """Import a retained rewritten PDF only after explicit user review of original/derived documents.

    document contains issuer/market/name/publication/basis metadata, not bytes/URL.
    reviewed=true represents user inspection, not model confidence. OCR-only text
    cannot enter facts automatically; use explicitly reviewed record_fact inputs.
    """
    return _desk_call('documents','ingest_preprocessed_filing',processing_id=processing_id,
                     document=document,as_of=as_of,reviewed=reviewed)


@tracked_tool('company_research')
def get_system_status() -> dict:
    """Read model-neutral capabilities, private database check and the owner's worker health.

    Includes optional PDF dependency presence and SEC identification configured flag,
    never contact values, credentials or filesystem paths. No source/model request.
    """
    return _desk_call('operations','get_system_status')


@tracked_tool("company_research")
def list_filing_watches() -> dict:
    """List only the authenticated owner's filing watches, due dates and last check results."""
    return _desk_call("monitor", "list_filing_watches")


@tracked_tool("company_research")
def screen_companies(entity_ids: list[str], as_of: str, rules: list[dict] | None = None) -> dict:
    """Explain every pass/fail/unknown criterion for 1-25 supplied issuers; no hidden score.

    Omit rules to evaluate against YOUR saved default rule set (recommended; see set_rules).
    Pass rules only for a one-off check that is not saved.

    rules1-20: {id,metric,operator:gte/lte,threshold:decimal string,period:annual/quarterly/
    ttm/instant,basis:consolidated/standalone,currency:optional}. Monetary thresholds use
    currency ones and require explicit currency. Derived metrics include net_margin,
    operating_margin, cash_conversion and revenue_growth_yoy. Source IDs and arithmetic
    accompany results. Only the stored universe is screened; missing facts remain unknown.
    """
    if rules is None:
        return _desk_call("rules", "evaluate", entity_ids=entity_ids, as_of=as_of, name="default", version=None)
    result = _desk_call("analytics", "screen_companies", entity_ids=entity_ids, rules=rules, as_of=as_of)
    if isinstance(result, dict) and "error" not in result:
        from quant_brain.core.rule_sets import ADVICE
        result["rules_note"] = "One-off rules were used and not saved. " + ADVICE
    return result


class _RuleDecision(BaseModel):
    accept: bool = Field(description="Yes makes this the active version of your rules; No discards the change")


class _RuleDeletion(BaseModel):
    accept: bool = Field(description="Yes permanently deletes this rule set and its history; No keeps it unchanged")


def _confirm_rule_draft(result: dict) -> dict:
    """If the client supports it, ask the user directly to accept or reject a proposed rule change."""
    if not isinstance(result, dict) or result.get("status") != "pending_approval":
        return result
    draft, changes = result["draft"], result["changes"]
    if draft["change"] == "delete":
        headline = (f"Quant Brain: PERMANENTLY DELETE your rule set '{draft['name']}' and all {draft['base_version']} of its "
                    "versions? This cannot be undone. Nothing is deleted unless you accept.")
        summary = json.dumps({"delete_rule_set": draft["name"], "rules_removed": changes["removed"],
                              "proposed_by": draft["proposed_by"], "reason": draft["reason"]}, indent=1)[:3000]
        schema = _RuleDeletion
    else:
        headline = "Quant Brain: review this change to your evaluation rules. Nothing changes unless you accept."
        summary = json.dumps({"rule_set": draft["name"], "change": draft["change"], "proposed_by": draft["proposed_by"],
                              "reason": draft["reason"], "added": [i["id"] for i in changes["added"]],
                              "removed": changes["removed"], "changed": {c["id"]: c["fields"] for c in changes["changed"]}},
                             indent=1)[:3000]
        schema = _RuleDecision
    answer = _ask_user(headline + "\n" + summary, schema)
    if answer is None or getattr(answer, "action", None) == "cancel":
        return result  # stays pending; the assistant must ask the user
    decision = "accept" if answer.action == "accept" and answer.data is not None and answer.data.accept is True else "reject"
    return _desk_call("rules", "decide", draft_id=draft["id"], decision=decision, decided_via="user_dialog")


@tracked_tool("company_research")
def set_rules(rules: list[dict], name: str = "default", note: str | None = None, reason: str | None = None,
              proposed_by: Literal["user", "assistant"] = "user") -> dict:
    """Propose creating or replacing YOUR rule set. Creates a draft; nothing changes until the user accepts it.

    Items: {id, label?, tier?: must|nice, metric, operator: gte|lte, threshold: decimal string,
    period: annual|quarterly|ttm|instant, basis?, currency?} or groups {id, label?, tier?, all_of|any_of: [items]}.
    Use proposed_by="assistant" when you suggested the rules, with a short reason. Never choose thresholds silently.
    """
    return _confirm_rule_draft(_desk_call("rules", "set_rules", name=name, rules=rules, note=note, reason=reason,
                                          proposed_by=proposed_by))


@tracked_tool("company_research")
def add_rules(rules: list[dict], name: str = "default", note: str | None = None, reason: str | None = None,
              proposed_by: Literal["user", "assistant"] = "user") -> dict:
    """Propose adding new rules (new ids only) to your rule set; creates a draft for the user to accept."""
    return _confirm_rule_draft(_desk_call("rules", "add_rules", name=name, rules=rules, note=note, reason=reason,
                                          proposed_by=proposed_by))


@tracked_tool("company_research")
def update_rules(changes: list[dict] | None = None, remove_ids: list[str] | None = None, name: str = "default",
                 note: str | None = None, reason: str | None = None,
                 proposed_by: Literal["user", "assistant"] = "user") -> dict:
    """Propose changing top-level rules by id (e.g. {id, threshold}) and/or removing them; creates a draft."""
    return _confirm_rule_draft(_desk_call("rules", "update_rules", name=name, changes=changes, remove_ids=remove_ids,
                                          note=note, reason=reason, proposed_by=proposed_by))


@tracked_tool("company_research")
def delete_rules(rule_ids: list[str], name: str = "default", note: str | None = None, reason: str | None = None,
                 proposed_by: Literal["user", "assistant"] = "user") -> dict:
    """Propose deleting specific top-level rules from your rule set; creates a draft for the user to accept."""
    return _confirm_rule_draft(_desk_call("rules", "delete_rules", name=name, rule_ids=rule_ids, note=note, reason=reason,
                                          proposed_by=proposed_by))


@tracked_tool("company_research")
def delete_rule_set(name: str, note: str | None = None, reason: str | None = None,
                    proposed_by: Literal["user", "assistant"] = "user") -> dict:
    """Propose deleting a whole rule set and its history; nothing is deleted until the user accepts."""
    return _confirm_rule_draft(_desk_call("rules", "delete_rule_set", name=name, note=note, reason=reason,
                                          proposed_by=proposed_by))


@tracked_tool("company_research")
def accept_rules(draft_id: str) -> dict:
    """Make a pending rule draft the active version. Call ONLY after the user explicitly accepted it."""
    return _desk_call("rules", "decide", draft_id=draft_id, decision="accept",
                      decided_via="assistant_reported_user_approval")


@tracked_tool("company_research")
def reject_rules(draft_id: str, reason: str | None = None) -> dict:
    """Discard a pending rule draft; the active rules stay unchanged."""
    return _desk_call("rules", "decide", draft_id=draft_id, decision="reject",
                      decided_via="assistant_reported_user_approval", reason=reason)


@tracked_tool("company_research")
def get_rules(name: str | None = None, version: int | None = None) -> dict:
    """List your rule sets, or read one (latest or a specific version) with its change history."""
    return _desk_call("rules", "get_rules", name=name, version=version)


@tracked_tool("company_research")
def evaluate_with_rules(entity_ids: list[str], as_of: str, name: str = "default", version: int | None = None,
                        rule_ids: list[str] | None = None) -> dict:
    """Evaluate 1-25 companies ONLY against your saved rules; names the rule set, version and hashes used.

    Each criterion is pass, fail or unknown with values and source fact IDs. A company passes only if every
    must rule passes. rule_ids runs only those top-level rules. With no saved rules, a starter draft is prepared
    for the user to accept or edit. Same rules, companies and cutoff always give the same answer. Not a recommendation.
    """
    return _desk_call("rules", "evaluate", entity_ids=entity_ids, as_of=as_of, name=name, version=version, rule_ids=rule_ids)


@tracked_tool("company_research")
def save_workflow(definition: dict, name: str, note: str | None = None) -> dict:
    """Save (or create the next version of) YOUR research workflow: companies, rule set and steps.

    definition: {description?, companies: [1-25 issuer IDs], rule_set: "default", rule_version?: int,
    steps: [{type: load_history, max_documents?}, {type: financials}, {type: evaluate_rules},
    {type: compare_peers, metrics?, period?}, {type: theses}]}. Each step type at most once, run in order.
    """
    return _desk_call("workflows", "save_workflow", name=name, definition=definition, note=note)


@tracked_tool("company_research")
def get_workflows(name: str | None = None, version: int | None = None) -> dict:
    """List your saved workflows, or read one (latest or a version) with its run count."""
    return _desk_call("workflows", "get_workflows", name=name, version=version)


@tracked_tool("company_research")
def run_workflow(name: str, as_of: str | None = None) -> dict:
    """Run a saved workflow now and store an immutable report (with versions, hashes and what changed since the last run).

    Steps are deterministic server work; load_history may download permitted NSE documents. No model runs inside.
    """
    return _desk_call("workflows", "run_workflow", name=name, as_of=as_of)


@tracked_tool("company_research")
def get_workflow_runs(name: str, limit: int = 10, run_id: str | None = None) -> dict:
    """List recent runs of a workflow, or read one stored report in full by run_id."""
    return _desk_call("workflows", "get_workflow_runs", name=name, limit=limit, run_id=run_id)


@tracked_tool("company_research")
def compare_peers(entity_ids: list[str], metrics: list[str], as_of: str, period: str = "annual", basis: str = "consolidated", currency: str | None = None) -> dict:
    """Compare 1-25 stored issuers across 1-20 named metrics, retaining sources and periods.

    Warns when reporting windows or currencies differ. No automatic FX conversion,
    unlicensed consensus estimates, ranking or buy/sell judgment is produced.
    """
    return _desk_call("analytics", "compare_peers", entity_ids=entity_ids, metrics=metrics, as_of=as_of, period=period, basis=basis, currency=currency)


@tracked_tool("company_research")
def valuation_scenarios(entity_id: str, base_fact_id: str, shares_outstanding: str, net_debt: str,
                        scenarios: list[dict], as_of: str, cash_flow_basis: str,
                        market_cap: str | None = None, ocf_proxy: bool = False) -> dict:
    """Calculate explicit DCF scenarios and optional reverse-DCF implied growth, using Decimal.

    base_fact_id: positive annual/TTM free_cash_flow fact. Explicit cash_flow_basis fcff
    values the firm then subtracts net debt; fcfe values equity directly. Operating cash
    flow requires ocf_proxy=true and is labelled as lacking capex deductions. Basis,
    shares and net debt are caller assertions, not independently verified.
    scenarios1-9: {name,growth_rate,discount_rate,terminal_growth,years:1-20(default5)}.
    Rates are decimal FRACTIONS: '0.10'=10%; discount must exceed terminal growth.
    Shares/net_debt/optional market_cap are decimal strings in base currency ones.
    Shows projected flows, discounting, terminal values, sensitivity and source; never
    presents scenario assumptions or implied growth as a price forecast.
    """
    return _desk_call("analytics", "valuation_scenarios", entity_id=entity_id, base_fact_id=base_fact_id,
                     shares_outstanding=shares_outstanding, net_debt=net_debt, scenarios=scenarios, as_of=as_of,
                     cash_flow_basis=cash_flow_basis, market_cap=market_cap, ocf_proxy=ocf_proxy)


@tracked_tool("company_research")
def record_guidance(entity_id: str, metric: str, period_start: str, period_end: str, lower: str, upper: str,
                    kind: str, scale: str, currency: str | None, basis: str, source: dict, statement: str, as_of: str) -> dict:
    """Save a sourced, caller-selected guidance range; never overwrite an earlier statement.

    source={snapshot:SourceSnapshot object,locator:string}; known published_at<=as_of
    required. Source identity and management attribution remain unverified assertions.
    Bounds are decimal strings with explicit monetary/percent/ratio kind, scale and
    currency. Comparisons require an exact annual/quarterly target period and basis.
    Save revised guidance as another record; created_at preserves actual registration.
    """
    return _desk_call("analytics", "record_guidance", entity_id=entity_id, metric=metric, period_start=period_start,
                     period_end=period_end, lower=lower, upper=upper, kind=kind, scale=scale, currency=currency,
                     basis=basis, source=source, statement=statement, as_of=as_of)


@tracked_tool("company_research")
def review_guidance(entity_id: str, as_of: str) -> dict:
    """Compare each owned guidance record with matching reported results as of the cutoff.

    Returns met/missed/unknown/not_due, ranges, exact normalized actuals and sources.
    Mismatched units, periods, missing/future actuals remain explicit. Meeting selected
    guidance does not establish management honesty or investment quality.
    """
    return _desk_call("analytics", "review_guidance", entity_id=entity_id, as_of=as_of)



# Market wrappers use the same guard and explicit policy as compatibility tools.
from quant_brain.mcp.market_tools import register_market_tools
globals().update(register_market_tools(tracked_tool))

if __name__ == "__main__":
    import uvicorn

    from quant_brain.mcp.http import main
    main()
