"""Public tools must describe mutations and reject unsupported asset classes."""
import asyncio
import json

import pytest

from quant_brain.core.symbols import is_crypto_symbol
from quant_brain.core.tool_policy import WRITE_TOOLS, DESTRUCTIVE_TOOLS


@pytest.mark.parametrize("symbol", [
    "BTC-USD", " btc-usd ", "ETH/USD", "BTCUSD", "BTCUSDT", "BTC USD",
    "BINANCE:BTCUSDT", "BTC\u2013USD", "DOGE-USD", "NEWCOIN-USD", "BTC-USD.NS", "bitcoin",
])
def test_crypto_forms_rejected_before_any_provider_call(symbol, monkeypatch):
    from quant_brain.core import data_loader
    import quant_brain.mcp.server as server
    import quant_brain.mcp.legacy as main

    def unexpected(*args, **kwargs):
        raise AssertionError("No provider should be called for unsupported assets")

    monkeypatch.setattr(data_loader.yf, "download", unexpected)
    monkeypatch.setattr(data_loader.yf, "Ticker", unexpected)
    monkeypatch.setattr(server, "fetch_data", unexpected)
    monkeypatch.setattr(server, "run_group", unexpected)
    assert is_crypto_symbol(symbol)
    assert data_loader.fetch_stock_data(symbol)["error_type"] == "unsupported_asset_class"
    assert data_loader.fetch_multi_data(["AAPL", symbol])["error_type"] == "unsupported_asset_class"
    frame, error = data_loader.fetch_data(symbol)
    assert frame is None and error.error_type == "unsupported_asset_class"
    assert server.backtest_sma_crossover(symbol)["code"] == "unsupported_asset_class"
    assert server.analyze_volatility(symbol)["code"] == "unsupported_asset_class"
    assert server.generate_optimized_verdict(["AAPL", symbol])["code"] == "unsupported_asset_class"
    assert main.run_generate_optimized_verdict(["AAPL", symbol], 1000)["code"] == "unsupported_asset_class"


@pytest.mark.parametrize("symbol", ["AAPL", "TCS.NS", "RELIANCE", "BRK-B", "^NSEI", "^GSPC", "M&M.NS", "LINK", "SOL"])
def test_equity_and_benchmark_forms_remain_supported(symbol):
    assert not is_crypto_symbol(symbol)


def test_every_public_tool_has_explicit_mutation_and_network_hints():
    import quant_brain.mcp.server as server
    tools = {tool.name: tool for tool in asyncio.run(server.mcp.list_tools())}
    assert set(tools) == set(__import__("json").loads(__import__("importlib.resources", fromlist=["files"]).files("quant_brain.resources").joinpath("tool-catalog.json").read_text())["tools"])
    assert WRITE_TOOLS <= tools.keys()
    for name, tool in tools.items():
        hints = tool.annotations
        assert hints is not None
        assert hints.readOnlyHint is (name not in WRITE_TOOLS)
        assert hints.destructiveHint is (name in DESTRUCTIVE_TOOLS)
        assert isinstance(hints.idempotentHint, bool)
        assert isinstance(hints.openWorldHint, bool)
    for name in ("discover_company_filings", "lookup_listed_companies", "calculate_metric", "compare_periods", "get_company_financials"):
        assert tools[name].annotations.readOnlyHint is False
    assert tools["configure_filing_sources"].annotations.destructiveHint is True
    assert tools["configure_filing_feed"].annotations.destructiveHint is True
    assert tools["get_fact"].annotations.openWorldHint is False
    assert tools["get_quote"].annotations.openWorldHint is True


def test_read_only_mode_blocks_mutations_before_service_access(monkeypatch):
    import quant_brain.mcp.server as server
    monkeypatch.setenv("QUANT_READ_ONLY", "1")
    def unexpected(*args, **kwargs):
        raise AssertionError("Write service must not be called")
    monkeypatch.setattr(server, "_desk_call", unexpected)
    monkeypatch.setattr(server, "_fact_call", unexpected)
    assert server.configure_filing_sources("EXAMPLE", [])["code"] == "read_only_mode"
    assert server.lookup_listed_companies("US")["code"] == "read_only_mode"
    assert server.calculate_metric("ratio", ["a", "b"])["code"] == "read_only_mode"


def test_internal_and_workbench_catalogs_have_complete_hints():
    from quant_brain.mcp.internal import internal_mcp
    from quant_brain.mcp.workbench import mcp
    for application in (internal_mcp, mcp):
        for tool in asyncio.run(application.list_tools()):
            assert tool.annotations.readOnlyHint is True
            assert tool.annotations.destructiveHint is False
            assert tool.annotations.idempotentHint is True
            assert isinstance(tool.annotations.openWorldHint, bool)
    assert all(not tool.annotations.openWorldHint for tool in asyncio.run(mcp.list_tools()))


def test_public_risk_scenario_keeps_arithmetic_without_size_or_order_instructions(monkeypatch):
    import quant_brain.mcp.server as server
    from quant_brain.core import data_loader
    from tests.test_trade_plan import _df
    frame = _df()
    monkeypatch.setattr(data_loader, "resolve_ticker", lambda *args, **kwargs: (frame, None, "AAPL"))
    result = server.build_trade_plan("AAPL", 100_000, 1.0)
    assert result["reference_close"] == round(frame["Close"].iloc[-1], 2)
    assert result["distance_per_unit"] > 0
    assert result["user_risk_budget"] == 1000
    for key in ("shares", "position_value", "targets", "entry", "stop", "max_loss", "invalidation"):
        assert key not in result
    assert "exit without debate" not in json.dumps(result)
    # A tiny user budget still yields research arithmetic, not a prompt to take
    # more risk just because an automatically sized share would be unaffordable.
    small = server.build_trade_plan("AAPL", 1, .01)
    assert "error" not in small and small["user_notional"] == 1


def test_direct_strategy_rejects_crypto_metadata_and_discloses_simulation_units():
    from quant_brain.core.workbench import demo_prices
    from quant_brain.tools.strategies.sma_crossover_bt import run_backtest
    from quant_brain.tools.strategies._backtest import metadata
    frame = demo_prices()
    frame.attrs["resolved_ticker"] = "BTC-USD"
    assert run_backtest(frame, fast=5, slow=20)["error_type"] == "unsupported_asset_class"
    execution = metadata()
    assert execution["annualization_sessions"] == 252
    assert execution["initial_cash"] == 100.0
    assert "fractional" in execution["position_sizing"]
    assert "currency" in execution["expectancy_unit"]


def test_fastmcp_rejects_unlisted_hosts_and_accepts_loopback():
    import quant_brain.mcp.server as server
    from mcp.server.transport_security import TransportSecurityMiddleware
    security = TransportSecurityMiddleware(server.mcp.settings.transport_security)
    assert security.settings.enable_dns_rebinding_protection is True
    assert security._validate_host("127.0.0.1")
    assert security._validate_host("localhost:8000")
    assert not security._validate_host("attacker.example")
    assert not security._validate_host("localhost.attacker.example:8000")
