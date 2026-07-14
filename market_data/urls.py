from django.urls import path

from . import views

urlpatterns = [
    path("market/dashboard/", views.dashboard, name="market_dashboard"),
    path("market/settings/credentials/", views.credentials_settings, name="market_credentials"),
    path("market/settings/test-connection/", views.test_connection, name="market_test_connection"),
    path("market/breadth/", views.breadth_dashboard, name="market_breadth"),
    path("market/api/breadth/", views.breadth_api, name="market_api_breadth"),
    path("market/instruments/", views.instruments_manage, name="market_instruments"),
    path("market/instruments/add/", views.instrument_add, name="market_instrument_add"),
    path("market/instruments/<int:id>/remove/", views.instrument_remove, name="market_instrument_remove"),
    path("market/instruments/refresh-master/", views.refresh_master, name="market_refresh_master"),
    path("market/api/instruments/search/", views.instrument_search_api, name="market_api_instrument_search"),
    path("market/api/quotes/", views.quotes_api, name="market_api_quotes"),
    path("market/api/signal/<str:key>/", views.signal_api, name="market_api_signal"),
    path("market/api/backtest/<str:key>/", views.backtest_api, name="market_api_backtest"),
    path("market/api/candles/<str:key>/", views.candles_api, name="market_api_candles"),
    path("market/api/ai/<str:key>/", views.ai_analysis_api, name="market_api_ai"),
]
