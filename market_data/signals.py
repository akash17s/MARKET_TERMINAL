"""Rules-based technical signal engine.

Combines several standard indicators into a single BUY / SELL / NEUTRAL bias,
and derives concrete price levels the user asked for:

  * buy_price   - suggested long entry zone (near support)
  * sell_price  - suggested short entry / long-exit zone (near resistance)
  * exit_price  - take-profit target for the ACTIVE signal's direction
  * stop_loss   - protective stop for the ACTIVE signal's direction

Levels are ATR-based (Average True Range) so they scale with each instrument's
own volatility, blended with the recent swing high/low for the entry zones.

IMPORTANT: this is decision-support, NOT financial advice. Technical signals
are probabilistic and frequently wrong, especially in sideways markets. Every
result carries its reasoning so the user can judge it, and the risk:reward is
shown so a poor trade is easy to reject.
"""

from dataclasses import dataclass, asdict, field

from . import indicators as ind

# Level multipliers (in ATR units). Stop at 1.5*ATR, target at 1.5x the risk
# (=> ~1.5 reward:risk). Entry zones sit half an ATR inside the last price.
_STOP_ATR_MULT = 1.5
_REWARD_RISK = 1.5
_ENTRY_ATR_MULT = 0.5

# Score thresholds for the composite bias.
_BUY_THRESHOLD = 2
_SELL_THRESHOLD = -2


@dataclass
class Signal:
    signal: str                     # BUY / SELL / NEUTRAL
    score: int                      # net indicator score
    confidence: str                 # Low / Medium / High
    last_price: float
    buy_price: float = None
    sell_price: float = None
    exit_price: float = None        # target for the active signal
    stop_loss: float = None
    risk_reward: float = None
    reasons: list = field(default_factory=list)
    indicators: dict = field(default_factory=dict)
    error: str = None

    def to_dict(self):
        return asdict(self)


