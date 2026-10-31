"""Pre-job check that a symbol is a real NSE listing, before any model usage is spent.

Three distinct outcomes keep "the provider said no" apart from "we could not ask":
a failed lookup must never be read as a valid symbol, and an outage must not be
reported to the user as a typo.
"""
from __future__ import annotations

from dataclasses import dataclass
import threading
import time
from typing import Callable, Iterable, Mapping, Protocol

VALID = 'valid'
UNKNOWN = 'unknown'
UNAVAILABLE = 'unavailable'


class UnsupportedSymbolError(ValueError):
    """The provider answered and at least one symbol is not an NSE instrument."""
    code = 'unsupported_symbol'

    def __init__(self, symbols):
        self.symbols = list(symbols)
        super().__init__(
            f"Unknown NSE symbol(s): {', '.join(self.symbols)}. Research supports NSE-listed equities "
            'such as RELIANCE.NS or TCS.NS; US and other-market symbols are not supported')


class SymbolCheckUnavailableError(ValueError):
    """Symbols could not be verified (provider failure); no job was started."""
    code = 'symbol_check_unavailable'

    def __init__(self, symbols):
        self.symbols = list(symbols)
        super().__init__(
            f"Could not verify symbol(s) {', '.join(self.symbols)}: market-data provider unavailable; "
            'no research job was started. Retry shortly.')


@dataclass(frozen=True)
class InstrumentCheck:
    symbol: str
    status: str  # VALID, UNKNOWN or UNAVAILABLE
    name: str | None = None


class InstrumentResolver(Protocol):
    def check(self, symbol: str) -> InstrumentCheck:
        """Check one normalized symbol such as ``TCS.NS``. Must not raise."""
        ...


class StaticInstrumentResolver:
    """Fixed symbol universe for tests and offline use; never touches the network."""

    def __init__(self, valid_symbols: Iterable[str]):
        self.valid = {self._normalize(symbol) for symbol in valid_symbols}
        self.calls: list[str] = []

    @staticmethod
    def _normalize(symbol):
        symbol = symbol.strip().upper()
        return symbol if symbol.endswith('.NS') else symbol + '.NS'

    def check(self, symbol):
        self.calls.append(symbol)
        return InstrumentCheck(symbol, VALID if symbol in self.valid else UNKNOWN)


class ProviderUnavailable(Exception):
    """The provider replied, but not with a definitive found / not-found answer."""


_NSE_EXCHANGES = {'NSI', 'NSE'}


def _yahoo_probe(symbol: str, timeout: float) -> Mapping | None:
    """Return ``{'name': ...}`` for a listed NSE symbol, None only on Yahoo's explicit "Not Found".

    Reads the chart endpoint through yfinance's own session instead of Ticker.history():
    with yfinance's default hide_exceptions, history() raises YFTzMissingError for ANY
    chart reply it cannot parse (unknown symbol, but also an auth/crumb 401 or an
    error body), and YFPricesMissingError for recognised-but-barless symbols (halted,
    suspended). Neither exception says which, so they cannot be mapped to "unknown"
    honestly. The metadata block is returned even when there are no bars, so a
    halted listing is still VALID. Anything else (HTTP/JSON failure, other error
    codes, missing metadata) raises, which the resolver maps to UNAVAILABLE.
    """
    from urllib.parse import quote
    from quant_brain.core.optional_yahoo import require_enabled
    require_enabled()
    from yfinance.const import _BASE_URL_
    from quant_brain.core import data_loader

    ticker = data_loader.yf.Ticker(symbol)
    response = ticker._data.get(url=f"{_BASE_URL_}/v8/finance/chart/{quote(symbol, safe='')}",
                                params={'range': '5d', 'interval': '1d'}, timeout=timeout)
    chart = response.json().get('chart')
    if not isinstance(chart, dict):
        raise ProviderUnavailable('unexpected reply shape')
    error = chart.get('error')
    if error:
        # Only Yahoo's explicit not-found code is definitive; auth, throttling
        # or server errors are not evidence that the symbol does not exist.
        if isinstance(error, dict) and str(error.get('code', '')).lower() == 'not found':
            return None
        raise ProviderUnavailable('provider error reply')
    result = chart.get('result')
    meta = result[0].get('meta') if isinstance(result, list) and result and isinstance(result[0], dict) else None
    if not isinstance(meta, dict) or not meta:
        raise ProviderUnavailable('no instrument metadata')
    exchange = str(meta.get('exchangeName') or meta.get('fullExchangeName') or '').upper()
    if not exchange:
        raise ProviderUnavailable('no exchange in metadata')
    if exchange not in _NSE_EXCHANGES:
        return None
    return {'name': meta.get('longName') or meta.get('shortName')}


