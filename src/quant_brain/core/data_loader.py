from quant_brain.core.symbols import equity_scope_error
import contextvars
import re
import time
import warnings
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import datetime, timezone

import yfinance as yf
import pandas as pd
from yfinance.exceptions import YFTickerMissingError


warnings.filterwarnings(
 "ignore",
 message=r"YF\.download\(\) has changed argument auto_adjust default to True",
 category=UserWarning,
)

# Every period string yfinance's download() accepts. Everything in this
# codebase was previously hardcoded to "2y" with no way for a caller to ask
# for a longer or shorter window; validating here gives every entry point
# (indicators, backtests, portfolio optimization) a consistent, clear error
# instead of a confusing empty-data failure from yfinance.
VALID_PERIODS = {"1d", "5d", "1mo", "3mo", "6mo", "1y", "2y", "5y", "10y", "ytd", "max"}

# error_type on error dicts returned here. A key is only present when the failure is classified.
#   "provider_error" a failure to obtain an answer: download() raised, or the probe raised anything
#                    other than a yfinance missing-ticker/prices/timezone reply (network, timeout,
#                    rate limit, Yahoo outage, odd response, or any other unexpected exception),
#                    or the probe did not answer within its time limit.
#   "no_data"        the provider answered with nothing usable: the probe found no rows, or yfinance
#                    reported the ticker, prices or timezone as missing. This is also where an
#                    ambiguous reply lands, such as an auth/crumb reply that yfinance reports as
#                    not-found; it cannot be told apart from an unknown symbol here.
#   "invalid_input"  the request itself is malformed (wrong type, unknown period); no provider call.
# When the probe budget is spent before a ticker is probed, its error carries no error_type at all.
NO_DATA = "no_data"
PROVIDER_ERROR = "provider_error"
INVALID_INPUT = "invalid_input"

# yf.download() swallows per-ticker exceptions (network, timeout, rate limit) and returns an
# empty frame, so an empty download is never taken at face value: _probe_empty() makes one
# history() call that raises those failures instead of logging them.
_PROBE_TIMEOUT = 10       # seconds, passed to yfinance's own request timeout
_PROBE_HARD_TIMEOUT = 20  # wall-clock bound on one probe; a hang is classified provider_error
_PROBE_BUDGET = 30        # wall-clock bound on all probes of one public call (shared across fallbacks)

_budget_var: contextvars.ContextVar = contextvars.ContextVar("probe_budget", default=None)


class _ProbeBudget:
	def __init__(self, seconds: float):
		self._deadline = time.monotonic() + seconds

	def remaining(self) -> float:
		return self._deadline - time.monotonic()


class FetchError(str):
	"""Error text from a failed fetch, carrying its error_type (None when unclassified).

	It is a plain str, so callers that compare or display the error keep working;
	code that needs the classification reads ``.error_type``. __reduce__ keeps the
	attribute through copy, deepcopy and pickle.
	"""

	def __new__(cls, message: str, error_type=None):
		obj = super().__new__(cls, message)
		obj.error_type = error_type
		return obj

	def __reduce__(self):
		return (FetchError, (str(self), self.error_type))


def _tz_naive(frame: pd.DataFrame) -> pd.DataFrame:
	"""Drop the zone from a probe frame so it matches yf.download's naive daily index.

	Daily bars are stamped at the exchange's local midnight, so dropping the zone keeps the
	trading date. Converting to UTC would move dates back a day for markets east of UTC.
	"""
	index = frame.index
	if isinstance(index, pd.DatetimeIndex) and index.tz is not None:
		frame = frame.copy()
		frame.index = index.tz_localize(None)
	return frame


def _valid_close(series: pd.Series) -> pd.Series:
	"""Equity closes must be finite and positive; missing bars are never filled."""
	values = pd.to_numeric(series, errors="coerce")
	return values.where(values.gt(0) & values.lt(float("inf")))


