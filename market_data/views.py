"""Market Data & Signals views.

Follows the project convention (see environmental_monitoring/views.py):
function-based views, ``@login_required``, hand-built ``JsonResponse`` payloads
(DRF isn't wired into INSTALLED_APPS). The dashboard renders a shell; the
browser then polls the JSON endpoints on an interval for live quotes + signals.

Everything here is decision-support for the logged-in user's own analysis - it
is not investment advice and issues no orders.
"""

import logging

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import ai_analyst, angel_client, backtest, breadth, scrip_master, signals
from .conf import load_config
from .instruments import INSTRUMENTS, all_instruments, get_instrument
from .models import AngelCredential, WatchlistInstrument

logger = logging.getLogger(__name__)


def dashboard(request):
    """Render the market signal dashboard shell (cards filled in via AJAX)."""
    cfg = load_config()
    context = {
        "instruments": all_instruments(),
        "is_configured": cfg.is_configured,
        "candle_interval": cfg.candle_interval,
        "ai_enabled": ai_analyst.is_enabled(),
    }
    return render(request, "market_dashboard.html", context)


def credentials_settings(request):
    """View/edit the Angel One credentials (singleton master record).

    Mirrors environmental_monitoring's Tapo Account page: secrets are stored in
    the database so they can be rotated from the UI without a server restart.
    Blank credential fields are left untouched on save (so an operator can
    update just the MPIN without re-entering the API key), and blank fields fall
    back to the ANGEL_* env vars at read time (see conf.load_config).
    """
    record = AngelCredential.get_solo()

    if request.method == "POST":
        record.api_key = request.POST.get("api_key", "").strip() or record.api_key
        record.client_code = request.POST.get("client_code", "").strip()
        record.mpin = request.POST.get("mpin", "").strip() or record.mpin
        record.totp_secret = request.POST.get("totp_secret", "").strip() or record.totp_secret
        try:
            record.full_clean()
            record.save()
            messages.success(request, "Angel One credentials updated successfully.")
            return redirect("market_credentials")
        except ValidationError as e:
            messages.error(request, " ".join(e.messages))

    cfg = load_config()
    context = {
        "record": record,
        "is_configured": cfg.is_configured,
    }
    return render(request, "angel_credentials_form.html", context)


def test_connection(request):
    """Attempt a live Angel One login with the saved credentials and report back.

    POST-only (it performs a network login and warms the session cache on
    success). Used by the "Test connection" button on the settings page so an
    operator can confirm the credentials actually authenticate before relying
    on the dashboard.
    """
    if request.method != "POST":
        return JsonResponse({"ok": False, "message": "POST required."}, status=405)

    cfg = load_config()
    if not cfg.is_configured:
        return JsonResponse(
            {"ok": False, "message": "Credentials are not configured. Save all four fields first."},
            status=400,
        )
    try:
        client_code = angel_client.verify_login()
        return JsonResponse(
            {"ok": True, "message": f"Connection successful - authenticated as {client_code}."}
        )
    except angel_client.MarketDataError as exc:
        return JsonResponse({"ok": False, "message": str(exc)}, status=502)
    except Exception:  # pragma: no cover - defensive
        logger.exception("Angel test connection failed")
        return JsonResponse({"ok": False, "message": "Unexpected error during connection test."}, status=500)


def breadth_dashboard(request):
    """Advance/Decline sector heatmap shell (filled in via AJAX)."""
    return render(request, "market_breadth.html", {"is_configured": load_config().is_configured})


def breadth_api(request):
    """Return the market-breadth payload (ticker + sector advance/decline)."""
    try:
        return JsonResponse(breadth.build(force=request.GET.get("force") == "1"))
    except (angel_client.MarketDataError, scrip_master.ScripMasterError) as exc:
        return JsonResponse({"error": str(exc)}, status=502)
    except Exception:  # pragma: no cover - defensive
        logger.exception("Market breadth failed")
        return JsonResponse({"error": "Could not load market breadth."}, status=500)


