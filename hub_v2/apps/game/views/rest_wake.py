"""N-361: "Acordar agora" -- ends the rest of a sub-account and brings back the jobs it was holding."""

import json

from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import HttpResponse
from django.views import View

from apps.accounts.models import GameAccount
from apps.accounts.services.rest import wake


class WakeRestView(LoginRequiredMixin, View):
    def post(self, request):
        ga = GameAccount.objects.filter(pk=request.POST.get("game_account_id") or None).first()
        if ga is None:
            return self._answer("Conta não encontrada.", "error")
        who = getattr(request.user, "username", "") or "usuário"
        jobs = wake(ga, by=who)
        if not ga.rest_enabled or ga.rest_until:
            return self._answer("A conta não estava descansando.", "info")
        text = f"{ga.name or ga.server_id} acordou" + (f": {jobs} job{'s' if jobs != 1 else ''} voltando nos próximos minutos." if jobs else ".")
        return self._answer(text, "success", refresh=True)

    @staticmethod
    def _answer(message: str, kind: str, refresh: bool = False) -> HttpResponse:
        resp = HttpResponse(status=204)
        trigger = {"toast": {"type": kind, "message": message}}
        if refresh:
            trigger["restWoke"] = True
        resp["HX-Trigger"] = json.dumps(trigger)
        return resp