def _clean_price_frame(frame: pd.DataFrame) -> pd.DataFrame:
	if "Close" not in frame.columns or not isinstance(frame["Close"], pd.Series):
		raise ValueError("unexpected response without one Close column")
	close = _valid_close(frame["Close"])
	valid = close.notna()
	if not valid.any():
		raise ValueError("provider returned rows but no finite positive closing prices")
	result = frame.loc[valid].copy()
	result["Close"] = close.loc[valid]
	prior = frame.attrs.get("price_quality", {})
	result.attrs["price_quality"] = {
	 "policy": "finite_positive_equity_close_no_fill_v1",
	 "dropped_close_rows": int((~valid).sum()) + prior.get("dropped_close_rows", 0),
	 "last_valid_bar": str(result.index[-1]),
	 "scope": "Closing-price validity only; exchange-session completeness is not established",
	}
	return result


def _history_probe(symbol: str, period: str, interval: str) -> pd.DataFrame:
 # raise_errors=True makes yfinance raise instead of logging. The flag is deprecated in favour
 # of a process-wide config switch, which would change behaviour for other threads, so the
 # deprecation warning is silenced for this call only.
	with warnings.catch_warnings():
		warnings.simplefilter("ignore", DeprecationWarning)
		return yf.Ticker(symbol).history(
		 period=period, interval=interval, auto_adjust=True, actions=False,
		 timeout=_PROBE_TIMEOUT, raise_errors=True,
		)


def _probe_empty(symbol: str, period: str, interval: str):
	"""Classify one ticker whose yf.download() came back empty. Makes at most one history() call.

	Returns (frame, None, "") when the probe found rows, with the index made tz-naive like a
	normal download. Otherwise returns (None, error_type, reason), where error_type is None when
	the probe was not run or was cut short by the shared budget. Never raises.
	"""
	budget = _budget_var.get() or _ProbeBudget(_PROBE_BUDGET)
	remaining = budget.remaining()
	if remaining <= 0:
		return None, None, "not probed: the probe time budget for this call is spent"
	limit = min(_PROBE_HARD_TIMEOUT, remaining)
	executor = ThreadPoolExecutor(max_workers=1)
	try:
		frame = executor.submit(_history_probe, symbol, period, interval).result(timeout=limit)
		if frame is None or frame.empty:
			return None, NO_DATA, "no rows returned"
		if "Close" not in frame.columns:
			return None, PROVIDER_ERROR, "unexpected response without a Close column"
		return _tz_naive(_clean_price_frame(frame)), None, ""
	except FutureTimeout:
		if limit < _PROBE_HARD_TIMEOUT:
			return None, None, "not confirmed: the probe time budget ran out"
		return None, PROVIDER_ERROR, "no response from the provider within the time limit"
	except YFTickerMissingError as exc:
		return None, NO_DATA, str(exc)
	except Exception as exc:  # transport, rate limit, Yahoo outage or anything unexpected
		return None, PROVIDER_ERROR, str(exc) or type(exc).__name__
	finally:
		executor.shutdown(wait=False, cancel_futures=True)


def fetch_stock_data(ticker: str, period: str = "2y", interval: str = "1d"):
	"""
	Fetches data from yfinance.
	Handles US stocks (AAPL) and Indian stocks (RELIANCE.NS).

	On failure returns a dict with "error" and, when classified, "error_type" (see the constants above).
	"""
	if not isinstance(ticker, str):
		return {"error": "Ticker must be a string.", "error_type": INVALID_INPUT}
	refusal = equity_scope_error(ticker)
	if refusal:
		return refusal
	if period not in VALID_PERIODS:
		return {
		 "error": (
		  f"Invalid period '{period}'. Must be one of: "
		  f"{', '.join(sorted(VALID_PERIODS))}."
		 ),
		 "error_type": INVALID_INPUT,
		}

	try:
	 # Standardize ticker: if it's a common Indian name without suffix,
	 # we can't guess .NS or .BO, so we rely on the Agent/User to provide it.
	 # But we will strip whitespace and uppercase it.
		ticker = ticker.strip().upper()

		# auto_adjust=True: "Close" (and OHLC proportionally) reflects dividends
		# and splits. Every consumer in this codebase reads df["Close"] directly
		# (nothing references "Adj Close"), so this makes every downstream
		# return/Sharpe/alpha figure dividend-inclusive at no other cost. With
		# auto_adjust=False, a stock's true total return was silently understated
		# by its dividend yield (measured: 8.91pp on XLE over 2 years).
		data = yf.download(
		 ticker,
		 period=period,
		 interval=interval,
		 progress=False,
		 auto_adjust=True,
		)

		if data.empty:
		 # download() may have swallowed a transport failure, so ask the provider once more.
			probed, failure, reason = _probe_empty(ticker, period, interval)
			if probed is None:
				if failure == NO_DATA:
					return {
					 "error": f"No data found for ticker '{ticker}'. Check if the symbol is correct (e.g., .NS for Indian stocks).",
					 "error_type": NO_DATA,
					}
				if failure == PROVIDER_ERROR:
					return {"error": f"Failed to fetch data for {ticker}: {reason}", "error_type": PROVIDER_ERROR}
				return {"error": f"No price data could be confirmed for '{ticker}' ({reason})."}
			data = probed

  # Ensure column names are clean (yfinance sometimes returns MultiIndex)
		if isinstance(data.columns, pd.MultiIndex):
			data.columns = data.columns.get_level_values(0)

		data = _clean_price_frame(data)
		data.attrs.update(resolved_ticker=ticker, retrieved_at=datetime.now(timezone.utc).isoformat())
		return data
	except Exception as e:
		return {"error": f"Failed to fetch data for {ticker}: {str(e)}", "error_type": PROVIDER_ERROR}


