"""Yahoo Finance headline metadata with an explicit, bounded search fallback."""
from __future__ import annotations

from datetime import datetime, timezone
import math

from quant_brain.core.optional_yahoo import yf


def _parse_item(item: dict) -> dict | None:
    if not isinstance(item, dict):
        return None
    content = item.get('content')
    if isinstance(content, dict):
        title = content.get('title')
        provider = content.get('provider')
        url = content.get('canonicalUrl')
        publisher = provider.get('displayName') if isinstance(provider, dict) else None
        link = url.get('url') if isinstance(url, dict) else None
        published = content.get('pubDate')
        summary = content.get('summary')
    else:
        title = item.get('title')
        publisher = item.get('publisher')
        link = item.get('link')
        published = item.get('providerPublishTime')
        summary = item.get('summary')
    if not isinstance(title, str) or not title.strip():
        return None
    if isinstance(published, (int, float)) and not isinstance(published, bool):
        try:
            published = datetime.fromtimestamp(published, timezone.utc).isoformat().replace('+00:00', 'Z') if math.isfinite(published) else None
        except (ValueError, OverflowError, OSError):
            published = None
    elif not isinstance(published, str):
        published = None
    return {'title': title.strip(), 'publisher': publisher if isinstance(publisher, str) else None,
            'url': link if isinstance(link, str) else None, 'published_at': published,
            'summary': summary if isinstance(summary, str) else None}


def get_ticker_news(ticker: str, limit: int = 8) -> dict:
    """Return headline metadata, distinguishing no coverage from provider failure."""
    symbol = str(ticker).strip().upper()
    if not symbol:
        return {'error': 'Provide a ticker symbol.'}
    limit = max(1, min(int(limit), 25))
    attempts, warnings = [], []
    articles = []
    try:
        raw = yf.Ticker(symbol).news
        if not isinstance(raw, list):
            attempts.append({'source': 'ticker_news', 'status': 'invalid_response'})
        elif not raw:
            attempts.append({'source': 'ticker_news', 'status': 'empty'})
        else:
            for item in raw[:100]:
                parsed = _parse_item(item)
                if parsed is not None:
                    articles.append(parsed)
                if len(articles) >= limit:
                    break
            if len(raw) > 100:
                warnings.append('Ticker news response was truncated to 100 items.')
            attempts.append({'source': 'ticker_news', 'status': 'ok' if articles else 'invalid_response'})
    except Exception:
        attempts.append({'source': 'ticker_news', 'status': 'unavailable'})

    fallback = not articles
    status = 'ok'
    if fallback:
        warnings.append('The ticker news endpoint returned no usable articles; Yahoo search was checked.')
        try:
            search = yf.Search(symbol, news_count=limit, enable_fuzzy_query=False, timeout=10)
            response, news = search.response, search.news
            if (not isinstance(response, dict) or not isinstance(response.get('news'), list)
                    or not isinstance(news, list) or news != response['news']
                    or response.get('error') is not None
                    or (isinstance(response.get('finance'), dict) and response['finance'].get('error') is not None)):
                raise ValueError('invalid search response')
            malformed = 0
            mismatched = 0
            truncated = len(news) > 100
            if truncated:
                warnings.append('Search response was truncated to 100 items; coverage may be incomplete.')
            for item in news[:100]:
                if not isinstance(item, dict):
                    malformed += 1
                    continue
                related = item.get('relatedTickers')
                if not isinstance(related, list) or any(not isinstance(t, str) for t in related):
                    malformed += 1
                    continue
                if symbol not in {ticker.strip().upper() for ticker in related}:
                    mismatched += 1
                    continue
                parsed = _parse_item(item)
                if parsed is None:
                    malformed += 1
                    continue
                articles.append(parsed)
                if len(articles) >= limit:
                    break
            if malformed:
                warnings.append('Some search items lacked usable metadata or ticker associations.')
            if mismatched:
                warnings.append('Search results for other ticker symbols were excluded.')
            if articles:
                attempts.append({'source': 'search', 'status': 'ok'})
            elif malformed or truncated:
                status = 'unavailable'
                attempts.append({'source': 'search', 'status': 'invalid_response'})
            else:
                status = 'no_coverage'
                attempts.append({'source': 'search', 'status': 'no_coverage'})
        except Exception:
            status = 'unavailable'
            attempts.append({'source': 'search', 'status': 'unavailable'})
            warnings.append('Yahoo search did not return a usable response; coverage is unknown.')
    result = {'ticker': symbol, 'articles': articles, 'as_of': datetime.now(timezone.utc).isoformat(),
              'source': 'Yahoo Finance news aggregation via yfinance', 'status': status,
              'fallback_used': fallback, 'warnings': warnings, 'source_attempts': attempts}
    if status == 'unavailable':
        result['error'] = 'News provider is unavailable or returned an invalid response; coverage is unknown.'
    return result
