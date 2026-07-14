"""Angel One instrument (scrip) master — download, cache, and search.

Angel publishes the full list of tradable instruments (every equity, index,
future, and option across NSE/BSE/NFO/BFO/MCX/CDS) as one big JSON file. We
download it once a day to a local cache file and search it in-process, so the
user can find any symbol's ``token`` instead of us hardcoding a handful.

This is what makes futures & options usable: their tokens change every expiry,
so they can only be resolved from the current master — never hardcoded.

File: https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json
Each row looks like:
    {"token": "2885", "symbol": "RELIANCE-EQ", "name": "RELIANCE",
     "expiry": "", "strike": "-1.000000", "lotsize": "1",
     "instrumenttype": "", "exch_seg": "NSE", "tick_size": "5.000000"}
"""

import json
import logging
import time
from pathlib import Path

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

MASTER_URL = (
    "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"
)

_CACHE_DIR = Path(settings.BASE_DIR) / "market_data" / "scrip_cache"
_CACHE_FILE = _CACHE_DIR / "OpenAPIScripMaster.json"
_MAX_AGE_SECONDS = 24 * 60 * 60  # refresh once a day
_DOWNLOAD_TIMEOUT = 60

# In-process parsed cache so we don't re-read/parse the ~15MB file per request.
_MEM = {"mtime": 0.0, "rows": None}


class ScripMasterError(Exception):
    """Raised when the instrument master can't be downloaded or read."""


def _file_age_seconds() -> float:
    if not _CACHE_FILE.exists():
        return float("inf")
    return time.time() - _CACHE_FILE.stat().st_mtime


def _download():
    """Download the master JSON to the cache file."""
    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        resp = requests.get(MASTER_URL, timeout=_DOWNLOAD_TIMEOUT)
        resp.raise_for_status()
    except requests.RequestException as exc:
        raise ScripMasterError(f"Could not download the instrument master: {exc}") from exc
    # Validate it parses before we overwrite the cache.
    try:
        rows = resp.json()
    except ValueError as exc:
        raise ScripMasterError("Instrument master download was not valid JSON.") from exc
    tmp = _CACHE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(rows), encoding="utf-8")
    tmp.replace(_CACHE_FILE)
    logger.info("Downloaded Angel instrument master: %d rows", len(rows))
    return rows


def refresh(force=True):
    """Ensure the cache file exists and is fresh; return the row count."""
    if force or _file_age_seconds() > _MAX_AGE_SECONDS:
        rows = _download()
        _MEM["rows"] = rows
        _MEM["mtime"] = _CACHE_FILE.stat().st_mtime
        return len(rows)
    return len(_rows())


def _rows():
    """Return the parsed master rows, downloading/reloading as needed."""
    # Auto-download on first use if we've never fetched it.
    if not _CACHE_FILE.exists():
        return _download()
    if _file_age_seconds() > _MAX_AGE_SECONDS:
        try:
            return _download()
        except ScripMasterError:
            logger.warning("Master refresh failed; using stale cache")
    mtime = _CACHE_FILE.stat().st_mtime
    if _MEM["rows"] is None or _MEM["mtime"] != mtime:
        try:
            _MEM["rows"] = json.loads(_CACHE_FILE.read_text(encoding="utf-8"))
            _MEM["mtime"] = mtime
        except (OSError, ValueError) as exc:
            raise ScripMasterError(f"Could not read the cached instrument master: {exc}") from exc
    return _MEM["rows"]


def is_cached() -> bool:
    return _CACHE_FILE.exists()


def categorize(instrument_type: str) -> str:
    """Map Angel's instrumenttype to our coarse category."""
    it = (instrument_type or "").upper()
    if it.startswith("FUT"):
        return "future"
    if it.startswith("OPT"):
        return "option"
    if "IDX" in it or it in ("AMXIDX", "INDEX"):
        return "index"
    return "stock"


def _strike_display(strike):
    """Angel strikes are ×100 (paise). Return a clean number, or None."""
    try:
        val = float(strike)
    except (TypeError, ValueError):
        return None
    if val <= 0:
        return None
    return round(val / 100.0, 2)