def _normalize_tickers(tickers) -> list[str]:
	"""Split and upper-case tickers the way yfinance does: "TCS.NS, infy.ns" -> ["TCS.NS", "INFY.NS"].

	Raises TypeError for anything other than a string or a list/tuple/set of strings.
	"""
	if isinstance(tickers, str):
		items = [tickers]
	elif isinstance(tickers, (list, tuple, set)):
		items = list(tickers)
	else:
		raise TypeError("tickers must be a string or a list of strings")
	normalized: list[str] = []
	for item in items:
		if not isinstance(item, str):
			raise TypeError("tickers must be a string or a list of strings")
		for part in re.split(r"[,\s]+", item.strip().upper()):
			if part and part not in normalized:
				normalized.append(part)
	return normalized


def fetch_multi_data(tickers: list, period: str = "2y"):
	"""Fetches multiple tickers for portfolio optimization.

	Returns a DataFrame of closes with one column per requested ticker, in request order.
	A ticker without rows (after the per-ticker probe) stays as an all-NaN column; its error type
	is listed in ``df.attrs["ticker_error_types"]`` ("no_data" or "provider_error"), or in
	``df.attrs["unclassified_tickers"]`` when the probe budget was spent before it was probed.
	If no ticker has rows, returns an error dict with "error" and, when classified, "error_type".
	"""
	try:
		requested = _normalize_tickers(tickers)
	except TypeError:
		return {"error": "Tickers must be a string or a list of ticker strings.", "error_type": INVALID_INPUT}
	refusal = equity_scope_error(tickers) or equity_scope_error(requested)
	if refusal:
		return refusal
	if not requested:
		return {"error": "No tickers were provided.", "error_type": INVALID_INPUT}

	token = _budget_var.set(_ProbeBudget(_PROBE_BUDGET))
	try:
		return _assemble_multi(requested, period)
	except Exception as e:  # nothing escapes this public function
		return {"error": f"Failed to fetch data for the provided list of tickers: {e}", "error_type": PROVIDER_ERROR}
	finally:
		_budget_var.reset(token)


