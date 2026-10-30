"""Offline fakes for the research job lifecycle: fake model, synthetic market data.

Nothing here calls a real model, Yahoo or the network: every data-fetch function the quant path
calls is monkeypatched, and NetworkGuard additionally catches Python-socket attempts (it cannot see
libcurl, which yfinance uses, so the monkeypatching is the real protection). Market data is seeded
synthetic OHLC served in place of ``quant_brain.core.data_loader.fetch_stock_data`` (the only
function the internal quant tools reach Yahoo through). The scripted model's quant
role performs a REAL calculation (RSI via ``quant_brain.core.indicator_registry.run_group``, the
code behind ``analyze_momentum``) over that data and cites it as tool evidence.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import re
import socket
import threading
import zlib
from dataclasses import dataclass
from unittest import mock
from urllib.parse import urlsplit

import numpy as np
import pandas as pd

from quant_brain.core import data_loader, research_evidence
from quant_brain.core.research_store import ResearchStore

FAKE_RETRIEVED_AT = "2026-06-30T10:30:00+00:00"
FAKE_DATA_END = "2026-06-30"
SECRET = "SECRET_PRIVATE_VALUE"
PERIOD_ROWS = {"1d": 1, "5d": 5, "1mo": 21, "3mo": 63, "6mo": 126, "1y": 252, "2y": 504,
               "5y": 1260, "10y": 2520, "ytd": 125, "max": 2520}


# --- Synthetic market data ----------------------------------------------------------

class FakeMarketData:
    """Seeded synthetic daily OHLC. Modes: ``ok``, ``provider_error`` or ``empty``.

    ``provider_error`` returns the error dict the real ``fetch_stock_data`` returns when
    the provider fails. ``empty`` is a *valid* reply with zero rows (columns present),
    a different thing from a failure. ``modes`` overrides the mode per ticker.
    """

    def __init__(self, mode="ok", seed=7, modes=None):
        self.mode = mode
        self.seed = seed
        self.modes = dict(modes or {})
        self.calls: list[dict] = []
        self._lock = threading.Lock()

    def frame(self, ticker, period="1y") -> pd.DataFrame:
        rows = PERIOD_ROWS[period]
        rng = np.random.default_rng([self.seed, zlib.crc32(ticker.encode())])
        index = pd.bdate_range(end=FAKE_DATA_END, periods=rows)
        close = 1000 * np.exp(np.cumsum(rng.normal(0.0004, 0.012, rows)))
        open_ = np.concatenate([[close[0]], close[:-1]]) * (1 + rng.normal(0, 0.002, rows))
        frame = pd.DataFrame({
            "Open": open_,
            "High": np.maximum(open_, close) * (1 + np.abs(rng.normal(0, 0.003, rows))),
            "Low": np.minimum(open_, close) * (1 - np.abs(rng.normal(0, 0.003, rows))),
            "Close": close,
            "Volume": rng.integers(100_000, 1_000_000, rows),
        }, index=index)
        frame.attrs.update(resolved_ticker=ticker, retrieved_at=FAKE_RETRIEVED_AT)
        return frame

    def fetch_stock_data(self, ticker, period="2y", interval="1d"):
        ticker = ticker.strip().upper()
        mode = self.modes.get(ticker, self.mode)
        if period not in data_loader.VALID_PERIODS:
            result, outcome = {"error": f"Invalid period '{period}'.", "error_type": "invalid_input"}, "error"
        elif mode == "provider_error":
            result, outcome = {"error": f"Failed to fetch data for {ticker}: provider failed",
                               "error_type": "provider_error"}, "error"
        elif mode == "empty":
            result = pd.DataFrame({c: pd.Series(dtype=float) for c in ("Open", "High", "Low", "Close", "Volume")},
                                  index=pd.DatetimeIndex([]))
            result.attrs.update(resolved_ticker=ticker, retrieved_at=FAKE_RETRIEVED_AT)
            outcome = "empty"
        else:
            result, outcome = self.frame(ticker, period), "ok"
        with self._lock:
            self.calls.append({"ticker": ticker, "period": period, "interval": interval, "mode": mode,
                               "outcome": outcome, "rows": 0 if isinstance(result, dict) else len(result)})
        return result


def wilder_rsi(close, length=14) -> float:
    """Plain-numpy Wilder RSI, independent of pandas-ta / TA-Lib, to cross-check the tool."""
    delta = np.diff(np.asarray(close, dtype=float))
    gain, loss = np.where(delta > 0, delta, 0.0), np.where(delta < 0, -delta, 0.0)
    avg_gain, avg_loss = gain[:length].mean(), loss[:length].mean()
    for g, l in zip(gain[length:], loss[length:]):
        avg_gain = (avg_gain * (length - 1) + g) / length
        avg_loss = (avg_loss * (length - 1) + l) / length
    return 100.0 if avg_loss == 0 else 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)


# --- Fake source retrieval (official-site fetches) ------------------------------------

class FakeSourceFetcher:
    """Replaces ``research_evidence.bounded_fetch_source`` (which would hit the network)."""

    def __init__(self, fail_hosts=("bseindia.com",)):
        self.fail_hosts = tuple(fail_hosts)
        self.calls: list[str] = []
        self._lock = threading.Lock()

    def fetch(self, url):
        with self._lock:
            self.calls.append(url)
        host = (urlsplit(url).hostname or "").lower()
        if any(host == h or host.endswith("." + h) for h in self.fail_hosts):
            return {"url": url, "status": "failed", "retrieved_at": None, "published_at": None,
                    "publication_date_basis": "not_extracted", "reason": "Source HTTP 503"}
        text = f"Synthetic stand-in document for {url}. Not a real filing."
        return {"url": url, "status": "retrieved", "final_url": url, "retrieved_at": FAKE_RETRIEVED_AT,
                "published_at": None, "publication_date_basis": "not_extracted",
                "sha256": "0" * 64, "bytes": len(text), "text_excerpt": text, "truncated": False,
                "scope": "Simulated retrieval; no real document was fetched"}


class NetworkGuard:
    """Refuses and records non-local Python socket connections and DNS lookups (not libcurl)."""

    def __init__(self):
        self.attempts: list[str] = []
        self._patches = []

    def __enter__(self):
        real_connect, real_connect_ex = socket.socket.connect, socket.socket.connect_ex

        def blocked(real):
            def wrapper(sock, address, *args):
                if sock.family == getattr(socket, "AF_UNIX", None):
                    return real(sock, address, *args)
                self.attempts.append(f"connect {address!r}")
                raise OSError("network access is blocked in fake research runs")
            return wrapper

        def getaddrinfo(host, *args, **kwargs):
            self.attempts.append(f"getaddrinfo {host!r}")
            raise OSError("network access is blocked in fake research runs")

        self._patches = [mock.patch.object(socket.socket, "connect", blocked(real_connect)),
                         mock.patch.object(socket.socket, "connect_ex", blocked(real_connect_ex)),
                         mock.patch.object(socket, "getaddrinfo", getaddrinfo)]
        for patch in self._patches:
            patch.start()
        return self

    def __exit__(self, *exc):
        for patch in reversed(self._patches):
            patch.stop()


@dataclass
class OfflineEnvironment:
    market: FakeMarketData
    sources: FakeSourceFetcher
    network: NetworkGuard


@contextlib.contextmanager
def offline_environment(market=None, sources=None):
    """Install synthetic market data and fake retrieval, with a Python-socket guard as a backstop."""
    market = market or FakeMarketData()
    sources = sources or FakeSourceFetcher()
    with NetworkGuard() as guard,\
            mock.patch.object(data_loader, "fetch_stock_data", market.fetch_stock_data),\
            mock.patch.object(research_evidence, "bounded_fetch_source", sources.fetch):
        yield OfflineEnvironment(market, sources, guard)


# --- Scripted model runtime --------------------------------------------------------------

class Gate:
    """Cross-thread gate: an async waiter parks on an ``asyncio.Event`` until released."""

    def __init__(self):
        self.reached = threading.Event()
        self._lock = threading.Lock()
        self._released = False
        self._waiters: list[tuple] = []

    async def wait(self):
        event = asyncio.Event()
        with self._lock:
            if not self._released:
                self._waiters.append((asyncio.get_running_loop(), event))
            else:
                event.set()
        self.reached.set()
        await event.wait()

    def release(self):
        with self._lock:
            self._released = True
            for loop, event in self._waiters:
                loop.call_soon_threadsafe(event.set)


def _default_failure():
    return RuntimeError(f"provider exploded: https://provider.example/v1?token={SECRET}")


class ScriptedRuntime:
    """Fake model implementing ``async run(role, prompt) -> dict`` with schema-valid outputs.

    fail_on=(role, n): raise ``fail_with`` on the n-th call (1-based) of ``role``.
    block_at={roles}: park those roles on ``gate`` (never released unless the test does).
    delay_at=role + delay: sleep before answering (timeout tests).
    """

    def __init__(self, market=None, *, fail_on=None, fail_with=None, block_at=(), gate=None,
                 delay_at=None, delay=0.0, include_failed_source=False):
        self.market = market
        self.fail_on = fail_on
        self.fail_with = fail_with if fail_with is not None else _default_failure()
        self.block_at = {block_at} if isinstance(block_at, str) else set(block_at)
        self.gate = gate or Gate()
        self.delay_at, self.delay = delay_at, delay
        self.include_failed_source = include_failed_source
        self.calls: list[str] = []
        self.counts: dict[str, int] = {}
        self.cancelled_roles: set[str] = set()
        self.in_flight: set[str] = set()
        self.cancelled = threading.Event()
        self.executions: list[dict] = []
        self.prompts: list[str] = []
        self._started: set[str] = set()
        self._both = asyncio.Event()
        self._company_claims: list[dict] = []
        self._quant_claims: list[dict] = []
        self._seq = {"company_e": 0, "company_c": 0, "quant_e": 0, "quant_c": 0}

    async def run(self, role, prompt):
        self.calls.append(role)
        self.prompts.append(prompt)
        number = self.counts[role] = self.counts.get(role, 0) + 1
        self.in_flight.add(role)
        try:
            if role in ("company", "quant") and number == 1:
                self._started.add(role)
                if len(self._started) == 2:
                    self._both.set()
                await asyncio.wait_for(self._both.wait(), 5)  # prove the analysts run in parallel
            if self.fail_on == (role, number):
                raise self.fail_with
            if role in self.block_at and number == 1:
                await self.gate.wait()
            if self.delay_at == role:
                await asyncio.sleep(self.delay)
            return self._respond(role, prompt)
        except asyncio.CancelledError:
            self.cancelled_roles.add(role)
            self.cancelled.set()
            raise
        finally:
            self.in_flight.discard(role)

    # -- responses ------------------------------------------------------------------------

    @staticmethod
    def _request(prompt):
        match = re.search(r"REQUEST \(data\): (\{.*?\})\n", prompt)
        return json.loads(match.group(1)) if match else {"tickers": []}

    def _next(self, kind):
        self._seq[kind] += 1
        return self._seq[kind]

    def _respond(self, role, prompt):
        tickers = self._request(prompt).get("tickers", [])
        if role == "lead":
            return {"summary": "Scripted plan", "plan": ["Collect company evidence", "Compute RSI from tool data", "Audit"]}
        if role == "company":
            return self._company(tickers)
        if role == "quant":
            return self._quant(tickers)
        if role == "skeptic":
            return {"summary": "Scripted challenge",
                    "disagreements": ["Scripted skeptic: one RSI reading says nothing about future returns."]}
        claim_ids = [c["id"] for c in self._company_claims + self._quant_claims]
        has_calculation = bool(self._quant_claims)
        if role == "auditor":
            return {"summary": "Scripted audit: every prior claim reviewed", "verified_claim_ids": claim_ids,
                    "outcome": "supported" if has_calculation else "mixed", "confidence": "moderate"}
        if role == "synthesizer":
            return {"summary": "SIMULATED synthesis from scripted roles; not research.",
                    "claims": self._company_claims + self._quant_claims,
                    "outcome": "supported" if has_calculation else "mixed", "confidence": "moderate"}
        raise AssertionError(f"unexpected role {role}")

    def _company(self, tickers):
        evidence, claims = [], []
        for ticker in tickers:
            symbol = ticker.removesuffix(".NS")
            filing, news = (f"company_e{self._next('company_e')}", f"company_e{self._next('company_e')}")
            evidence.append({"id": filing, "url": f"https://www.nseindia.com/fake/{symbol}/results",
                             "title": f"{symbol} quarterly results (simulated)", "published_at": "2026-06-15T05:00:00Z",
                             "retrieved_at": FAKE_RETRIEVED_AT, "source_type": "filing",
                             "excerpt": "Scripted excerpt: revenue grew year on year."})
            evidence.append({"id": news, "url": f"https://news.example.com/{symbol}/deal",
                             "title": f"{symbol} wins contract (simulated)", "published_at": "2026-06-20T08:00:00Z",
                             "retrieved_at": FAKE_RETRIEVED_AT, "source_type": "news",
                             "excerpt": "Scripted excerpt: the company announced a contract."})
            fact, view = f"company_c{self._next('company_c')}", f"company_c{self._next('company_c')}"
            claims.append({"id": fact, "text": f"{ticker} reported revenue growth (simulated filing)",
                           "evidence_ids": [filing], "kind": "fact"})
            claims.append({"id": view, "text": f"{ticker} contract news may support demand (conditional)",
                           "evidence_ids": [news, filing], "kind": "interpretation",
                           "assumptions": ["Announced contract converts to revenue"]})
            if self.include_failed_source:
                failed = f"company_e{self._next('company_e')}"
                evidence.append({"id": failed, "url": f"https://www.bseindia.com/fake/{symbol}/announcement",
                                 "title": f"{symbol} exchange announcement (simulated, retrieval fails)",
                                 "published_at": "2026-06-21T08:00:00Z", "retrieved_at": FAKE_RETRIEVED_AT,
                                 "source_type": "official", "excerpt": "Scripted excerpt: announcement."})
        self._company_claims = claims
        return {"summary": "Scripted company findings", "evidence": evidence, "claims": claims,
                "assumptions": ["All company documents are simulated"]}

    def _quant(self, tickers):
        """REAL RSI via the repo's indicator code over FakeMarketData; cited as tool evidence."""
        from quant_brain.core.indicator_registry import run_group
        from quant_brain.core.research_runtime import _classified_error_type, _payload_error_types, _payload_has_error

        evidence, claims, warnings, events = [], [], [], []
        for ticker in tickers:
            payload = run_group("momentum", ticker, ["rsi"], period="1y")
            # Same classification production applies to MCP tool results (has_error and error_type).
            event = {"type": "mcpToolCall", "server": "quant_internal", "tool": "analyze_momentum",
                     "status": "completed", "has_error": _payload_has_error(payload)}
            classified = _classified_error_type(_payload_error_types(payload))
            if classified is not None:
                event["error_type"] = classified
            events.append(event)
            rsi = payload.get("indicators", {}).get("rsi")
            metadata = payload.get("metadata", {})
            if "error" in payload:
                warnings.append(f"Market data provider failed for {ticker} ({payload['error']}); "
                                "no calculation was performed.")
            elif metadata.get("input_rows") == 0:
                warnings.append(f"Market data provider returned a valid but empty price history (0 rows) for "
                                f"{ticker}; no calculation was performed. This is not a provider failure "
                                "and not a zero result.")
            elif not isinstance(rsi, dict) or "error" in rsi:
                warnings.append(f"RSI could not be computed for {ticker}; no calculation was performed.")
            else:
                stamp, value = list(rsi.items())[-1]
                eid, cid = f"quant_e{self._next('quant_e')}", f"quant_c{self._next('quant_c')}"
                evidence.append({
                    "id": eid, "url": "urn:tool:quant_internal:analyze_momentum",
                    "title": f"RSI(14) for {ticker} (synthetic data)", "published_at": None,
                    "retrieved_at": metadata["retrieved_at"], "source_type": "market_data",
                    "excerpt": (f"analyze_momentum(ticker={ticker}, indicators=['rsi'], period='1y') returned "
                                f"RSI(14)={value:.4f} on bar {stamp[:10]}; window {metadata['data_start'][:10]} to "
                                f"{metadata['data_end'][:10]}, {metadata['input_rows']} daily rows; seeded synthetic "
                                "data, not a market quote."),
                })
                claims.append({
                    "id": cid, "kind": "calculation", "evidence_ids": [eid],
                    "text": f"{ticker} 14-day RSI is {value:.2f} on {stamp[:10]} (synthetic data)",
                    "method": "Wilder RSI(14) on 1y adjusted daily closes via quant_brain.core.indicator_registry.run_group"
                              "('momentum', ['rsi']), the code behind analyze_momentum",
                    "assumptions": ["Synthetic seeded prices stand in for market data"],
                })
        self.executions.append({"role": "quant", "tool_events": events})
        self._quant_claims = claims
        out = {"summary": "Scripted quant findings" if claims else "No calculation available",
               "evidence": evidence, "claims": claims, "warnings": warnings,
               "assumptions": ["Market data is synthetic"]}
        if not claims:
            out["outcome"] = "insufficient_evidence"
        return out


