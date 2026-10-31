"""Tests for get_quotes (delayed-quote snapshot) and get_ticker_news.

Design constraints these tests pin down:
- Quotes must carry an explicit as_of timestamp and a data-delay disclosure
  (NSE quotes are ~15min delayed on Yahoo; undisclosed staleness destroys
  trader trust, disclosed staleness is fine).
- One failing ticker must not take down the whole batch.
- News must come from yfinance's news API (no scraping), and degrade to an
  empty list, not an error, when a ticker has no coverage.
"""

from unittest.mock import MagicMock, patch

import pytest

from quant_brain.tools.trading.quotes import get_quotes
from quant_brain.tools.trading.news import get_ticker_news


class _FakeFastInfo:
    _DATA = {
        "lastPrice": 1310.0,
        "previousClose": 1317.0,
        "dayHigh": 1317.5,
        "dayLow": 1301.5,
        "yearHigh": 1611.8,
        "yearLow": 1249.8,
        "lastVolume": 10_497_358,
        "threeMonthAverageVolume": 13_780_448,
        "currency": "INR",
        "timezone": "Asia/Kolkata",
        "exchange": "NSI",
    }

    def __getitem__(self, key):
        return self._DATA[key]


class _ExplodingFastInfo:
    def __getitem__(self, key):
        raise KeyError(key)


def _fake_ticker(fast_info):
    t = MagicMock()
    t.fast_info = fast_info
    return t


# ------------------------------- quotes -------------------------------


def test_quote_has_price_change_and_ranges():
    with patch("yfinance.Ticker", return_value=_fake_ticker(_FakeFastInfo())):
        result = get_quotes(["RELIANCE.NS"])

    q = result["quotes"]["RELIANCE.NS"]
    assert q["last_price"] == 1310.0
    assert q["previous_close"] == 1317.0
    assert q["day_change_pct"] == pytest.approx(-0.53, abs=0.01)
    assert q["day_range"] == {"low": 1301.5, "high": 1317.5}
    assert q["52w_range"] == {"low": 1249.8, "high": 1611.8}
    assert q["currency"] == "INR"
    # position within the 52w range: (1310-1249.8)/(1611.8-1249.8) ~ 16.6%
    assert q["pct_of_52w_range"] == pytest.approx(16.6, abs=0.5)


def test_quote_volume_vs_average():
    with patch("yfinance.Ticker", return_value=_fake_ticker(_FakeFastInfo())):
        q = get_quotes(["RELIANCE.NS"])["quotes"]["RELIANCE.NS"]
    assert q["volume"] == 10_497_358
    assert q["volume_vs_3mo_avg"] == pytest.approx(0.76, abs=0.01)


def test_quote_discloses_delay_and_as_of():
    with patch("yfinance.Ticker", return_value=_fake_ticker(_FakeFastInfo())):
        result = get_quotes(["RELIANCE.NS"])
    assert "as_of" in result
    assert "delayed" in result["data_delay_note"].lower()
    assert "15" in result["data_delay_note"]  # NSE ~15min delay mentioned


def test_one_bad_ticker_does_not_break_the_batch():
    def ticker_side_effect(symbol):
        if symbol == "BADTICKER":
            return _fake_ticker(_ExplodingFastInfo())
        return _fake_ticker(_FakeFastInfo())

    with patch("yfinance.Ticker", side_effect=ticker_side_effect):
        result = get_quotes(["RELIANCE.NS", "BADTICKER"])

    assert result["quotes"]["RELIANCE.NS"]["last_price"] == 1310.0
    assert "error" in result["quotes"]["BADTICKER"]


def test_tickers_normalized_and_deduped():
    with patch("yfinance.Ticker", return_value=_fake_ticker(_FakeFastInfo())) as mock_t:
        result = get_quotes([" reliance.ns ", "RELIANCE.NS"])
    assert list(result["quotes"].keys()) == ["RELIANCE.NS"]
    assert mock_t.call_count == 1


def test_empty_ticker_list_is_clean_error():
    result = get_quotes([])
    assert "error" in result


def test_zero_previous_close_no_division_crash():
    class _ZeroPrev(_FakeFastInfo):
        _DATA = {**_FakeFastInfo._DATA, "previousClose": 0}

    with patch("yfinance.Ticker", return_value=_fake_ticker(_ZeroPrev())):
        q = get_quotes(["X"])["quotes"]["X"]
    assert q["day_change_pct"] is None


# ------------------------------- news -------------------------------


def _fake_news_item(title="RIL Q1 beats estimates", ago_hours=5):
    return {
        "content": {
            "title": title,
            "pubDate": "2026-08-16T09:30:00Z",
            "provider": {"displayName": "Reuters"},
            "canonicalUrl": {"url": "https://example.com/article"},
            "summary": "Reliance Industries reported...",
        }
    }


def test_news_returns_structured_headlines():
    t = MagicMock()
    t.news = [_fake_news_item(), _fake_news_item("Jio subscriber growth")]
    with patch("yfinance.Ticker", return_value=t):
        result = get_ticker_news("RELIANCE.NS", limit=5)

    assert result["ticker"] == "RELIANCE.NS"
    assert len(result["articles"]) == 2
    a = result["articles"][0]
    assert a["title"] == "RIL Q1 beats estimates"
    assert a["publisher"] == "Reuters"
    assert a["url"] == "https://example.com/article"
    assert a["published_at"] == "2026-08-16T09:30:00Z"


def test_news_respects_limit():
    t = MagicMock()
    t.news = [_fake_news_item(f"headline {i}") for i in range(10)]
    with patch("yfinance.Ticker", return_value=t):
        result = get_ticker_news("AAPL", limit=3)
    assert len(result["articles"]) == 3


