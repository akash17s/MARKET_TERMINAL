"""Thin wrapper around the Angel One SmartAPI for live quotes and candles.

Design notes
------------
* The SmartAPI Python SDK (``smartapi-python``) and ``pyotp`` are imported
  lazily so the rest of the app (and ``manage.py`` commands) still load even if
  the packages aren't installed yet — callers get a clear ``MarketDataError``
  only when they actually try to fetch data.
* A login session (jwt/refresh/feed tokens) is cached in Django's
  ``LocMemCache`` for the trading day. Angel rate-limits logins hard, so we log
  in once and reuse the token for every subsequent quote/candle call.
* Fetched LTP quotes are briefly cached (a few seconds) so several dashboard
  tabs polling at once don't each hit the API.

This module deliberately contains no trading logic — it only fetches raw data.
Indicators and signals live in ``indicators.py`` / ``signals.py``.
"""

import logging
from datetime import datetime, timedelta

from django.conf import settings
from django.core.cache import cache

from .conf import load_config

logger = logging.getLogger(__name__)

_SESSION_CACHE_KEY = "market_data:angel_session"
_QUOTE_CACHE_KEY = "market_data:ltp:{exchange}:{token}"
_CANDLE_CACHE_KEY = "market_data:candles:{exchange}:{token}:{interval}:{days}"


class MarketDataError(Exception):
    """Raised when live market data cannot be fetched (config or API error)."""


def _import_sdk():
    """Import SmartAPI + pyotp lazily, with a friendly error if missing."""
    try:
        from SmartApi import SmartConnect  # provided by smartapi-python
        import pyotp
    except ImportError as exc:  # pragma: no cover - depends on env
        raise MarketDataError(
            "Angel SmartAPI libraries are not installed. Run: "
            "pip install smartapi-python pyotp logzero websocket-client"
        ) from exc
    return SmartConnect, pyotp


def _login():
    """Perform a fresh SmartAPI login and return (client, session_dict)."""
    cfg = load_config()
    if not cfg.is_configured:
        raise MarketDataError(
            "Angel credentials are not configured. Set ANGEL_API_KEY, "
            "ANGEL_CLIENT_CODE, ANGEL_MPIN and ANGEL_TOTP_SECRET in your .env."
        )

    SmartConnect, pyotp = _import_sdk()
    client = SmartConnect(api_key=cfg.api_key)

    try:
        totp = pyotp.TOTP(cfg.totp_secret).now()
    except Exception as exc:
        raise MarketDataError(
            "Could not generate TOTP from ANGEL_TOTP_SECRET - check the secret "
            "is the base32 string shown when you enabled the authenticator."
        ) from exc

    resp = client.generateSession(cfg.client_code, cfg.mpin, totp)
    if not resp or not resp.get("status"):
        message = (resp or {}).get("message", "unknown error")
        raise MarketDataError(f"Angel login failed: {message}")

    # Read the tokens the SDK stored on the client, NOT resp["data"]["jwtToken"]:
    # generateSession sets self.access_token to the RAW jwt (what _request needs),
    # but the dict it returns carries jwtToken already prefixed with "Bearer ".
    # Caching the prefixed value would make _request send "Bearer Bearer <jwt>",
    # which Angel rejects on every data call with AG8001 "Invalid Token".
    session = {
        "jwt_token": client.access_token,
        "refresh_token": client.refresh_token,
        "feed_token": client.feed_token,
    }
    cache.set(_SESSION_CACHE_KEY, session, cfg.session_ttl_seconds)
    logger.info("Angel SmartAPI session established for %s", cfg.client_code)
    return client, session


def verify_login():
    """Force a fresh login to validate the configured credentials.

    Drops any cached session first so this genuinely exercises the credentials
    against Angel rather than trusting a token from an earlier call. Raises
    :class:`MarketDataError` on any failure (not configured, bad TOTP secret,
    wrong MPIN, network error); returns the ``client_code`` that authenticated
    on success. Used by the "Test connection" button on the settings page.
    """
    cfg = load_config()
    cache.delete(_SESSION_CACHE_KEY)
    _login()
    return cfg.client_code


def _authed_client():
    """Return a SmartConnect authenticated from cache, logging in if needed."""
    cfg = load_config()
    session = cache.get(_SESSION_CACHE_KEY)
    if not session:
        client, _ = _login()
        return client

    SmartConnect, _ = _import_sdk()
    client = SmartConnect(api_key=cfg.api_key)
    # Re-hydrate the SDK's auth state from the cached tokens instead of logging
    # in again. These attribute names are what the SDK uses when building the
    # Authorization header for subsequent requests.
    client.access_token = session["jwt_token"]
    client.refresh_token = session["refresh_token"]
    client.feed_token = session["feed_token"]
    return client


def _call(method_name, *args, **kwargs):
    """Invoke an SDK method, transparently re-logging in once on auth failure."""
    client = _authed_client()
    try:
        return getattr(client, method_name)(*args, **kwargs)
    except Exception as exc:
        # A stale/expired token surfaces as an SDK exception; drop the cached
        # session, log in fresh, and retry exactly once.
        logger.warning("Angel %s failed (%s); retrying with fresh login", method_name, exc)
        cache.delete(_SESSION_CACHE_KEY)
        client, _ = _login()
        try:
            return getattr(client, method_name)(*args, **kwargs)
        except Exception as retry_exc:
            raise MarketDataError(f"Angel {method_name} failed: {retry_exc}") from retry_exc


