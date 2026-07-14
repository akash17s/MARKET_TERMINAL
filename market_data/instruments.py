"""Instruments tracked on the market signal dashboard.

Each entry maps a friendly name to the Angel One SmartAPI identifiers needed to
fetch its quote and candles: the ``exchange`` segment, the ``token`` (Angel's
``symboltoken``), and the ``symbol`` (tradingsymbol). Indices are quoted on the
index segment of their exchange — NSE for the NIFTY family, BSE for SENSEX.

NOTE ON TOKENS: Angel's numeric tokens can change. These are the well-known
index tokens at time of writing; if a quote comes back empty, verify the token
against Angel's instrument master JSON:
https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json
(search the ``symbol`` field, e.g. "Nifty 50", and read its ``token``).
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Instrument:
    key: str          # stable slug used in URLs/JSON
    name: str         # human label
    exchange: str     # Angel exchange segment: NSE / BSE
    token: str        # Angel symboltoken
    symbol: str       # Angel tradingsymbol
    category: str = "index"  # "index" or "stock" (grouping on the dashboard)


# Order here is the order shown on the dashboard.
# NOTE: equity tokens below are the well-known NSE tokens; if a stock quote comes
# back empty, verify its token in Angel's instrument master (see module docstring).
# Futures & options are NOT hardcoded here: their tokens change every expiry, so
# they must be looked up per-contract from the daily scrip master JSON. Add an
# Instrument entry (category="fno") once you resolve the current contract's token.
INSTRUMENTS = [
    # Indices
    Instrument("nifty",     "NIFTY 50",   "NSE", "99926000", "Nifty 50"),
    Instrument("banknifty", "BANK NIFTY", "NSE", "99926009", "Nifty Bank"),
    Instrument("finnifty",  "FIN NIFTY",  "NSE", "99926037", "Nifty Fin Service"),
    Instrument("sensex",    "SENSEX",     "BSE", "99919000", "Sensex"),
    # Large-cap stocks (NSE equity, token = Angel symboltoken)
    Instrument("reliance",  "RELIANCE",   "NSE", "2885",  "RELIANCE-EQ",  "stock"),
    Instrument("tcs",       "TCS",        "NSE", "11536", "TCS-EQ",       "stock"),
    Instrument("infy",      "INFOSYS",    "NSE", "1594",  "INFY-EQ",      "stock"),
    Instrument("hdfcbank",  "HDFC BANK",  "NSE", "1333",  "HDFCBANK-EQ",  "stock"),
    Instrument("sbin",      "SBI",        "NSE", "3045",  "SBIN-EQ",      "stock"),
    Instrument("icicibank", "ICICI BANK", "NSE", "4963",  "ICICIBANK-EQ", "stock"),
]

INSTRUMENTS_BY_KEY = {inst.key: inst for inst in INSTRUMENTS}


def all_instruments():
    """Built-in defaults followed by the user's watchlist (from the DB).

    The dashboard iterates this so it's no longer limited to the hardcoded set —
    anything the user adds via the instrument search (stocks, indices, F&O)
    shows up here. Falls back to just the defaults if the DB isn't available.
    """
    result = list(INSTRUMENTS)
    try:
        from .models import WatchlistInstrument
        result.extend(w.to_instrument() for w in WatchlistInstrument.objects.filter(is_active=True))
    except Exception:  # pragma: no cover - DB unavailable (e.g. pure-unit tests)
        pass
    return result


def get_instrument(key: str):
    """Return the :class:`Instrument` for *key*, or ``None`` if unknown.

    Default keys resolve from the static map; watchlist keys ('w<pk>') resolve
    from the DB.
    """
    inst = INSTRUMENTS_BY_KEY.get(key)
    if inst is not None:
        return inst
    if key and key.startswith("w") and key[1:].isdigit():
        try:
            from .models import WatchlistInstrument
            row = WatchlistInstrument.objects.filter(pk=int(key[1:]), is_active=True).first()
            return row.to_instrument() if row else None
        except Exception:  # pragma: no cover
            return None
    return None