def instruments_manage(request):
    """Manage the dashboard watchlist: search Angel's master and add/remove
    stocks, indices, futures, and options."""
    context = {
        "defaults": INSTRUMENTS,
        "watchlist": WatchlistInstrument.objects.filter(is_active=True),
        "master_cached": scrip_master.is_cached(),
    }
    return render(request, "instrument_manage.html", context)


def instrument_search_api(request):
    """Search Angel's instrument master. ?q=RELIANCE&category=stock&exchange=NSE"""
    query = request.GET.get("q", "")
    category = request.GET.get("category", "")
    exchange = request.GET.get("exchange", "")
    try:
        matches = scrip_master.search(query, category=category, exchange=exchange)
        return JsonResponse({"results": matches})
    except scrip_master.ScripMasterError as exc:
        return JsonResponse({"error": str(exc)}, status=502)


@require_POST
def instrument_add(request):
    """Add a searched instrument to the watchlist (POST from the search results)."""
    token = request.POST.get("token", "").strip()
    exchange = request.POST.get("exchange", "").strip().upper()
    symbol = request.POST.get("symbol", "").strip()
    if not (token and exchange and symbol):
        messages.error(request, "Missing instrument details.")
        return redirect("market_instruments")

    strike = request.POST.get("strike") or None
    obj, created = WatchlistInstrument.objects.get_or_create(
        exchange=exchange, token=token,
        defaults={
            "symbol": symbol,
            "name": request.POST.get("name", symbol).strip(),
            "instrument_type": request.POST.get("instrument_type", "").strip(),
            "category": request.POST.get("category", "stock").strip(),
            "expiry": request.POST.get("expiry", "").strip(),
            "strike": strike,
            "lot_size": request.POST.get("lot_size") or 1,
            "is_active": True,
        },
    )
    if not created and not obj.is_active:
        obj.is_active = True
        obj.save(update_fields=["is_active"])
        created = True
    messages.success(
        request,
        f"Added {obj.name} to your watchlist." if created else f"{obj.name} is already in your watchlist.",
    )
    return redirect("market_instruments")


@require_POST
def instrument_remove(request, id):
    """Remove an instrument from the watchlist."""
    obj = get_object_or_404(WatchlistInstrument, id=id)
    name = obj.name
    obj.delete()
    messages.success(request, f"Removed {name} from your watchlist.")
    return redirect("market_instruments")


@require_POST
def refresh_master(request):
    """Force a re-download of Angel's instrument master."""
    try:
        count = scrip_master.refresh(force=True)
        return JsonResponse({"ok": True, "message": f"Instrument master refreshed — {count:,} instruments."})
    except scrip_master.ScripMasterError as exc:
        return JsonResponse({"ok": False, "message": str(exc)}, status=502)


def quotes_api(request):
    """Return live quote + full signal analysis for every instrument.

    Polled by the dashboard. Each instrument is independent: if one fails
    (bad token, market closed) the others still return, with an ``error`` set
    on the failed one.
    """
    results = []
    for inst in all_instruments():
        results.append(_analyse_instrument(inst))
    return JsonResponse({"instruments": results})


def signal_api(request, key):
    """Return the quote + signal for a single instrument by key."""
    inst = get_instrument(key)
    if inst is None:
        return JsonResponse({"error": "Unknown instrument."}, status=404)
    return JsonResponse(_analyse_instrument(inst))


def backtest_api(request, key):
    """Run a walk-forward backtest of the signal rules for one instrument."""
    inst = get_instrument(key)
    if inst is None:
        return JsonResponse({"error": "Unknown instrument."}, status=404)
    try:
        candles = angel_client.get_candles(inst)
        result = backtest.run_backtest(candles, instrument_name=inst.name)
        return JsonResponse(result.to_dict())
    except angel_client.MarketDataError as exc:
        return JsonResponse({"error": str(exc)}, status=502)
    except Exception:  # pragma: no cover - defensive
        logger.exception("Backtest failed for %s", inst.name)
        return JsonResponse({"error": "Backtest failed unexpectedly."}, status=500)