class RuntimeFactory:
    """Zero-argument runtime factory (what ``ResearchService`` expects); records construction."""

    def __init__(self, market=None, *, raises=None, on_create=None, **runtime_kwargs):
        self.market = market
        self.raises = raises
        self.on_create = on_create
        self.runtime_kwargs = runtime_kwargs
        self.runtimes: list[ScriptedRuntime] = []

    def __call__(self):
        if self.on_create:
            self.on_create()
        if self.raises is not None:
            raise self.raises
        runtime = ScriptedRuntime(self.market, **self.runtime_kwargs)
        self.runtimes.append(runtime)
        return runtime

    @property
    def created(self):
        return len(self.runtimes)

    @property
    def runtime(self):
        return self.runtimes[-1]


# --- Store that remembers every state transition ---------------------------------------------

class RecordingStore(ResearchStore):
    """Records the *resulting* (status, stage) after every write, including no-ops."""

    def __init__(self, path=None):
        super().__init__(path)
        self.history: list[dict] = []
        self._history_lock = threading.Lock()

    def _note(self, op, job_id, job, requested=None):
        with self._history_lock:
            self.history.append({"op": op, "job_id": job_id, "requested": requested or {},
                                 "status": job and job["status"], "stage": job and job["stage"]})
        return job

    def create(self, owner, question, tickers, depth):
        job = super().create(owner, question, tickers, depth)
        return self._note("create", job["id"], job)

    def update(self, owner, job_id, **kwargs):
        job = super().update(owner, job_id, **kwargs)
        return self._note("update", job_id, job, {k: v for k, v in kwargs.items() if k in ("status", "stage")})

    def event(self, owner, job_id, role, payload):
        return self._note("event", job_id, super().event(owner, job_id, role, payload), {"role": role})

    def states(self, job_id):
        with self._history_lock:
            return [(h["status"], h["stage"]) for h in self.history if h["job_id"] == job_id and h["op"] != "event"]


def warm_up():
    """Import the slow dependencies (pandas-ta, LangGraph) before any job timer starts."""
    import importlib

    for name in ("pandas_ta", "quant_brain.tools.indicators.momentum.rsi", "quant_brain.core.indicator_metadata", "quant_brain.core.indicator_registry",
                 "quant_brain.core.research_graph", "quant_brain.core.research_workflow", "quant_brain.utils.serializer"):
        importlib.import_module(name)
