"""
Diplomacy views — Central de Mensagens.
"""

from __future__ import annotations

import json
import logging

from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.views import View

from core.mixins.views import FilterSortListView

from .filters import DiplomacyMessageFilter
from .models import DiplomacyMessage
from apps.jobs.services.eligibility import enabled_game_accounts, shown_records

logger = logging.getLogger(__name__)


class DiplomacyInboxView(FilterSortListView):
    """Central de Mensagens — lista paginada com filtros."""

    model = DiplomacyMessage
    filterset_class = DiplomacyMessageFilter
    template_name = "diplomacy/inbox.html"
    partial_template_name = "diplomacy/partials/message_table.html"
    paginate_by = 25
    ordering_fields = ["sender", "subject", "status", "created_at", "game_date"]
    default_ordering = "-created_at"
    queryset = DiplomacyMessage.objects.select_related(
        "game_account", "game_account__account"
    )

    def get_queryset(self):
        return super().get_queryset().filter(shown_records())     # N-324: a disabled character's messages are not shown


class IPSharingView(LoginRequiredMixin, View):
    def get(self, request):
        from django.shortcuts import render
        from . import sharing
        panel = request.GET.get("panel") and request.headers.get("HX-Request") == "true"
        template = "diplomacy/partials/ip_sharing_panel.html" if panel else "diplomacy/ip_sharing.html"
        context = sharing.panel_context(request.user, request.organization)
        if not panel:
            from .exit_ips import open_alerts
            context["ip_history_alerts"] = open_alerts()      # N-297: the red count on the Histórico button
        return render(request, template, context)

    def post(self, request):
        from django.contrib import messages
        from django.shortcuts import redirect, render
        from django.core.exceptions import ValidationError
        from apps.accounts.models import GameAccount
        from . import sharing
        kind, message, manual_sync_count = "info", "", None
        try:
            mode = request.POST.get("mode")
            if mode == "sync":
                count = sharing.request_sync(sharing.accounts(), request.user, force=request.POST.get("force") == "1")
                if request.POST.get("manual") == "1":
                    manual_sync_count = count
                    message = "Atualizando os acordos em segundo plano." if count else ""
            elif mode == "close":
                created, skipped = sharing.close(request.POST.get("server", ""), request.user)
                message = f"Fechando {created} acordo{'s' if created != 1 else ''}. Aguarde a confirmação do jogo."
                if skipped:
                    kind, message = "warning", message + " Ficaram de fora: " + "; ".join(skipped) + "."
            else:
                sharing.queue(request.POST.get("game_account"), mode, request.POST.get("target") or None,
                              request.user, peer_id=request.POST.get("peer_id"))
                message = {"cancel":"Desfazendo o acordo. Aguarde a confirmação do jogo.",
                           "decline":"Recusando o pedido. Aguarde a confirmação do jogo.",
                           "accept":"Aceitando o pedido. Aguarde a confirmação do jogo.",
                           "invite":"Enviando o pedido de partilha."}.get(mode, "Atualizando os acordos.")
        except (ValueError, ValidationError, GameAccount.DoesNotExist) as exc:
            kind, message = "warning", str(exc) if isinstance(exc, ValueError) else "Conta não encontrada."
        context = sharing.panel_context(request.user, request.organization)
        if manual_sync_count == 0:
            waiting = {item["status"] for item in context["sharing_waiting"]}
            if "upgrade" in waiting:
                kind, message = "warning", "Há agentes que precisam ser atualizados para consultar os acordos. Veja os detalhes de sincronização."
            elif "offline" in waiting:
                kind, message = "warning", "Há agentes desconectados. Os dados anteriores foram preservados."
            elif "cooldown" in waiting:
                kind, message = "warning", "Há contas com login em espera. Os horários aparecem na sincronização."
            elif context["sharing_busy"]:
                message = "A consulta ao jogo já está em andamento."
            elif waiting:
                kind, message = "warning", "A consulta ainda não foi concluída. Veja os detalhes de sincronização."
            else:
                message = "A leitura do jogo já é recente."
        if request.headers.get("HX-Request") == "true":
            response = render(request, "diplomacy/partials/ip_sharing_panel.html", context)
            if message:
                response["HX-Trigger"] = json.dumps({"toast":{"type":kind, "message":message}})
            return response
        if message:
            messages.add_message(request, messages.WARNING if kind == "warning" else messages.INFO, message)
        return redirect("diplomacy:ip-sharing")