def _assemble_multi(requested: list[str], period: str):
	try:
		raw = yf.download(requested, period=period, progress=False, auto_adjust=True)
		# Check emptiness before selecting "Close": an empty download has no such column.
		closes = raw["Close"] if not raw.empty else None
	except Exception as e:
		return {"error": str(e), "error_type": PROVIDER_ERROR}

	columns: dict[str, pd.Series] = {}
	if isinstance(closes, pd.DataFrame):
		for ticker in requested:
			if ticker in closes.columns and _valid_close(closes[ticker]).notna().any():
				columns[ticker] = _valid_close(closes[ticker])

	failures: dict[str, tuple] = {}
	for ticker in requested:
		if ticker in columns:
			continue
  # download() swallowed this ticker's outcome; one probe decides between no_data and a failure.
		probed, failure, reason = _probe_empty(ticker, period, "1d")
		if probed is not None:
			columns[ticker] = probed["Close"]
		else:
			failures[ticker] = (failure, reason)

	if not columns:
		types = {failure for failure, _ in failures.values()}
		detail = "; ".join(f"{t}: {r}" for t, (_, r) in failures.items())
		if PROVIDER_ERROR in types:
			return {"error": f"Failed to fetch data for the provided list of tickers: {detail}",
			  "error_type": PROVIDER_ERROR}
		if None in types:  # an unprobed ticker could be an outage, so no label is claimed
			return {"error": f"No data could be confirmed for the provided list of tickers: {detail}"}
		return {"error": "No data found for the provided list of tickers.", "error_type": NO_DATA}

	result = pd.DataFrame({t: columns.get(t, pd.Series(dtype=float)) for t in requested})
	result.attrs.update(
	 ticker_error_types={t: f for t, (f, _) in failures.items() if f is not None},
	 unclassified_tickers={t: r for t, (f, r) in failures.items() if f is None},
	)
	return result


def _fetch_with_resolution(ticker: str, period: str = "2y", interval: str = "1d"):
	"""Try `ticker` as-is, then `<ticker>.NS` for unsuffixed Indian tickers.

	Returns (dataframe_or_none, error_or_none, resolved_ticker). resolved_ticker
	is the symbol that actually returned data (e.g. "RELIANCE" -> "RELIANCE.NS"),
	or the normalized input symbol if nothing resolved. The error, when present,
	is a FetchError whose error_type reflects the attempts: a provider failure on
	the fallback symbol is never masked by a "no_data" from the first symbol. Both
	attempts share one probe budget.
	"""
	if not isinstance(ticker, str):
		return None, FetchError("Ticker must be a string.", INVALID_INPUT), ticker
	refusal = equity_scope_error(ticker)
	if refusal:
		return None, FetchError(refusal["error"], refusal["error_type"]), ticker
	token = _budget_var.set(_ProbeBudget(_PROBE_BUDGET))
	try:
		ticker = ticker.strip().upper()
		df = fetch_stock_data(ticker, period=period, interval=interval)
		if isinstance(df, dict) and "error" in df:
			primary = FetchError(df["error"], df.get("error_type"))
			if not ticker.endswith((".NS", ".BO")):
				indian_ticker = f"{ticker}.NS"
				df2 = fetch_stock_data(indian_ticker, period=period, interval=interval)
				if not isinstance(df2, dict):
					return df2, None, indian_ticker
				if df2.get("error_type") == PROVIDER_ERROR and primary.error_type != PROVIDER_ERROR:
					return None, FetchError(df2["error"], PROVIDER_ERROR), ticker
			return None, primary, ticker
		return df, None, ticker
	except Exception as e:  # nothing escapes the fetch helpers
		return None, FetchError(f"Failed to fetch data for {ticker}: {e}", PROVIDER_ERROR), ticker
	finally:
		_budget_var.reset(token)


def fetch_data(ticker: str, period: str = "2y", interval: str = "1d"):
	"""Fetches data and auto-tries .NS for unsuffixed Indian tickers.

	Returns tuple: (dataframe_or_none, error_or_none)
	"""
	df, err, _resolved = _fetch_with_resolution(ticker, period=period, interval=interval)
	return df, err


def resolve_ticker(ticker: str, period: str = "2y", interval: str = "1d"):
	"""Like fetch_data, but also returns which symbol actually resolved.

	Use this instead of fetch_data whenever the resolved ticker is used as a
	dict key or fed into logic that depends on the symbol (e.g. inferring a
	benchmark index from a ".NS"/".BO" suffix). Using fetch_data's raw input
	ticker for that purpose silently mis-keys unsuffixed Indian tickers
	("RELIANCE" stays "RELIANCE" even though "RELIANCE.NS" is what resolved)
	and leaves case variants ("aapl" vs "AAPL") as distinct keys.

	Returns tuple: (dataframe_or_none, error_or_none, resolved_ticker)
	"""
	return _fetch_with_resolution(ticker, period=period, interval=interval)
