"""Walk-forward backtest of the signal engine on historical candles.

For each bar (once enough history exists) we run the same ``signals.analyse``
used live, then simulate the trade it proposes on the *following* bars: enter at
the next bar's open, and exit when either the target (exit_price) or stop_loss is
touched, or after ``max_hold`` bars. This gives an honest, if simplified, read
on how the rules would have behaved before trusting them with money.

Assumptions / limitations (stated plainly):
  * Fills are idealised (no slippage, no brokerage, next-bar open entry).
  * Intrabar order of touching stop vs target is unknown; we conservatively
    assume the STOP is hit first when a single bar spans both.
  * Indices aren't directly tradable - treat results as a study of the signal,
    not of a live-tradable P&L.
"""

from dataclasses import dataclass, field

from . import signals


@dataclass
class Trade:
    direction: str
    entry_index: int
    entry_price: float
    exit_price: float
    stop_loss: float
    target: float
    result: str          # TARGET / STOP / TIME
    pnl_points: float
    bars_held: int


@dataclass
class BacktestResult:
    instrument: str
    total_trades: int = 0
    wins: int = 0
    losses: int = 0
    win_rate: float = 0.0
    total_points: float = 0.0
    avg_points: float = 0.0
    best_trade: float = 0.0
    worst_trade: float = 0.0
    trades: list = field(default_factory=list)
    note: str = ""

    def to_dict(self):
        d = self.__dict__.copy()
        d["trades"] = [t.__dict__ for t in self.trades[-100:]]  # cap payload
        return d


def run_backtest(candles, instrument_name="", warmup=40, max_hold=16, cooldown=True):
    """Backtest the signal rules over *candles* (oldest→newest)."""
    result = BacktestResult(instrument=instrument_name)
    if not candles or len(candles) < warmup + 5:
        result.note = "Not enough candle history to backtest."
        return result

    i = warmup
    n = len(candles)
    while i < n - 1:
        sig = signals.analyse(candles[: i + 1])
        if sig.signal not in ("BUY", "SELL") or sig.stop_loss is None or sig.exit_price is None:
            i += 1
            continue

        entry_price = candles[i + 1]["open"]
        direction = sig.signal
        # Recompute levels off the actual entry price for a fair simulation.
        risk = abs(sig.last_price - sig.stop_loss)
        if direction == "BUY":
            stop = entry_price - risk
            target = entry_price + signals._REWARD_RISK * risk
        else:
            stop = entry_price + risk
            target = entry_price - signals._REWARD_RISK * risk

        trade = _simulate(candles, i + 1, direction, entry_price, stop, target, max_hold)
        result.trades.append(trade)
        # Skip past the trade so signals don't overlap (optional cooldown).
        i = (trade.entry_index + trade.bars_held + 1) if cooldown else (i + 1)

    _summarise(result)
    return result


def _simulate(candles, start, direction, entry, stop, target, max_hold):
    n = len(candles)
    end = min(start + max_hold, n - 1)
    for j in range(start, end + 1):
        high = candles[j]["high"]
        low = candles[j]["low"]
        if direction == "BUY":
            # Conservative: check stop before target within the same bar.
            if low <= stop:
                return _mk(direction, start, entry, stop, stop, target, "STOP", j - start)
            if high >= target:
                return _mk(direction, start, entry, target, stop, target, "TARGET", j - start)
        else:
            if high >= stop:
                return _mk(direction, start, entry, stop, stop, target, "STOP", j - start)
            if low <= target:
                return _mk(direction, start, entry, target, stop, target, "TARGET", j - start)
    # Timed out: exit at the last close.
    exit_price = candles[end]["close"]
    return _mk(direction, start, entry, exit_price, stop, target, "TIME", end - start)


def _mk(direction, entry_index, entry, exit_price, stop, target, res, bars):
    pnl = (exit_price - entry) if direction == "BUY" else (entry - exit_price)
    return Trade(
        direction=direction, entry_index=entry_index,
        entry_price=round(entry, 2), exit_price=round(exit_price, 2),
        stop_loss=round(stop, 2), target=round(target, 2),
        result=res, pnl_points=round(pnl, 2), bars_held=bars,
    )


def _summarise(result):
    trades = result.trades
    result.total_trades = len(trades)
    if not trades:
        result.note = "No signals triggered over this period."
        return
    pnls = [t.pnl_points for t in trades]
    result.wins = sum(1 for p in pnls if p > 0)
    result.losses = sum(1 for p in pnls if p <= 0)
    result.win_rate = round(result.wins / result.total_trades * 100, 1)
    result.total_points = round(sum(pnls), 2)
    result.avg_points = round(result.total_points / result.total_trades, 2)
    result.best_trade = round(max(pnls), 2)
    result.worst_trade = round(min(pnls), 2)
