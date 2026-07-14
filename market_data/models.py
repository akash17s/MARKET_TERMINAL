"""Market Data app models.

Live quotes and candles are fetched on demand from the Angel One SmartAPI and
cached in the process-local ``LocMemCache`` (see ``angel_client.py``); none of
that is persisted.

The one thing that *is* stored in the database is the Angel One credential set
(:class:`AngelCredential`), so operators can configure/rotate it from the ERP
UI (Market > Settings) without editing ``.env`` or restarting the server. This
mirrors ``environmental_monitoring.models.TapoAccount`` and
``account.models.CompanyProfile``'s singleton pattern.
"""

from django.db import models
from django.utils.translation import gettext_lazy as _


class AngelCredential(models.Model):
    """Single record (pk=1) holding the Angel One / SmartAPI credentials used to
    authenticate for live market data - editable in the ERP UI rather than only
    via environment variables, so it can be rotated without a server restart.

    When a field here is left blank it falls back to the matching ``ANGEL_*``
    environment variable (see :func:`market_data.conf.load_config`), so existing
    ``.env``-based setups keep working and the UI simply overrides them.
    """

    api_key = models.CharField(
        max_length=255, blank=True,
        help_text=_("API key of the SmartAPI app you created"),
    )
    client_code = models.CharField(
        max_length=100, blank=True,
        help_text=_("Your Angel One login / client id, e.g. A123456"),
    )
    mpin = models.CharField(
        max_length=255, blank=True,
        help_text=_("Your Angel One login MPIN (or password)"),
    )
    totp_secret = models.CharField(
        max_length=255, blank=True,
        help_text=_("Base32 secret shown when you enabled the authenticator/TOTP "
                    "(NOT the rotating 6-digit code)"),
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Angel One Credentials")
        verbose_name_plural = _("Angel One Credentials")

    def __str__(self):
        return self.client_code or "Angel One Credentials (not configured)"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def get_solo(cls):
        obj, _created = cls.objects.get_or_create(pk=1)
        return obj


class WatchlistInstrument(models.Model):
    """A user-added instrument (stock / index / future / option) shown on the
    dashboard alongside the built-in defaults.

    Resolved from Angel's instrument master (see ``scrip_master.py``) at add
    time, so it carries everything ``angel_client`` needs to fetch a quote:
    ``exchange`` (exch_seg), ``token`` (symboltoken), and ``symbol``
    (tradingsymbol). F&O contracts additionally carry expiry/strike for display.
    """

    CATEGORY_CHOICES = [
        ("index", "Index"),
        ("stock", "Stock"),
        ("future", "Future"),
        ("option", "Option"),
    ]

    token = models.CharField(max_length=32)
    exchange = models.CharField(max_length=16, help_text=_("Angel exch_seg: NSE/BSE/NFO/BFO/MCX/CDS"))
    symbol = models.CharField(max_length=100, help_text=_("Angel tradingsymbol"))
    name = models.CharField(max_length=120, help_text=_("Display name / underlying"))
    instrument_type = models.CharField(max_length=20, blank=True)
    category = models.CharField(max_length=10, choices=CATEGORY_CHOICES, default="stock")
    expiry = models.CharField(max_length=20, blank=True)
    strike = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    lot_size = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("Watchlist Instrument")
        verbose_name_plural = _("Watchlist Instruments")
        ordering = ["category", "name", "symbol"]
        # Same contract can't be added twice.
        unique_together = [("exchange", "token")]

    def __str__(self):
        return f"{self.name} ({self.symbol})"

    @property
    def key(self):
        """Stable URL/JSON slug for a watchlist row (e.g. 'w42')."""
        return f"w{self.pk}"

    def to_instrument(self):
        """Return an ``instruments.Instrument`` for this row (used everywhere the
        built-in defaults are used)."""
        from .instruments import Instrument
        label = self.name
        if self.category == "option" and self.strike:
            label = f"{self.name} {self.expiry} {self.strike:.0f}"
        elif self.category == "future" and self.expiry:
            label = f"{self.name} {self.expiry} FUT"
        return Instrument(
            key=self.key,
            name=label,
            exchange=self.exchange,
            token=self.token,
            symbol=self.symbol,
            category=self.category,
        )
