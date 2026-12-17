from django.urls import path

from .api import (
    BlackMarketAvailableOfferSaveView,
    PublicMarketScanSaveView,
    PublicMarketAllowedOffersView,
    PublicMarketOrderCreateView,
    PublicMarketOrderFinishView,
    PublicMarketOrderStateView,
    PublicMarketPurchaseUpdateView,
    PublicMarketPurchaseView,
    PublicMarketTermsView,
    BlackMarketOfferCloseByRunnerView,
    BlackMarketOfferPriceView,
    BlackMarketOfferSaveView,
    BlackMarketOfferSyncView,
    BlackMarketQuoteSaveView,
    ConstructionMarketInterventionRequestView,
    MarketOrderCompleteView,
    MarketOrderCreateView,
    MarketOrderFailView,
    MarketSellCompleteView,
)

app_name = "agent-market"

urlpatterns = [
    path("market/orders/create/", MarketOrderCreateView.as_view(), name="order-create"),
    path("market/orders/<uuid:order_id>/sell-complete/", MarketSellCompleteView.as_view(), name="sell-complete"),
    path("market/orders/<uuid:order_id>/complete/", MarketOrderCompleteView.as_view(), name="order-complete"),
    path("market/orders/<uuid:order_id>/fail/", MarketOrderFailView.as_view(), name="order-fail"),
    path("market/interventions/request/", ConstructionMarketInterventionRequestView.as_view(), name="intervention-request"),
    path("market/bm-offers/", BlackMarketOfferSaveView.as_view(), name="bm-offer-save"),
    path("market/bm-offers/sync/", BlackMarketOfferSyncView.as_view(), name="bm-offer-sync"),
    path("market/bm-offers/prices/", BlackMarketOfferPriceView.as_view(), name="bm-offer-prices"),
    path("market/bm-offers/<uuid:offer_id>/close/", BlackMarketOfferCloseByRunnerView.as_view(), name="bm-offer-close-runner"),
    path("market/bm-quotes/", BlackMarketQuoteSaveView.as_view(), name="bm-quote-save"),
    path("market/bm-available-offers/", BlackMarketAvailableOfferSaveView.as_view(), name="bm-available-offers-save"),
    path("market/public-scan/", PublicMarketScanSaveView.as_view(), name="public-scan-save"),
    path("market/public-terms/<uuid:game_account_id>/", PublicMarketTermsView.as_view(), name="public-terms"),
    path("market/public-offers/allowed/", PublicMarketAllowedOffersView.as_view(), name="public-offers-allowed"),
    path("market/public-orders/create/", PublicMarketOrderCreateView.as_view(), name="public-order-create"),
    path("market/public-orders/<uuid:public_order_id>/purchase/", PublicMarketPurchaseView.as_view(), name="public-order-purchase"),
    path("market/public-orders/<uuid:public_order_id>/purchases/<uuid:purchase_id>/", PublicMarketPurchaseUpdateView.as_view(),
         name="public-order-purchase-update"),
    path("market/public-orders/<uuid:public_order_id>/", PublicMarketOrderStateView.as_view(), name="public-order-state"),
    path("market/public-orders/<uuid:public_order_id>/finish/", PublicMarketOrderFinishView.as_view(), name="public-order-finish"),
]