class IPHistoryView(LoginRequiredMixin, View):
    """N-297: by which address each account left for the game, and the crossings between owners."""

    def get(self, request):
        from django.shortcuts import render
        from . import exit_ips

        full = request.GET.get("full") == "1" and request.user.is_superuser      # the whole address: admin only
        context = exit_ips.history_context(period=request.GET.get("period", "30"), server=request.GET.get("server", ""),
                                           lobby=request.GET.get("lobby", ""), full=full)
        context["can_see_full"] = request.user.is_superuser
        return render(request, "diplomacy/ip_history.html", context)


class IPCrossingAckView(LoginRequiredMixin, View):
    """N-297: "Ciente" on a crossing — it stays in the history, no longer as an open warning."""

    def post(self, request, pk):
        from django.contrib import messages
        from django.shortcuts import redirect
        from django.utils import timezone
        from apps.access_control.policy import allowed
        from .models import ExitIPCrossing

        if not allowed(request.user, "organization.diplomacy.manage", request.organization):
            messages.warning(request, "Sem permissão para marcar o aviso.")
        else:
            crossing = get_object_or_404(ExitIPCrossing, pk=pk)
            crossing.acknowledged_at, crossing.acknowledged_by = timezone.now(), request.user
            crossing.save(update_fields=["acknowledged_at", "acknowledged_by", "updated_at"])
        return redirect(request.POST.get("next") or "diplomacy:ip-history")


class DiplomacyActionView(LoginRequiredMixin, View):
    """POST: aceitar, recusar ou responder uma mensagem de diplomacia."""

    def post(self, request, pk):
        from apps.telegram.api.webhook import _create_diplomacy_send_job_from_uuid
        msg = get_object_or_404(DiplomacyMessage, pk=pk)
        action = request.POST.get("action", "").strip()
        text = request.POST.get("text", "").strip()

        if msg.status in ("action_taken", "replied"):
            resp = HttpResponse(status=400)
            resp["HX-Trigger"] = json.dumps({"toast": {"type": "warning", "message": "Esta mensagem já foi respondida anteriormente."}})
            return resp

        if action == "accept":
            yes_no, reply_text = "yes", ""
        elif action == "decline":
            yes_no, reply_text = "no", ""
        elif action == "reply":
            yes_no, reply_text = "", text
        else:
            resp = HttpResponse(status=400)
            resp["HX-Trigger"] = json.dumps({"toast": {"type": "error", "message": "Ação inválida."}})
            return resp

        ok, err = _create_diplomacy_send_job_from_uuid(str(msg.pk), yes_no, reply_text)
        if ok:
            new_status = "replied" if action == "reply" else "action_taken"
            msg.status = new_status
            msg.save(update_fields=["status", "updated_at"])
            resp = HttpResponse(status=200)
            resp["HX-Trigger"] = json.dumps({
                "toast": {"type": "success", "message": "Job criado na fila."},
                "diplomacyMessagesChanged": True,
            })
        else:
            resp = HttpResponse(status=400)
            resp["HX-Trigger"] = json.dumps({"toast": {"type": "error", "message": err}})
        return resp


class DiplomacyBulkDeleteView(LoginRequiredMixin, View):
    """POST: exclui as mensagens selecionadas da Central."""

    def post(self, request):
        pks = request.POST.getlist("selected_ids")
        if not pks:
            resp = HttpResponse(status=200)
            resp["HX-Trigger"] = json.dumps({
                "toast": {"type": "error", "message": "Nenhuma mensagem selecionada."},
            })
            return resp

        deleted, _ = DiplomacyMessage.objects.filter(pk__in=pks).delete()
        resp = HttpResponse(status=200)
        resp["HX-Trigger"] = json.dumps({
            "toast": {"type": "success", "message": f"{deleted} mensagem(ns) excluída(s)."},
            "diplomacyMessagesChanged": True,
        })
        return resp
