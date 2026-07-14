"""Centralised access to Market Data (Angel One SmartAPI) configuration.

All Angel credentials are read from ``django.conf.settings`` in exactly one
place, mirroring ``notification/conf.py``'s ``SmsConfig``/``load_config``
pattern. The settings themselves come from environment variables (see
``.env.example`` and ``Hitech_BIMS/settings.py``), so secrets never live in
code or the database.

Required for live data:
  ANGEL_API_KEY      - the API key of the SmartAPI app you created
  ANGEL_CLIENT_CODE  - your Angel One login / client id (e.g. A123456)
  ANGEL_MPIN         - your login MPIN (or password)
  ANGEL_TOTP_SECRET  - the base32 secret shown when you enabled the
                       authenticator/TOTP on your Angel account
"""

from dataclasses import dataclass

from django.conf import settings


@dataclass(frozen=True)
class AngelConfig:
    api_key: str
    client_code: str
    mpin: str
    totp_secret: str
    # Candle interval + how many candles of history to pull for indicators.
    candle_interval: str
    candle_lookback_days: int
    # How long a login session token is cached (seconds). Angel tokens are
    # valid for the trading day; we re-login well before that as a safety net.
    session_ttl_seconds: int
    # How long a fetched quote is cached, so rapid dashboard polls from
    # several browser tabs don't each hit Angel.
    quote_ttl_seconds: int

    @property
    def is_configured(self) -> bool:
        return all([self.api_key, self.client_code, self.mpin, self.totp_secret])


def load_config() -> AngelConfig:
    """Build an :class:`AngelConfig` from the AngelCredential master record,
    falling back to Django settings (``ANGEL_*`` env vars) for any field the
    record leaves blank.

    Credentials edited in the ERP UI (Market > Settings) therefore take
    precedence, but existing ``.env``-based setups keep working unchanged. The
    non-secret tuning knobs (interval, TTLs) stay in settings only.
    """
    from .models import AngelCredential

    record = AngelCredential.get_solo()

    def _cred(record_value: str, setting_name: str) -> str:
        return (record_value or "").strip() or (getattr(settings, setting_name, "") or "")

    return AngelConfig(
        api_key=_cred(record.api_key, "ANGEL_API_KEY"),
        client_code=_cred(record.client_code, "ANGEL_CLIENT_CODE"),
        mpin=_cred(record.mpin, "ANGEL_MPIN"),
        totp_secret=_cred(record.totp_secret, "ANGEL_TOTP_SECRET"),
        candle_interval=getattr(settings, "ANGEL_CANDLE_INTERVAL", "FIFTEEN_MINUTE"),
        candle_lookback_days=int(getattr(settings, "ANGEL_CANDLE_LOOKBACK_DAYS", 10)),
        session_ttl_seconds=int(getattr(settings, "ANGEL_SESSION_TTL_SECONDS", 6 * 60 * 60)),
        quote_ttl_seconds=int(getattr(settings, "ANGEL_QUOTE_TTL_SECONDS", 3)),
    )
