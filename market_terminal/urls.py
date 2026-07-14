"""URL configuration for the standalone Market Terminal."""

from django.conf import settings
from django.conf.urls.static import static
from django.urls import include, path
from django.views.generic import RedirectView

urlpatterns = [
    # Root goes straight to the signals dashboard.
    path("", RedirectView.as_view(pattern_name="market_dashboard", permanent=False)),
    path("", include("market_data.urls")),
]

if settings.DEBUG:
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