def analyse(candles, last_price=None):
    """Analyse *candles* (oldest→newest) and return a :class:`Signal`.

    *last_price* overrides the last candle close (pass the live LTP for the
    freshest levels). Needs enough candles for the slow EMA/ATR to be defined.
    """
    if not candles or len(candles) < 35:
        return Signal(
            signal="NEUTRAL", score=0, confidence="Low",
            last_price=last_price or (candles[-1]["close"] if candles else 0.0),
            reasons=["Not enough candle history to compute reliable signals."],
            error="insufficient_data",
        )

    close_series = ind.closes(candles)
    price = last_price or close_series[-1]

    ema_fast = ind.last_defined(ind.ema(close_series, 9))
    ema_slow = ind.last_defined(ind.ema(close_series, 21))
    rsi_val = ind.last_defined(ind.rsi(close_series, 14))
    _, _, macd_hist = ind.macd(close_series)
    macd_h = ind.last_defined(macd_hist)
    upper, middle, lower = ind.bollinger(close_series, 20, 2.0)
    bb_upper, bb_mid, bb_lower = upper[-1], middle[-1], lower[-1]
    vwap_val = ind.vwap(candles[-40:])
    atr_val = ind.last_defined(ind.atr(candles, 14))

    score = 0
    reasons = []

    # --- Trend: EMA(9) vs EMA(21) crossover -------------------------------
    if ema_fast is not None and ema_slow is not None:
        if ema_fast > ema_slow:
            score += 1
            reasons.append("EMA 9 above EMA 21 → short-term uptrend.")
        else:
            score -= 1
            reasons.append("EMA 9 below EMA 21 → short-term downtrend.")

    # --- Momentum: RSI ----------------------------------------------------
    # RSI is read as momentum around its 50 midline (so it CONFIRMS trends
    # rather than fighting them); only genuine extremes (>=80 / <=20) flip to a
    # mean-reversion read. This keeps the engine trend-following - in real
    # uptrends RSI can sit above 70 for long stretches without it being a sell.
    if rsi_val is not None:
        if rsi_val >= 80:
            score -= 1
            reasons.append(f"RSI {rsi_val:.0f} extremely overbought → pullback risk.")
        elif rsi_val <= 20:
            score += 1
            reasons.append(f"RSI {rsi_val:.0f} extremely oversold → rebound bias.")
        elif rsi_val >= 55:
            score += 1
            reasons.append(f"RSI {rsi_val:.0f} shows bullish momentum.")
        elif rsi_val <= 45:
            score -= 1
            reasons.append(f"RSI {rsi_val:.0f} shows bearish momentum.")

    # --- Momentum: MACD histogram ----------------------------------------
    if macd_h is not None:
        if macd_h > 0:
            score += 1
            reasons.append("MACD histogram positive → upward momentum.")
        else:
            score -= 1
            reasons.append("MACD histogram negative → downward momentum.")

    # --- Trend location: price vs VWAP -----------------------------------
    if vwap_val is not None:
        if price > vwap_val:
            score += 1
            reasons.append("Price above VWAP → buyers in control.")
        else:
            score -= 1
            reasons.append("Price below VWAP → sellers in control.")

    # --- Volatility extreme: Bollinger Bands -----------------------------
    # Only counts as a reversal signal when price pierces WELL beyond a band
    # (by a quarter-ATR), not merely rides it - trending markets hug the outer
    # band for long periods, so a bare touch shouldn't fight the trend.
    if bb_upper is not None and bb_lower is not None and atr_val:
        margin = 0.25 * atr_val
        if price <= bb_lower - margin:
            score += 1
            reasons.append("Price stretched below lower Bollinger Band → snap-back bias.")
        elif price >= bb_upper + margin:
            score -= 1
            reasons.append("Price stretched above upper Bollinger Band → snap-back bias.")

    # --- Compose bias -----------------------------------------------------
    if score >= _BUY_THRESHOLD:
        decision = "BUY"
    elif score <= _SELL_THRESHOLD:
        decision = "SELL"
    else:
        decision = "NEUTRAL"

    confidence = _confidence(score)

    # --- Price levels -----------------------------------------------------
    recent = candles[-20:]
    recent_high = max(c["high"] for c in recent)
    recent_low = min(c["low"] for c in recent)

    buy_price = sell_price = exit_price = stop_loss = risk_reward = None
    if atr_val and atr_val > 0:
        # Entry zones: half an ATR inside price, bounded by the recent swing.
        buy_price = round(max(recent_low, price - _ENTRY_ATR_MULT * atr_val), 2)
        sell_price = round(min(recent_high, price + _ENTRY_ATR_MULT * atr_val), 2)

        risk = _STOP_ATR_MULT * atr_val
        reward = _REWARD_RISK * risk
        if decision == "BUY":
            stop_loss = round(price - risk, 2)
            exit_price = round(price + reward, 2)
            risk_reward = _REWARD_RISK
        elif decision == "SELL":
            stop_loss = round(price + risk, 2)
            exit_price = round(price - reward, 2)
            risk_reward = _REWARD_RISK

    return Signal(
        signal=decision,
        score=score,
        confidence=confidence,
        last_price=round(price, 2),
        buy_price=buy_price,
        sell_price=sell_price,
        exit_price=exit_price,
        stop_loss=stop_loss,
        risk_reward=risk_reward,
        reasons=reasons,
        indicators={
            "ema_fast": _r(ema_fast), "ema_slow": _r(ema_slow),
            "rsi": _r(rsi_val), "macd_hist": _r(macd_h, 3),
            "vwap": _r(vwap_val), "atr": _r(atr_val),
            "bb_upper": _r(bb_upper), "bb_mid": _r(bb_mid), "bb_lower": _r(bb_lower),
            "recent_high": round(recent_high, 2), "recent_low": round(recent_low, 2),
        },
    )


def _confidence(score):
    mag = abs(score)
    if mag >= 4:
        return "High"
    if mag >= 2:
        return "Medium"
    return "Low"


def _r(value, ndigits=2):
    return round(value, ndigits) if value is not None else None
