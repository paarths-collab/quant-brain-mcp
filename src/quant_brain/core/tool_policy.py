"""Explicit MCP mutation/network policy shared by public and internal catalogs."""
from mcp.types import ToolAnnotations
from importlib.resources import files
import json

KNOWN_TOOLS = frozenset(json.loads(files("quant_brain.resources").joinpath("tool-catalog.json").read_text())["tools"]) | frozenset({
    "demo_backtest", "backtest_csv", "describe_data_sources",
})

# Include calculations that persist evidence and read-sounding cache/archive
# operations. A tool with optional mutation is a write at catalog level.
WRITE_TOOLS = frozenset({
    "generate_chart_pack", "generate_charts", "plot_charts",
    "register_listings", "price_alert", "start_research", "cancel_research", "record_fact",
    "compare_periods", "calculate_metric", "analyze_filings", "review_filing_earnings",
    "create_thesis", "evaluate_thesis", "ingest_company_filings", "sync_company_filings",
    "configure_filing_sources", "watch_company_filings", "poll_filing_watches",
    "configure_filing_feed", "discover_company_filings", "register_companies",
    "lookup_listed_companies", "preprocess_filing", "ingest_preprocessed_filing", "record_guidance",
    # These reads materialize derived facts or reconcile abandoned jobs.
    "get_company_financials", "screen_companies", "compare_peers", "screen_universe",
    "valuation_scenarios", "review_guidance",
    "get_system_status",
})
DESTRUCTIVE_TOOLS = frozenset({
    "register_listings", "price_alert", "cancel_research", "configure_filing_sources", "configure_filing_feed",
    "watch_company_filings", "register_companies", "lookup_listed_companies",
    # Accepting a delete draft removes rules, so accept is destructive too.
    "delete_rules", "delete_rule_set", "accept_rules",
})
NETWORK_TOOLS = frozenset({
    "generate_optimized_verdict", "get_company_profile", "get_quote", "nse_broker_quote", "get_news",
    "build_trade_plan", "scan_watchlist", "price_alert", "find_sector_stock_pipeline_tool",
    "analyze_sector_intelligence_tool", "generate_chart_pack", "generate_charts", "plot_charts",
    "analyze_momentum", "analyze_technical_levels", "analyze_trend", "analyze_volatility",
    "analyze_volume", "analyze_statistics", "backtest_macd_momentum",
    "backtest_macd_trend_follower", "backtest_mean_reversion_rsi_bb", "backtest_rsi_mean_reversion",
    "backtest_sma_crossover", "backtest_trend_crossover", "backtest_volatility_breakout",
    "start_research", "inspect_filing", "analyze_filings", "review_filing_earnings",
    "ingest_company_filings", "sync_company_filings", "poll_filing_watches",
    "discover_company_filings", "lookup_listed_companies", "preprocess_filing",
})


# Listing search/resolution archives metadata; financial views may materialize facts.
MARKET_WRITES = frozenset(f"{market}_{operation}" for market in ("nse", "us")
                         for operation in ("search_companies", "resolve_company", "discover_company_filings",
                                           "sync_company_filings", "get_company_financials", "get_readiness", "compare_peers"))
# Searches a local engine, downloads permitted NSE pages and stores facts.
# Rule sets are owner state; evaluation can materialize derived facts like screening.
WRITE_TOOLS = WRITE_TOOLS | MARKET_WRITES | {"nse_load_results_history", "nse_import_results_pages",
                                              "set_rules", "add_rules", "update_rules", "delete_rules", "delete_rule_set", "accept_rules",
                                              "reject_rules", "evaluate_with_rules", "save_workflow", "run_workflow"}
NETWORK_TOOLS = NETWORK_TOOLS | frozenset(f"{market}_{operation}" for market in ("nse", "us")
                         for operation in ("search_companies", "resolve_company", "get_quote", "get_history",
                                           "discover_company_filings", "sync_company_filings")) | {"nse_load_results_history", "nse_import_results_pages",
                                                                       "run_workflow", "evaluate_with_rules", "screen_companies"}


def require_policy(name: str) -> None:
    if name not in KNOWN_TOOLS:
        raise ValueError(f"Unclassified MCP tool: {name}")


def annotations_for(name: str) -> ToolAnnotations:
    require_policy(name)
    writes = name in WRITE_TOOLS
    return ToolAnnotations(
        readOnlyHint=not writes, destructiveHint=name in DESTRUCTIVE_TOOLS,
        # Read-only calls have no repeatable mutation. Conservatively do not
        # promise idempotency for writes that may append timestamps/checkpoints.
        idempotentHint=not writes, openWorldHint=name in NETWORK_TOOLS,
    )