# Chart timeframe -> how many days of history to pull (kept within Angel's
# per-interval candle limits, and enough bars for a readable chart).
_CHART_INTERVALS = {
    "ONE_MINUTE": 2,
    "FIVE_MINUTE": 7,
    "FIFTEEN_MINUTE": 20,
    "THIRTY_MINUTE": 40,
    "ONE_HOUR": 60,
    "ONE_DAY": 300,
}


def candles_api(request, key):
    """Return recent OHLC candles + the signal levels, for the chart.

    Accepts ?interval= (one of _CHART_INTERVALS) to switch the timeframe.
    Returns full OHLC so the client can render either a line or candlesticks.
    Polled while a chart modal is open so it stays live.
    """
    inst = get_instrument(key)
    if inst is None:
        return JsonResponse({"error": "Unknown instrument."}, status=404)

    interval = request.GET.get("interval", "").upper()
    try:
        if interval in _CHART_INTERVALS:
            candles = angel_client.get_candles(inst, interval=interval, days=_CHART_INTERVALS[interval])
        else:
            interval = load_config().candle_interval
            candles = angel_client.get_candles(inst)
        quote = angel_client.get_ltp(inst)
        sig = signals.analyse(candles, last_price=quote.get("ltp"))
        recent = candles[-120:]
        ind = sig.indicators or {}
        return JsonResponse({
            "name": inst.name,
            "exchange": inst.exchange,
            "interval": interval,
            "times": [c["time"] for c in recent],
            "open": [c["open"] for c in recent],
            "high": [c["high"] for c in recent],
            "low": [c["low"] for c in recent],
            "close": [c["close"] for c in recent],
            "ltp": quote.get("ltp"),
            "change_pct": quote.get("change_pct"),
            "signal": sig.signal,
            "levels": {
                "buy": sig.buy_price,
                "target": sig.exit_price,
                "stop": sig.stop_loss,
                "vwap": ind.get("vwap"),
            },
        })
    except angel_client.MarketDataError as exc:
        return JsonResponse({"error": str(exc)}, status=502)
    except Exception:  # pragma: no cover - defensive
        logger.exception("Candles failed for %s", inst.name)
        return JsonResponse({"error": "Could not load chart data."}, status=500)


def ai_analysis_api(request, key):
    """Ask Claude for a structured trade plan on one instrument.

    Triggered on demand (button click), not on the dashboard's polling loop,
    since each call spends a Claude request. Results are cached per instrument
    (see ai_analyst.MARKET_AI_TTL_SECONDS). ?force=1 bypasses the cache.
    """
    inst = get_instrument(key)
    if inst is None:
        return JsonResponse({"error": "Unknown instrument."}, status=404)
    try:
        quote = angel_client.get_ltp(inst)
        candles = angel_client.get_candles(inst)
        sig = signals.analyse(candles, last_price=quote.get("ltp"))
        force = request.GET.get("force") == "1"
        result = ai_analyst.analyse(inst, quote, candles, sig, force=force)
        return JsonResponse(result)
    except ai_analyst.AIAnalystError as exc:
        return JsonResponse({"error": str(exc)}, status=503)
    except angel_client.MarketDataError as exc:
        return JsonResponse({"error": str(exc)}, status=502)
    except Exception:  # pragma: no cover - defensive
        logger.exception("AI analysis failed for %s", inst.name)
        return JsonResponse({"error": "AI analysis failed unexpectedly."}, status=500)


def _analyse_instrument(inst):
    """Fetch a quote + candles for *inst* and return a JSON-ready dict."""
    payload = {"key": inst.key, "name": inst.name, "exchange": inst.exchange}
    try:
        quote = angel_client.get_ltp(inst)
        candles = angel_client.get_candles(inst)
        sig = signals.analyse(candles, last_price=quote.get("ltp"))
        payload.update({
            "quote": quote,
            "signal": sig.to_dict(),
            "error": None,
        })
    except angel_client.MarketDataError as exc:
        payload.update({"quote": None, "signal": None, "error": str(exc)})
    except Exception:  # pragma: no cover - defensive
        logger.exception("Analysis failed for %s", inst.name)
        payload.update({"quote": None, "signal": None, "error": "Unexpected error."})
    return payload
