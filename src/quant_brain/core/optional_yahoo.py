"""Lazy, opt-in Yahoo access. Installing the package never enables downloads."""
from __future__ import annotations
import importlib
import os
import sys


class YahooUnavailable(ValueError):
    code = "provider_disabled"


def enabled():
    return os.getenv("QUANT_YFINANCE_ENABLED", "0") == "1"


def require_enabled():
    if not enabled():
        raise YahooUnavailable("Optional Yahoo/yfinance access is disabled. Use local listings and imported evidence, or install requirements/yfinance.txt and explicitly set QUANT_YFINANCE_ENABLED=1 subject to provider terms.")


def module():
    require_enabled()
    try:
        return importlib.import_module("yfinance")
    except ImportError:
        error = YahooUnavailable("Optional yfinance dependency is not installed; install requirements/yfinance.txt to use this provider.")
        error.code = "provider_not_installed"
        raise error from None


class LazyYahoo:
    def Ticker(self, *args, **kwargs):
        return module().Ticker(*args, **kwargs)

    def Search(self, *args, **kwargs):
        return module().Search(*args, **kwargs)

    def download(self, *args, **kwargs):
        return module().download(*args, **kwargs)


yf = LazyYahoo()


def missing_ticker_error(exc):
    # Classify only a real exception from an already-loaded optional provider.
    exceptions = sys.modules.get("yfinance.exceptions")
    cls = getattr(exceptions, "YFTickerMissingError", None)
    return cls is not None and isinstance(exc, cls)
