"""Unit tests for the dependency-free indicator + signal + backtest logic.

These exercise the pure-Python maths only (no Angel API / network), so they run
in CI without credentials.
"""

import math

from django.test import SimpleTestCase, TestCase, override_settings

from . import indicators as ind
from . import signals, backtest, ai_analyst
from .instruments import get_instrument


def _trend(n, start, step):
    """A realistic trend: linear drift plus an oscillation so RSI and the
    Bollinger Bands aren't pinned to an extreme (a straight-line ramp is
    pathological - it reads as permanently 'overbought'/'stretched')."""
    return [start + i * step + 4.0 * math.sin(i / 3.0) for i in range(n)]


def _mk_candles(closes, spread=5.0):
    """Build OHLC candles from a close series with a fixed high/low spread."""
    candles = []
    prev = closes[0]
    for c in closes:
        candles.append({
            "time": None,
            "open": prev,
            "high": max(prev, c) + spread,
            "low": min(prev, c) - spread,
            "close": c,
            "volume": 1000,
        })
        prev = c
    return candles


class IndicatorTests(SimpleTestCase):
    def test_sma_basic(self):
        self.assertEqual(ind.sma([1, 2, 3, 4], 2), [None, 1.5, 2.5, 3.5])

    def test_ema_defined_after_period(self):
        out = ind.ema([1, 2, 3, 4, 5], 3)
        self.assertIsNone(out[1])
        self.assertIsNotNone(out[2])

    def test_rsi_all_gains_is_100(self):
        rising = list(range(1, 30))
        self.assertEqual(ind.last_defined(ind.rsi(rising, 14)), 100.0)

    def test_atr_positive(self):
        candles = _mk_candles([100 + i for i in range(30)])
        self.assertGreater(ind.last_defined(ind.atr(candles, 14)), 0)


class SignalTests(SimpleTestCase):
    def test_insufficient_data_is_neutral(self):
        sig = signals.analyse(_mk_candles([100, 101, 102]))
        self.assertEqual(sig.signal, "NEUTRAL")
        self.assertEqual(sig.error, "insufficient_data")

    def test_uptrend_biases_buy_with_levels(self):
        sig = signals.analyse(_mk_candles(_trend(60, 100, 0.8)))
        self.assertEqual(sig.signal, "BUY")
        self.assertIsNotNone(sig.stop_loss)
        self.assertIsNotNone(sig.exit_price)
        self.assertLess(sig.stop_loss, sig.last_price)   # long stop below price
        self.assertGreater(sig.exit_price, sig.last_price)  # long target above

    def test_downtrend_biases_sell(self):
        # A true price-mirror of the uptrend (reflection negates the score
        # exactly), so a BUY setup becomes a clean SELL setup.
        down = [300.0 - c for c in _trend(60, 100, 0.8)]
        sig = signals.analyse(_mk_candles(down))
        self.assertEqual(sig.signal, "SELL")
        self.assertGreater(sig.stop_loss, sig.last_price)   # short stop above


class BacktestTests(SimpleTestCase):
    def test_backtest_runs_on_trend(self):
        candles = _mk_candles([100 + i for i in range(120)])
        result = backtest.run_backtest(candles, "TEST")
        self.assertGreaterEqual(result.total_trades, 0)
        self.assertEqual(result.wins + result.losses, result.total_trades)


class AIAnalystTests(SimpleTestCase):
    """No-network tests for the Claude analyst: config gating + prompt build."""

    @override_settings(ANTHROPIC_API_KEY="sk-test")
    def test_enabled_when_key_set(self):
        self.assertTrue(ai_analyst.is_enabled())

    @override_settings(ANTHROPIC_API_KEY="")
    def test_disabled_without_key(self):
        self.assertFalse(ai_analyst.is_enabled())

    @override_settings(ANTHROPIC_API_KEY="")
    def test_analyse_without_key_raises(self):
        inst = get_instrument("nifty")
        candles = _mk_candles(_trend(60, 100, 0.8))
        sig = signals.analyse(candles)
        # No key configured -> AIAnalystError before any network call.
        with self.assertRaises(ai_analyst.AIAnalystError):
            ai_analyst.analyse(inst, {"ltp": 100.0}, candles, sig, force=True)

    def test_prompt_includes_instrument_and_levels(self):
        inst = get_instrument("banknifty")
        candles = _mk_candles(_trend(60, 100, 0.8))
        sig = signals.analyse(candles)
        prompt = ai_analyst._build_prompt(inst, {"ltp": 150.0}, candles, sig)
        self.assertIn("BANK NIFTY", prompt)
        self.assertIn("RECENT CANDLES", prompt)