class YahooNseResolver:
    """Live resolver on the repo's yfinance access. Fails closed and never raises."""

    def __init__(self, fetch: Callable[[str, float], Mapping | None] = _yahoo_probe, timeout: float = 6.0,
                 ttl: float = 600.0, max_entries: int = 1024, clock: Callable[[], float] = time.monotonic,
                 max_in_flight: int = 8, grace: float = 2.0):
        self._fetch = fetch
        self._timeout = timeout
        self._grace = grace
        self._ttl = ttl
        self._max_entries = max_entries
        self._clock = clock
        self._lock = threading.Lock()
        self._valid: dict[str, tuple[float, InstrumentCheck]] = {}
        # Abandoned (hung) probes keep their slot until they return, so repeated
        # provider hangs cannot accumulate threads without bound.
        self._slots = threading.BoundedSemaphore(max_in_flight)

    def _cached(self, symbol):
        with self._lock:
            entry = self._valid.get(symbol)
            if entry and entry[0] > self._clock():
                return entry[1]
            self._valid.pop(symbol, None)
        return None

    def _remember(self, result):
        with self._lock:
            now = self._clock()
            for key in [k for k, (expires, _) in self._valid.items() if expires <= now]:
                del self._valid[key]
            self._valid.pop(result.symbol, None)  # refresh in place; never evicts a neighbour
            if len(self._valid) >= self._max_entries:
                self._valid.pop(next(iter(self._valid)))
            self._valid[result.symbol] = (now + self._ttl, result)

    def _probe(self, symbol, outcome, done):
        try:
            outcome[symbol] = ('ok', self._fetch(symbol, self._timeout))
        except BaseException:
            outcome[symbol] = ('error', None)
        finally:
            self._slots.release()
            done.set()

    def check_many(self, symbols):
        symbols = list(symbols)
        results: dict[str, InstrumentCheck] = {}
        pending = []
        for symbol in dict.fromkeys(symbols):
            cached = self._cached(symbol)
            if cached is not None:
                results[symbol] = cached
            elif not self._slots.acquire(blocking=False):
                results[symbol] = InstrumentCheck(symbol, UNAVAILABLE)
            else:
                outcome, done = {}, threading.Event()
                # Daemon threads: a hung provider call must never block interpreter exit.
                # A thread cannot be cancelled; it is abandoned at the deadline and its
                # late result is discarded (it only writes to its own private dict).
                threading.Thread(target=self._probe, args=(symbol, outcome, done), daemon=True,
                                 name='nse-resolve').start()
                pending.append((symbol, outcome, done))
        deadline = time.monotonic() + self._timeout + self._grace  # one deadline for the whole batch
        for symbol, outcome, done in pending:
            if not done.wait(max(0.0, deadline - time.monotonic())) or symbol not in outcome:
                results[symbol] = InstrumentCheck(symbol, UNAVAILABLE)
                continue
            kind, found = outcome[symbol]
            if kind == 'error':
                results[symbol] = InstrumentCheck(symbol, UNAVAILABLE)
            elif found is None:
                results[symbol] = InstrumentCheck(symbol, UNKNOWN)
            else:
                results[symbol] = InstrumentCheck(symbol, VALID, found.get('name'))
                self._remember(results[symbol])
        return [results[symbol] for symbol in symbols]

    def check(self, symbol):
        return self.check_many([symbol])[0]


def verify_symbols(resolver: InstrumentResolver, symbols: Iterable[str]) -> list[InstrumentCheck]:
    """Raise UnsupportedSymbolError / SymbolCheckUnavailableError unless every symbol is valid."""
    symbols = list(symbols)
    try:
        # Batch-capable resolvers probe in parallel under one deadline.
        batch = getattr(resolver, 'check_many', None)
        results = list(batch(symbols)) if batch else [resolver.check(symbol) for symbol in symbols]
        if len(results) != len(symbols):
            raise ValueError('resolver returned the wrong number of results')
    except Exception:
        results = [InstrumentCheck(symbol, UNAVAILABLE) for symbol in symbols]
    checked = []
    for symbol, result in zip(symbols, results):
        # A malformed or mismatched answer is not evidence about the requested symbol.
        if getattr(result, 'symbol', None) != symbol or getattr(result, 'status', None) not in {VALID, UNKNOWN, UNAVAILABLE}:
            result = InstrumentCheck(symbol, UNAVAILABLE)
        checked.append(result)
    unknown = [r.symbol for r in checked if r.status == UNKNOWN]
    if unknown:
        raise UnsupportedSymbolError(unknown)
    unavailable = [r.symbol for r in checked if r.status == UNAVAILABLE]
    if unavailable:
        raise SymbolCheckUnavailableError(unavailable)
    return checked
