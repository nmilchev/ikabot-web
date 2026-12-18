from django.urls import path
from .views.alliance import AllianceAdvisorView, AllianceView

from .views.card_prefs import CardImageDeleteView, CardImageUploadView, CardImageView, CardOrderView, CardPrefsView
from .views.temples import TemplesView
from .views.rest_wake import WakeRestView
from .views import (
    ActionCatalogView,
    CheckAllStatusView,
    ConstructionPanelView,
    DashboardHistoryView,
    DashboardView,
    MovementsReadNowView,
    RenameCityView,
    ReorderBuildingsView,
    RunActionView,
)

app_name = "game"

urlpatterns = [
    path("alianca/", AllianceView.as_view(), name="alliance"),
    path("alianca/conselheiro/<slug:kit>/<slug:role>.png", AllianceAdvisorView.as_view(), name="alliance-advisor"),
    path("", DashboardView.as_view(), name="dashboard"),
    path("history/", DashboardHistoryView.as_view(), name="dashboard-history"),
    path("run-action/", RunActionView.as_view(), name="run-action"),
    path("movements/<uuid:pk>/read-now/", MovementsReadNowView.as_view(), name="movements-read-now"),   # N-294
    path("check-status-all/", CheckAllStatusView.as_view(), name="check-status-all"),
    path("rename-city/", RenameCityView.as_view(), name="rename-city"),
    path("rest-wake/", WakeRestView.as_view(), name="rest-wake"),               # N-361
    path("reorder-buildings/", ReorderBuildingsView.as_view(), name="reorder-buildings"),
    path("actions/", ActionCatalogView.as_view(), name="action-catalog"),
    path("construction/", ConstructionPanelView.as_view(), name="construction"),
    path("temples/", TemplesView.as_view(), name="temples"),
    # N-274: the user's order and look of the account cards, and their image gallery
    path("cards/order/", CardOrderView.as_view(), name="card-order"),
    path("cards/<uuid:pk>/prefs/", CardPrefsView.as_view(), name="card-prefs"),
    path("cards/images/", CardImageUploadView.as_view(), name="card-image-upload"),
    path("cards/images/<uuid:pk>/", CardImageView.as_view(), name="card-image"),
    path("cards/images/<uuid:pk>/delete/", CardImageDeleteView.as_view(), name="card-image-delete"),
]
