"""Claude-powered trade analyst.

Sends the live quote, the rules-based indicators/signal, and recent candles for
one instrument to Claude (Anthropic API) and gets back a structured trade plan:
a BUY/SELL/HOLD call with concrete buy / sell / target / stop-loss levels, a
confidence, the reasoning, and the key risks.

Design / cost notes
--------------------
* Uses the official ``anthropic`` SDK with ``claude-opus-4-8`` and adaptive
  thinking, so the model reasons over the numbers before committing to levels.
* Output is constrained to a JSON schema (structured outputs) so the response
  is always parseable into fixed fields.
* The SDK is imported lazily and the API key comes from settings/.env, so the
  rest of the app loads fine without the package or a key configured.
* Results are cached briefly in ``LocMemCache`` (keyed per instrument) so
  repeated clicks/tabs don't each spend a Claude call.

IMPORTANT: Claude is reasoning over the data we hand it — it is NOT a live
market oracle and has no information beyond what we send. Its output is
decision-support for the user's own analysis, explicitly not financial advice.
"""

import json
import logging

from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

_CACHE_KEY = "market_data:ai:{key}"
_MODEL = "claude-opus-4-8"

# Structured-output schema for the trade plan (numeric constraints aren't
# supported by structured outputs, so bounds are described in the prompt).
_SCHEMA = {
    "type": "object",
    "properties": {
        "signal": {
            "type": "string",
            "enum": ["STRONG_BUY", "BUY", "HOLD", "SELL", "STRONG_SELL"],
        },
        "buy_price": {"type": "number", "description": "Suggested long entry level"},
        "sell_price": {"type": "number", "description": "Suggested short entry / long-exit level"},
        "target_price": {"type": "number", "description": "Take-profit target for the active call"},
        "stop_loss": {"type": "number", "description": "Protective stop for the active call"},
        "confidence": {"type": "string", "enum": ["Low", "Medium", "High"]},
        "time_horizon": {"type": "string", "description": "e.g. Intraday, 1-3 days, Swing"},
        "rationale": {"type": "string", "description": "2-4 sentences explaining the call"},
        "key_risks": {
            "type": "array",
            "items": {"type": "string"},
            "description": "What would invalidate this view",
        },
    },
    "required": [
        "signal", "buy_price", "sell_price", "target_price", "stop_loss",
        "confidence", "time_horizon", "rationale", "key_risks",
    ],
    "additionalProperties": False,
}

_SYSTEM = (
    "You are an experienced Indian-markets (NSE/BSE) technical analyst assisting a "
    "single trader with their OWN decisions. You are given a live quote, a set of "
    "pre-computed technical indicators, a rules-based signal, and recent OHLC candles "
    "for one instrument. Reason over ONLY this data — you have no other market "
    "information and must not invent news or fundamentals.\n\n"
    "Produce a concrete, actionable trade plan: a directional call and specific price "
    "levels (buy, sell, target, stop-loss) that are internally consistent with the "
    "direction and sit at sensible distances from the last price given the ATR and "
    "recent swing high/low. Keep stops and targets realistic (risk:reward around "
    "1:1.5 to 1:2). Be decisive but honest about uncertainty via the confidence field "
    "and key_risks. This is decision-support, not investment advice; never claim "
    "certainty or guaranteed profit."
)


class AIAnalystError(Exception):
    """Raised when the Claude analysis cannot be produced."""


def is_enabled() -> bool:
    return bool(getattr(settings, "ANTHROPIC_API_KEY", ""))


def analyse(instrument, quote, candles, signal, force=False):
    """Return Claude's structured trade plan for *instrument* as a dict.

    ``signal`` is the ``Signal`` from signals.analyse (rules-based); it's passed
    to Claude as prior context. Result is cached per instrument unless *force*.
    """
    ckey = _CACHE_KEY.format(key=instrument.key)
    if not force:
        cached = cache.get(ckey)
        if cached is not None:
            return cached

    api_key = getattr(settings, "ANTHROPIC_API_KEY", "")
    if not api_key:
        raise AIAnalystError(
            "Claude is not configured. Set ANTHROPIC_API_KEY in your .env "
            "(get a key at console.anthropic.com), then restart the server."
        )

    try:
        import anthropic
    except ImportError as exc:  # pragma: no cover - depends on env
        raise AIAnalystError("The 'anthropic' package is not installed. Run: pip install anthropic") from exc

    client = anthropic.Anthropic(api_key=api_key)
    user_content = _build_prompt(instrument, quote, candles, signal)

    try:
        response = client.messages.create(
            model=getattr(settings, "MARKET_AI_MODEL", _MODEL),
            max_tokens=6000,
            thinking={"type": "adaptive"},
            system=_SYSTEM,
            output_config={"format": {"type": "json_schema", "schema": _SCHEMA}},
            messages=[{"role": "user", "content": user_content}],
        )
    except anthropic.APIStatusError as exc:
        logger.warning("Claude analysis failed for %s: %s", instrument.name, exc)
        raise AIAnalystError(f"Claude request failed ({exc.status_code}). Try again shortly.") from exc
    except anthropic.APIConnectionError as exc:
        raise AIAnalystError("Could not reach Claude (network error). Try again.") from exc

    if response.stop_reason == "refusal":
        raise AIAnalystError("Claude declined to analyse this request.")

    # With structured outputs the first text block is guaranteed-valid JSON.
    text = next((b.text for b in response.content if b.type == "text"), None)
    if not text:
        raise AIAnalystError("Claude returned no analysis.")

    try:
        plan = json.loads(text)
    except json.JSONDecodeError as exc:  # pragma: no cover - schema-guaranteed
        raise AIAnalystError("Could not parse Claude's response.") from exc

    result = {
        "instrument": instrument.name,
        "plan": plan,
        "model": response.model,
    }
    cache.set(ckey, result, int(getattr(settings, "MARKET_AI_TTL_SECONDS", 120)))
    return result


def _build_prompt(instrument, quote, candles, signal):
    """Assemble a compact, token-efficient data brief for Claude."""
    recent = candles[-30:]
    candle_lines = "\n".join(
        f"{c['time']}: O={c['open']} H={c['high']} L={c['low']} C={c['close']} V={c.get('volume')}"
        for c in recent
    )
    sig = signal.to_dict() if hasattr(signal, "to_dict") else signal

    return (
        f"Instrument: {instrument.name} ({instrument.exchange})\n\n"
        f"LIVE QUOTE:\n{json.dumps(quote, default=str, indent=2)}\n\n"
        f"PRE-COMPUTED INDICATORS:\n{json.dumps(sig.get('indicators', {}), indent=2)}\n\n"
        f"RULES-BASED SIGNAL (for reference): {sig.get('signal')} "
        f"(score {sig.get('score')}, confidence {sig.get('confidence')})\n"
        f"Reasons: {'; '.join(sig.get('reasons', []))}\n\n"
        f"RECENT CANDLES (oldest to newest):\n{candle_lines}\n\n"
        "Analyse this and return your structured trade plan. Ensure the price "
        "levels are consistent with your chosen signal direction and the current "
        f"last price of {quote.get('ltp')}."
    )