def _normalize(row: dict) -> dict:
    it = row.get("instrumenttype", "")
    return {
        "token": row.get("token", ""),
        "symbol": row.get("symbol", ""),
        "name": row.get("name", "") or row.get("symbol", ""),
        "exchange": row.get("exch_seg", ""),
        "instrument_type": it,
        "category": categorize(it),
        "expiry": row.get("expiry", "") or "",
        "strike": _strike_display(row.get("strike")),
        "lot_size": _to_int(row.get("lotsize"), 1),
    }


def _to_int(value, default):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


# Non-option instruments surface above the flood of option strikes when a
# broad term (e.g. "GOLD") matches a whole F&O chain.
_CATEGORY_PRIORITY = {"stock": 0, "index": 1, "future": 2, "option": 3}


def search(query, category=None, exchange=None, limit=25):
    """Search the master for *query* (case-insensitive) over name + symbol.

    Optional filters: ``category`` (index/stock/future/option) and ``exchange``
    (NSE/BSE/NFO/BFO/MCX/…). Results are ranked exact > startswith > contains,
    then stock/index/future before options, then by symbol length so the
    cleanest match surfaces first.
    """
    q = (query or "").strip().upper()
    if len(q) < 2:
        return []

    rows = _rows()
    cat = (category or "").lower() or None
    exch = (exchange or "").upper() or None

    exact, starts, contains = [], [], []
    for row in rows:
        symbol = (row.get("symbol") or "").upper()
        name = (row.get("name") or "").upper()
        if q not in symbol and q not in name:
            continue
        norm = _normalize(row)
        if cat and norm["category"] != cat:
            continue
        if exch and norm["exchange"] != exch:
            continue
        if symbol == q or name == q:
            exact.append(norm)
        elif symbol.startswith(q) or name.startswith(q):
            starts.append(norm)
        else:
            contains.append(norm)
        if len(exact) + len(starts) + len(contains) > limit * 6:
            break  # enough candidates gathered; stop scanning the huge file

    def _sort_key(r):
        return (_CATEGORY_PRIORITY.get(r["category"], 9), len(r["symbol"]), r["symbol"])

    ranked = (
        sorted(exact, key=_sort_key)
        + sorted(starts, key=_sort_key)
        + sorted(contains, key=_sort_key)
    )
    return ranked[:limit]


def lookup(exchange, token):
    """Return the normalized row for a specific (exchange, token), or None."""
    exch = (exchange or "").upper()
    token = str(token)
    for row in _rows():
        if str(row.get("token")) == token and (row.get("exch_seg") or "").upper() == exch:
            return _normalize(row)
    return None


# O(1) lookup tables built once from the master (rebuilt when the file changes),
# so resolving 100+ symbols for the breadth page doesn't scan the huge list each
# time.
_INDEX = {"mtime": 0.0, "equity": None, "index": None}


def _build_indexes():
    mtime = _CACHE_FILE.stat().st_mtime if _CACHE_FILE.exists() else 0.0
    if _INDEX["equity"] is not None and _INDEX["mtime"] == mtime:
        return
    equity, index = {}, {}
    for row in _rows():
        seg = (row.get("exch_seg") or "").upper()
        sym = (row.get("symbol") or "").upper()
        name = (row.get("name") or "").upper()
        if seg == "NSE" and sym.endswith("-EQ"):
            equity[sym[:-3]] = str(row.get("token"))       # base symbol -> token
        if categorize(row.get("instrumenttype", "")) == "index":
            index.setdefault(name, _normalize(row))        # index name -> normalized row
    _INDEX.update(mtime=mtime, equity=equity, index=index)


def resolve_equity(symbol):
    """Return the NSE equity token for a base symbol (e.g. 'BIOCON'), or None."""
    _build_indexes()
    return _INDEX["equity"].get((symbol or "").upper())


def resolve_index(name):
    """Return the normalized index row for an index name (e.g. 'NIFTY 50'), or None."""
    _build_indexes()
    return _INDEX["index"].get((name or "").upper())
