# Market Terminal

Standalone live-markets dashboard (extracted from the Hitech BIMS ERP). Live
NSE/BSE signals, Advance/Decline sector breadth, price/candlestick charts,
Claude AI trade analysis, and an Angel One instrument watchlist (stocks, indices,
futures, options).

**Runs locally with no login.** For your own analysis only — not investment advice.

## Setup

```bash
cd f:\market_terminal
python -m venv venv
venv\Scripts\activate            # Windows
pip install -r requirements.txt

copy .env.example .env           # then edit .env with your Angel One keys
python manage.py migrate
python manage.py runserver
```

Open http://127.0.0.1:8000/ — it redirects to the Signals dashboard.

## Configuration

Angel One credentials can be set either in `.env` (`ANGEL_*`) **or** from the UI at
**Credentials** (stored in the DB, overrides `.env`). Use **Test connection** to
verify. An Anthropic key (`ANTHROPIC_API_KEY`) enables the AI Analysis button.

## Pages

- **Signals** — live quotes + rules-based BUY/SELL with buy/target/stop levels, per-instrument chart (line/candles, multiple timeframes), backtest, and Claude AI analysis.
- **Advance / Decline** — index ticker tape + sector heatmap of constituent moves.
- **Instruments** — search Angel's full instrument master and add any stock/index/future/option to the dashboard.
- **Credentials** — Angel One API settings.

## Notes

- Sector constituents (Advance/Decline) are curated in `market_data/breadth.py`; edit to taste.
- The instrument master (`market_data/scrip_cache/`) auto-downloads daily; refresh manually from the Instruments page or `python manage.py refresh_scrip_master`.
