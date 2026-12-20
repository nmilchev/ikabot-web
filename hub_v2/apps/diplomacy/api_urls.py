from django.urls import path

from .api import DiplomacyMessagesSaveView, ExitIPSaveView, InteractionView, IPSharingSaveView

app_name = "agent-diplomacy"

urlpatterns = [
    path("diplomacy/ip-sharing/", IPSharingSaveView.as_view(), name="ip-sharing-save"),
    path("exit-ips/", ExitIPSaveView.as_view(), name="exit-ips-save"),
    path("diplomacy/messages/", DiplomacyMessagesSaveView.as_view(), name="diplomacy-messages-save"),
    *[path(f"interactions/{op}/", InteractionView.as_view(op=op), name=f"interactions-{op}")
      for op in ("check", "record", "refused", "pick")],
]