def test_news_empty_coverage_is_empty_list_not_error():
    t = MagicMock()
    t.news = []
    with patch("yfinance.Ticker", return_value=t), patch("yfinance.Search", return_value=_search([])):
        result = get_ticker_news("OBSCURE.NS")
    assert result["articles"] == []
    assert "error" not in result


def test_news_malformed_item_skipped_not_fatal():
    t = MagicMock()
    t.news = [{"content": None}, _fake_news_item("good one")]
    with patch("yfinance.Ticker", return_value=t):
        result = get_ticker_news("AAPL")
    assert len(result["articles"]) == 1
    assert result["articles"][0]["title"] == "good one"


def test_news_fetch_failure_is_clean_error():
    with patch("yfinance.Ticker", side_effect=RuntimeError("network down")), patch("yfinance.Search", side_effect=RuntimeError("offline")):
        result = get_ticker_news("AAPL")
    assert "error" in result


def _search(news, response=None):
    result = MagicMock()
    result.news = news
    result.response = {'news': news} if response is None else response
    return result


def test_empty_primary_falls_back_to_exact_symbol_search():
    ticker = MagicMock(); ticker.news = []
    news = [{'title': 'Synthetic headline', 'link': 'https://example.com/news', 'publisher': 'Example',
             'providerPublishTime': 1750000000, 'relatedTickers': ['MSFT']}]
    with patch('yfinance.Ticker', return_value=ticker), patch('yfinance.Search', return_value=_search(news)) as search:
        result = get_ticker_news('MSFT', limit=3)
    search.assert_called_once_with('MSFT', news_count=3, enable_fuzzy_query=False, timeout=10)
    assert result['status'] == 'ok' and result['fallback_used'] is True
    assert result['source_attempts'] == [{'source':'ticker_news','status':'empty'},{'source':'search','status':'ok'}]
    assert result['articles'][0] == {'title':'Synthetic headline','url':'https://example.com/news',
                                    'publisher':'Example','published_at':'2025-06-15T15:06:40Z','summary':None}


def test_successful_primary_does_not_call_search():
    ticker=MagicMock();ticker.news=[_fake_news_item()]
    with patch('yfinance.Ticker',return_value=ticker), patch('yfinance.Search') as search:
        result=get_ticker_news('MSFT')
    assert result['status']=='ok' and result['fallback_used'] is False
    search.assert_not_called()


def test_search_content_shape_and_exact_ticker_filter():
    ticker=MagicMock();ticker.news=[]
    wrong={'title':'Wrong listing','relatedTickers':['INFY']}
    matched={**_fake_news_item('Exact listing'), 'relatedTickers':['INFY.NS']}
    with patch('yfinance.Ticker',return_value=ticker), patch('yfinance.Search',return_value=_search([wrong,matched])):
        result=get_ticker_news('INFY.NS')
    assert result['status']=='ok' and [x['title'] for x in result['articles']]==['Exact listing']
    assert any('other ticker' in warning for warning in result['warnings'])
    with patch('yfinance.Ticker',return_value=ticker), patch('yfinance.Search',return_value=_search([wrong])):
        result=get_ticker_news('INFY.NS')
    assert result['status']=='no_coverage' and result['articles']==[]


def test_search_empty_is_no_coverage_but_provider_failure_is_unavailable():
    ticker=MagicMock();ticker.news=[]
    with patch('yfinance.Ticker',return_value=ticker), patch('yfinance.Search',return_value=_search([])):
        result=get_ticker_news('INFY.NS')
    assert result['status']=='no_coverage' and 'error' not in result
    with patch('yfinance.Ticker',return_value=ticker), patch('yfinance.Search',side_effect=RuntimeError('secret /private/path')):
        result=get_ticker_news('INFY.NS')
    assert result['status']=='unavailable' and 'error' in result
    assert 'secret' not in str(result) and '/private/path' not in str(result)


@pytest.mark.parametrize('bad', [{}, {'news': None}, {'news': [],'finance':{'error':{'description':'failed'}}}, {'news': [],'finance':{'error':{}}}, {'news': [],'error':'failed'}])
def test_malformed_or_error_search_response_is_unavailable(bad):
    ticker=MagicMock();ticker.news=[]
    with patch('yfinance.Ticker',return_value=ticker), patch('yfinance.Search',return_value=_search([],bad)):
        result=get_ticker_news('MSFT')
    assert result['status']=='unavailable' and result['articles']==[]


def test_malformed_search_items_are_not_misreported_as_empty_coverage():
    ticker=MagicMock();ticker.news=[]
    items=[None,{'title':'no ticker'},{'title':None,'relatedTickers':['MSFT']}]
    with patch('yfinance.Ticker',return_value=ticker), patch('yfinance.Search',return_value=_search(items)):
        result=get_ticker_news('MSFT')
    assert result['status']=='unavailable' and result['articles']==[]


def test_truncated_search_without_matches_does_not_claim_complete_coverage():
    ticker=MagicMock();ticker.news=[]
    news=[{'title':'Other issuer','relatedTickers':['OTHER']} for _ in range(101)]
    with patch('yfinance.Ticker',return_value=ticker), patch('yfinance.Search',return_value=_search(news)):
        result=get_ticker_news('MSFT')
    assert result['status']=='unavailable' and result['articles']==[]
    assert any('truncated' in warning for warning in result['warnings'])


# These cases exercise an explicitly opted-in provider through mocked responses.
import pytest

@pytest.fixture(autouse=True)
def enable_mocked_yahoo_provider(monkeypatch):
    monkeypatch.setenv("QUANT_YFINANCE_ENABLED", "1")