class AngelSessionTests(SimpleTestCase):
    """Regression guard: the cached auth token must be the RAW jwt, not the
    'Bearer '-prefixed one the SDK returns in its profile dict. Caching the
    prefixed value makes every data call send 'Bearer Bearer <jwt>' -> AG8001
    'Invalid Token'."""

    def test_login_caches_raw_token(self):
        from unittest import mock
        from django.core.cache import cache
        from . import angel_client
        from .conf import AngelConfig

        class FakeSmartConnect:
            def __init__(self, api_key=None):
                self.api_key = api_key
                self.access_token = self.refresh_token = self.feed_token = None

            def generateSession(self, client_code, mpin, totp):
                # Mirrors the real SDK: stores the RAW jwt on the client, but
                # returns a profile dict whose jwtToken carries a 'Bearer ' prefix.
                self.access_token = "RAWJWT"
                self.refresh_token = "REFRESH"
                self.feed_token = "FEED"
                return {"status": True, "data": {
                    "jwtToken": "Bearer RAWJWT",
                    "refreshToken": "REFRESH",
                    "feedToken": "FEED",
                }}

        class FakeTOTP:
            def __init__(self, secret): pass
            def now(self): return "123456"

        fake_pyotp = mock.Mock()
        fake_pyotp.TOTP = FakeTOTP
        cfg = AngelConfig("k", "A1", "1234", "SECRET", "FIFTEEN_MINUTE", 10, 3600, 3)

        cache.delete("market_data:angel_session")
        with mock.patch.object(angel_client, "_import_sdk", return_value=(FakeSmartConnect, fake_pyotp)), \
             mock.patch.object(angel_client, "load_config", return_value=cfg):
            angel_client._login()

        cached = cache.get("market_data:angel_session")
        self.assertEqual(cached["jwt_token"], "RAWJWT")          # raw, usable
        self.assertNotIn("Bearer", cached["jwt_token"])          # not double-prefixed


class ScripMasterTests(SimpleTestCase):
    """No-network tests for the scrip-master parsing + search."""

    def test_categorize(self):
        from . import scrip_master as sm
        self.assertEqual(sm.categorize(""), "stock")
        self.assertEqual(sm.categorize("FUTSTK"), "future")
        self.assertEqual(sm.categorize("OPTIDX"), "option")
        self.assertEqual(sm.categorize("AMXIDX"), "index")

    def test_strike_display_divides_by_100(self):
        from . import scrip_master as sm
        self.assertEqual(sm._strike_display("2400000"), 24000.0)
        self.assertIsNone(sm._strike_display("-1.000000"))

    def test_search_ranks_and_filters(self):
        from unittest import mock
        from . import scrip_master as sm
        fake_rows = [
            {"token": "2885", "symbol": "RELIANCE-EQ", "name": "RELIANCE", "exch_seg": "NSE", "instrumenttype": "", "expiry": "", "strike": "-1", "lotsize": "1"},
            {"token": "111", "symbol": "RELIANCEPP-EQ", "name": "RELIANCE POWER", "exch_seg": "NSE", "instrumenttype": "", "expiry": "", "strike": "-1", "lotsize": "1"},
            {"token": "222", "symbol": "RELIANCE28FUT", "name": "RELIANCE", "exch_seg": "NFO", "instrumenttype": "FUTSTK", "expiry": "28MAR2026", "strike": "-1", "lotsize": "250"},
        ]
        with mock.patch.object(sm, "_rows", return_value=fake_rows):
            res = sm.search("reliance")
            self.assertTrue(res)
            self.assertEqual(res[0]["symbol"], "RELIANCE-EQ")  # exact name match ranks first
            futs = sm.search("reliance", category="future")
            self.assertEqual(len(futs), 1)
            self.assertEqual(futs[0]["category"], "future")

    def test_short_query_returns_nothing(self):
        from . import scrip_master as sm
        self.assertEqual(sm.search("r"), [])


