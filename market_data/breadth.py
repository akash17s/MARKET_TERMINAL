"""Market breadth (Advance/Decline) data — sector heatmap + index ticker.

For each sector we hold a curated list of its constituent NSE symbols; tokens are
resolved at runtime from the scrip master (see ``scrip_master``), quotes are
batch-fetched (``angel_client.get_market_data``), and each stock's % change is
sorted to build the advance/decline bars. The top ticker shows a handful of
headline indices (via the per-index LTP call, which is proven to work for
indices).

NOTE: index constituents aren't exposed by a simple Angel API, so the sector
membership below is CURATED and may drift over time — edit the lists here to add
/ remove names. Symbols that don't resolve in the current master are skipped
silently, so a stale name never breaks the page. The sector's headline % is the
*average* of its constituents' moves (a data-driven proxy for the index move).
"""

import logging
from datetime import datetime

from django.conf import settings
from django.core.cache import cache

from . import angel_client, scrip_master
from .instruments import Instrument

logger = logging.getLogger(__name__)

_CACHE_KEY = "market_data:breadth"

# Headline indices for the top ticker tape, as (display, exchange, token,
# tradingsymbol). Tokens are hardcoded (verified live) because several index
# rows in the master carry a blank instrumenttype and so can't be resolved by
# name reliably. A failing quote is skipped gracefully.
TICKER_INDICES = [
    ("NIFTY 50",         "NSE", "99926000", "Nifty 50"),
    ("NIFTY BANK",       "NSE", "99926009", "Nifty Bank"),
    ("NIFTY FIN SERVICE", "NSE", "99926037", "Nifty Fin Service"),
    ("NIFTY IT",         "NSE", "99926008", "Nifty IT"),
    ("NIFTY MIDCAP 100", "NSE", "99926011", "NIFTY MIDCAP 100"),
    ("NIFTY SMLCAP 100", "NSE", "99926032", "NIFTY SMLCAP 100"),
    ("INDIA VIX",        "NSE", "99926017", "India VIX"),
]

# Sector -> curated constituent NSE base symbols (no "-EQ"). Order within a
# sector doesn't matter; the page sorts by % change.
SECTORS = [
    ("NIFTY PHARMA", [
        "SUNPHARMA", "DIVISLAB", "CIPLA", "DRREDDY", "TORNTPHARM", "ZYDUSLIFE",
        "MANKIND", "LUPIN", "AUROPHARMA", "ALKEM", "BIOCON", "GLENMARK",
        "LAURUSLABS", "ABBOTINDIA", "IPCALAB", "JBCHEPHARM", "GLAND", "PPLPHARMA",
    ]),
    ("NIFTY HEALTHCARE", [
        "SUNPHARMA", "DIVISLAB", "CIPLA", "DRREDDY", "APOLLOHOSP", "MAXHEALTH",
        "FORTIS", "MANKIND", "TORNTPHARM", "ZYDUSLIFE", "LUPIN", "ALKEM",
        "AUROPHARMA", "BIOCON", "IPCALAB", "SYNGENE", "LAURUSLABS", "GLENMARK",
    ]),
    ("NIFTY METAL", [
        "TATASTEEL", "JSWSTEEL", "HINDALCO", "VEDL", "JINDALSTEL", "SAIL",
        "NMDC", "HINDZINC", "NATIONALUM", "JSL", "APLAPOLLO", "HINDCOPPER",
        "WELCORP", "ADANIENT", "LLOYDSME", "RATNAMANI", "MOIL", "NLCINDIA",
    ]),
    ("NIFTY CONSR DURBL", [
        "TITAN", "HAVELLS", "DIXON", "VOLTAS", "CROMPTON", "KALYANKJIL",
        "BLUESTARCO", "AMBER", "PGEL", "WHIRLPOOL", "KAJARIACER", "BATAINDIA",
        "VGUARD", "CENTURYPLY", "RELAXO",
    ]),
    ("NIFTY ENERGY", [
        "RELIANCE", "ONGC", "NTPC", "POWERGRID", "COALINDIA", "IOC", "BPCL",
        "GAIL", "ADANIGREEN", "ADANIENSOL", "TATAPOWER", "ADANIPOWER",
        "HINDPETRO", "OIL", "NHPC", "SJVN", "PETRONET",
    ]),
    ("NIFTY MEDIA", [
        "ZEEL", "PVRINOX", "SUNTV", "NETWORK18", "DBCORP",
        "NAZARA", "SAREGAMA", "HATHWAY", "TIPSMUSIC",
    ]),
    ("NIFTY CONSUMPTION", [
        "HINDUNILVR", "ITC", "TITAN", "MARUTI", "ASIANPAINT", "NESTLEIND",
        "BRITANNIA", "TATACONSUM", "TRENT", "VBL", "DMART", "M&M",
        "BAJAJ-AUTO", "EICHERMOT", "HAVELLS", "APOLLOHOSP",
    ]),
    ("NIFTY FMCG", [
        "HINDUNILVR", "ITC", "NESTLEIND", "BRITANNIA", "TATACONSUM", "VBL",
        "DABUR", "GODREJCP", "MARICO", "COLPAL", "UBL", "UNITDSPR", "PGHH",
        "EMAMILTD", "RADICO", "BALRAMCHIN", "PATANJALI",
    ]),
]


def _fetch_ticker():
    """Live LTP + % change for the headline indices (skips any that fail)."""
    out = []
    for name, exch, token, symbol in TICKER_INDICES:
        inst = Instrument(key=name, name=name, exchange=exch,
                          token=token, symbol=symbol, category="index")
        try:
            q = angel_client.get_ltp(inst)
        except angel_client.MarketDataError:
            continue
        out.append({
            "name": name,
            "ltp": q.get("ltp"),
            "change": q.get("change"),
            "change_pct": q.get("change_pct"),
        })
    return out


def _fetch_sectors():
    """Batch-fetch every constituent once, then build sorted per-sector rows."""
    # Resolve all unique symbols to tokens up front.
    symbol_token = {}
    for _name, symbols in SECTORS:
        for sym in symbols:
            if sym not in symbol_token:
                symbol_token[sym] = scrip_master.resolve_equity(sym)

    tokens = [t for t in symbol_token.values() if t]
    quotes = angel_client.get_market_data("NSE", tokens, mode="FULL") if tokens else {}

    sectors = []
    for name, symbols in SECTORS:
        rows = []
        for sym in symbols:
            tok = symbol_token.get(sym)
            q = quotes.get(str(tok)) if tok else None
            if not q or q.get("change_pct") is None:
                continue
            rows.append({"symbol": sym, "change_pct": q["change_pct"], "ltp": q.get("ltp")})
        rows.sort(key=lambda r: r["change_pct"], reverse=True)
        avg = round(sum(r["change_pct"] for r in rows) / len(rows), 2) if rows else None
        sectors.append({"name": name, "avg_pct": avg, "count": len(rows), "stocks": rows})
    return sectors


def build(force=False):
    """Return the full breadth payload (ticker + sectors), cached briefly."""
    if not force:
        cached = cache.get(_CACHE_KEY)
        if cached is not None:
            return cached

    payload = {
        "ticker": _fetch_ticker(),
        "sectors": _fetch_sectors(),
        "as_of": datetime.now().strftime("%H:%M:%S"),
    }
    cache.set(_CACHE_KEY, payload, int(getattr(settings, "MARKET_BREADTH_TTL_SECONDS", 30)))
    return payload