def get_ltp(instrument):
    """Return a live-quote dict for *instrument* (see instruments.Instrument).

    Keys: ltp, open, high, low, close (previous close), change, change_pct.
    Result is cached for a few seconds (conf.quote_ttl_seconds).
    """
    cfg = load_config()
    ckey = _QUOTE_CACHE_KEY.format(exchange=instrument.exchange, token=instrument.token)
    cached = cache.get(ckey)
    if cached is not None:
        return cached

    resp = _call("ltpData", instrument.exchange, instrument.symbol, instrument.token)
    if not resp or not resp.get("status") or not resp.get("data"):
        message = (resp or {}).get("message", "no data")
        raise MarketDataError(f"Quote for {instrument.name} failed: {message}")

    d = resp["data"]
    ltp = _to_float(d.get("ltp"))
    prev_close = _to_float(d.get("close"))
    change = (ltp - prev_close) if (ltp is not None and prev_close) else None
    change_pct = (change / prev_close * 100) if (change is not None and prev_close) else None

    quote = {
        "ltp": ltp,
        "open": _to_float(d.get("open")),
        "high": _to_float(d.get("high")),
        "low": _to_float(d.get("low")),
        "prev_close": prev_close,
        "change": change,
        "change_pct": change_pct,
    }
    cache.set(ckey, quote, cfg.quote_ttl_seconds)
    return quote


def get_candles(instrument, interval=None, days=None):
    """Return recent OHLC candles for *instrument* as a list of dicts.

    Each candle: {time, open, high, low, close, volume}. Newest last.
    ``interval``/``days`` default to the configured values.
    """
    cfg = load_config()
    interval = interval or cfg.candle_interval
    days = days or cfg.candle_lookback_days

    # Candles are CACHED (unlike the sub-second LTP) because Angel's historical
    # API is heavily rate-limited: without this, the dashboard's per-instrument
    # signal recompute on every poll floods it and Angel starts returning empty
    # bodies. Cached per (exchange, token, interval, days) for a short window.
    ckey = _CANDLE_CACHE_KEY.format(
        exchange=instrument.exchange, token=instrument.token, interval=interval, days=days,
    )
    cached = cache.get(ckey)
    if cached is not None:
        return cached

    to_date = datetime.now()
    from_date = to_date - timedelta(days=days)
    params = {
        "exchange": instrument.exchange,
        "symboltoken": instrument.token,
        "interval": interval,
        "fromdate": from_date.strftime("%Y-%m-%d %H:%M"),
        "todate": to_date.strftime("%Y-%m-%d %H:%M"),
    }
    try:
        resp = _call("getCandleData", params)
    except MarketDataError as exc:
        # An empty response body ("b''") means Angel is rate-limiting the
        # historical API — surface a clearer message than the raw parse error.
        text = str(exc)
        if "b''" in text or "parse the JSON" in text:
            raise MarketDataError(
                f"No candle data for {instrument.name} yet — Angel is rate-limiting "
                "historical requests. It clears in a few seconds (candles are cached "
                "to avoid this)."
            ) from exc
        raise

    if not resp or not resp.get("status") or resp.get("data") is None:
        message = (resp or {}).get("message", "no data")
        raise MarketDataError(f"Candles for {instrument.name} failed: {message}")

    candles = []
    for row in resp["data"]:
        # Angel returns [timestamp, open, high, low, close, volume]
        candles.append({
            "time": row[0],
            "open": _to_float(row[1]),
            "high": _to_float(row[2]),
            "low": _to_float(row[3]),
            "close": _to_float(row[4]),
            "volume": _to_float(row[5]) if len(row) > 5 else None,
        })
    cache.set(ckey, candles, int(getattr(settings, "ANGEL_CANDLE_TTL_SECONDS", 90)))
    return candles


def get_market_data(exchange, tokens, mode="FULL"):
    """Batch-fetch quotes for many tokens on one exchange in a single call.

    Returns ``{token: {symbol, ltp, change, change_pct}}``. Used by the breadth
    (Advance/Decline) page to fetch a whole sector's constituents at once —
    Angel allows up to 50 tokens per request, so we chunk. A failing chunk (rate
    limit, etc.) is skipped rather than aborting the whole page.
    """
    tokens = [str(t) for t in tokens if t]
    if not tokens:
        return {}
    out = {}
    for i in range(0, len(tokens), 50):
        chunk = tokens[i:i + 50]
        try:
            resp = _call("getMarketData", mode, {exchange: chunk})
        except MarketDataError as exc:
            logger.warning("getMarketData chunk failed (%s); skipping %d tokens", exc, len(chunk))
            continue
        if not resp or not resp.get("status"):
            continue
        for row in (resp.get("data") or {}).get("fetched", []):
            tok = str(row.get("symbolToken"))
            out[tok] = {
                "symbol": row.get("tradingSymbol"),
                "ltp": _to_float(row.get("ltp")),
                "change": _to_float(row.get("netChange")),
                "change_pct": _to_float(row.get("percentChange")),
            }
    return out


def _to_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