class WatchlistTests(TestCase):
    def test_key_and_to_instrument(self):
        from .models import WatchlistInstrument
        w = WatchlistInstrument.objects.create(
            token="2885", exchange="NSE", symbol="RELIANCE-EQ", name="RELIANCE", category="stock",
        )
        self.assertEqual(w.key, f"w{w.pk}")
        inst = w.to_instrument()
        self.assertEqual(inst.token, "2885")
        self.assertEqual(inst.exchange, "NSE")
        self.assertEqual(inst.category, "stock")

    def test_get_instrument_resolves_watchlist(self):
        from .models import WatchlistInstrument
        from .instruments import get_instrument, all_instruments
        w = WatchlistInstrument.objects.create(
            token="1", exchange="NSE", symbol="X-EQ", name="X", category="stock",
        )
        self.assertIsNotNone(get_instrument(w.key))
        keys = [i.key for i in all_instruments()]
        self.assertIn("nifty", keys)       # defaults still present
        self.assertIn(w.key, keys)         # watchlist appended


class CandleCacheTests(SimpleTestCase):
    """Candles must be cached so the per-poll signal recompute doesn't flood
    Angel's rate-limited historical API (the cause of empty 'b\'\'' responses)."""

    def test_candles_served_from_cache(self):
        from unittest import mock
        from django.core.cache import cache
        from . import angel_client
        from .conf import AngelConfig
        inst = get_instrument("nifty")
        cfg = AngelConfig("k", "A1", "1234", "S", "FIVE_MINUTE", 7, 3600, 3)
        fake_resp = {"status": True, "data": [["2026-07-14T09:15:00", 100, 105, 95, 101, 1000]]}
        cache.delete(angel_client._CANDLE_CACHE_KEY.format(
            exchange=inst.exchange, token=inst.token, interval="FIVE_MINUTE", days=7))
        with mock.patch.object(angel_client, "load_config", return_value=cfg), \
             mock.patch.object(angel_client, "_call", return_value=fake_resp) as m:
            c1 = angel_client.get_candles(inst, interval="FIVE_MINUTE", days=7)
            c2 = angel_client.get_candles(inst, interval="FIVE_MINUTE", days=7)
        self.assertEqual(len(c1), 1)
        self.assertEqual(c1, c2)
        self.assertEqual(m.call_count, 1)  # 2nd call hit the cache, not the API

    def test_empty_body_becomes_friendly_error(self):
        from unittest import mock
        from django.core.cache import cache
        from . import angel_client
        from .conf import AngelConfig
        inst = get_instrument("banknifty")
        cfg = AngelConfig("k", "A1", "1234", "S", "ONE_MINUTE", 2, 3600, 3)
        cache.delete(angel_client._CANDLE_CACHE_KEY.format(
            exchange=inst.exchange, token=inst.token, interval="ONE_MINUTE", days=2))
        boom = angel_client.MarketDataError("Angel getCandleData failed: Couldn't parse the JSON response received from the server: b''")
        with mock.patch.object(angel_client, "load_config", return_value=cfg), \
             mock.patch.object(angel_client, "_call", side_effect=boom):
            with self.assertRaises(angel_client.MarketDataError) as ctx:
                angel_client.get_candles(inst, interval="ONE_MINUTE", days=2)
        self.assertIn("rate-limiting", str(ctx.exception))


class CredentialConfigTests(TestCase):
    """AngelCredential + env fallback resolution (needs the test DB)."""

    @override_settings(ANGEL_API_KEY="", ANGEL_CLIENT_CODE="", ANGEL_MPIN="", ANGEL_TOTP_SECRET="")
    def test_unconfigured_by_default(self):
        from .conf import load_config
        self.assertFalse(load_config().is_configured)

    @override_settings(
        ANGEL_API_KEY="k", ANGEL_CLIENT_CODE="A1", ANGEL_MPIN="1234", ANGEL_TOTP_SECRET="JBSWY3DPEHPK3PXP"
    )
    def test_env_fallback_configures(self):
        from .conf import load_config
        cfg = load_config()
        self.assertTrue(cfg.is_configured)
        self.assertEqual(cfg.client_code, "A1")
