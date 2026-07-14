"""Pure-Python technical indicators computed over OHLC candle lists.

No numpy/pandas dependency - each function takes a list of floats (or the full
candle-dict list) and returns a list aligned to the input (``None`` padding
where an indicator isn't defined yet, e.g. the first ``period-1`` bars). Keeping
these dependency-free matches the project's lean requirements.txt.

A "candle" is a dict: {time, open, high, low, close, volume} (see angel_client).
"""


def closes(candles):
    return [c["close"] for c in candles]


def sma(values, period):
    """Simple moving average. Returns a list aligned to *values*."""
    out = [None] * len(values)
    if period <= 0:
        return out
    running = 0.0
    for i, v in enumerate(values):
        running += v
        if i >= period:
            running -= values[i - period]
        if i >= period - 1:
            out[i] = running / period
    return out


def ema(values, period):
    """Exponential moving average, seeded with the first SMA of *period* bars."""
    out = [None] * len(values)
    if period <= 0 or len(values) < period:
        return out
    k = 2.0 / (period + 1)
    seed = sum(values[:period]) / period
    out[period - 1] = seed
    prev = seed
    for i in range(period, len(values)):
        prev = values[i] * k + prev * (1 - k)
        out[i] = prev
    return out


def rsi(values, period=14):
    """Wilder's RSI. Returns values in 0..100, aligned to *values*."""
    out = [None] * len(values)
    if len(values) <= period:
        return out
    gains, losses = 0.0, 0.0
    for i in range(1, period + 1):
        delta = values[i] - values[i - 1]
        gains += max(delta, 0.0)
        losses += max(-delta, 0.0)
    avg_gain = gains / period
    avg_loss = losses / period
    out[period] = _rsi_from_avg(avg_gain, avg_loss)
    for i in range(period + 1, len(values)):
        delta = values[i] - values[i - 1]
        gain = max(delta, 0.0)
        loss = max(-delta, 0.0)
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
        out[i] = _rsi_from_avg(avg_gain, avg_loss)
    return out


def _rsi_from_avg(avg_gain, avg_loss):
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def macd(values, fast=12, slow=26, signal=9):
    """Return (macd_line, signal_line, histogram), each aligned to *values*."""
    ema_fast = ema(values, fast)
    ema_slow = ema(values, slow)
    macd_line = [
        (f - s) if (f is not None and s is not None) else None
        for f, s in zip(ema_fast, ema_slow)
    ]
    # Signal line = EMA of the (defined portion of the) MACD line.
    defined = [(i, v) for i, v in enumerate(macd_line) if v is not None]
    signal_line = [None] * len(values)
    if len(defined) >= signal:
        sub_vals = [v for _, v in defined]
        sub_sig = ema(sub_vals, signal)
        for (orig_i, _), sig_v in zip(defined, sub_sig):
            signal_line[orig_i] = sig_v
    histogram = [
        (m - s) if (m is not None and s is not None) else None
        for m, s in zip(macd_line, signal_line)
    ]
    return macd_line, signal_line, histogram


def bollinger(values, period=20, num_std=2.0):
    """Return (upper, middle, lower) Bollinger bands aligned to *values*."""
    middle = sma(values, period)
    upper = [None] * len(values)
    lower = [None] * len(values)
    for i in range(len(values)):
        if middle[i] is None:
            continue
        window = values[i - period + 1: i + 1]
        mean = middle[i]
        variance = sum((x - mean) ** 2 for x in window) / period
        sd = variance ** 0.5
        upper[i] = mean + num_std * sd
        lower[i] = mean - num_std * sd
    return upper, middle, lower


def atr(candles, period=14):
    """Average True Range (Wilder). Returns a list aligned to *candles*."""
    n = len(candles)
    out = [None] * n
    if n <= period:
        return out
    trs = [None] * n
    for i in range(1, n):
        high = candles[i]["high"]
        low = candles[i]["low"]
        prev_close = candles[i - 1]["close"]
        trs[i] = max(high - low, abs(high - prev_close), abs(low - prev_close))
    # Seed with simple average of first `period` true ranges (indices 1..period).
    first = sum(trs[1: period + 1]) / period
    out[period] = first
    prev = first
    for i in range(period + 1, n):
        prev = (prev * (period - 1) + trs[i]) / period
        out[i] = prev
    return out


def vwap(candles):
    """Volume-weighted average price over the given candles (single value).

    Falls back to a typical-price average when volume is missing (indices from
    Angel sometimes report zero/None index volume).
    """
    total_pv = 0.0
    total_vol = 0.0
    typical_sum = 0.0
    count = 0
    for c in candles:
        if None in (c["high"], c["low"], c["close"]):
            continue
        typical = (c["high"] + c["low"] + c["close"]) / 3.0
        typical_sum += typical
        count += 1
        vol = c.get("volume") or 0
        total_pv += typical * vol
        total_vol += vol
    if total_vol > 0:
        return total_pv / total_vol
    return (typical_sum / count) if count else None


def last_defined(series):
    """Return the last non-None value of *series*, or None."""
    for v in reversed(series):
        if v is not None:
            return v
    return None
