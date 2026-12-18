import json
import logging
from datetime import datetime, timezone
from urllib.parse import urlencode
from uuid import UUID, uuid4

from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.paginator import Paginator
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils.html import escape
from django.views import View

from apps.accounts.models import GameAccount
from apps.game import alliance
from apps.game import alliance_sync as sync
from apps.game.models import AccountSnapshot
from apps.proxy.models import AccountProxyReservation

logger = logging.getLogger(__name__)
PART = "game/alliance_dashboard.html"
READ_FRESH_SECONDS = 30 * 60          # a screen read longer ago than this must be read again before sending


class AllianceView(LoginRequiredMixin, View):
    def accounts(self):
        return GameAccount.objects.filter(active=True, account__active=True).select_related("account__node")

    def get(self, request):
        accounts = self.accounts().order_by("name", "server_id")
        if request.GET.get("account"):
            try:
                ga = get_object_or_404(accounts, pk=UUID(request.GET["account"]))
            except ValueError:
                return HttpResponse(status=400)
        else:
            ga = accounts.first()
        context = self.dashboard(request, ga) if ga else {}
        context["accounts"] = accounts
        partial = request.headers.get("HX-Target") == "alliance-result"
        return render(request, "game/alliance_dashboard.html" if partial else "game/alliance.html", context)

    def dashboard(self, request, ga):
        data = sync.info(ga)
        job = sync.active_job(ga)
        inputs = json.loads(job.inputs_json) if job else {}
        links = data.get("links", [])
        sections = data.get("sections", {})
        tabs = {"summary": "Resumo", "members": "Membros", "resources": "Recursos",
                "attacks": "Ataques", "troops": "Tropas", "applications": "Candidaturas",
                "treaties": "Tratados", "ranks": "Estatutos"}
        tabs = {k: v for k, v in tabs.items() if k in sync.allowed(data)}
        if any(k in links for k in alliance.ACTIONS):
            tabs["manage"] = "Ações"
        tab = request.GET.get("tab", "summary")
        if tab not in tabs:
            tab = "summary"
        section = sections.get(tab) or {}
        rows = section.get("rows", [])
        names = {r["id"]: r for r in sections.get("members", {}).get("rows", []) if r.get("id")}
        if tab == "resources":
            rows = [{**names.get(r["id"], {}), **r, "name": r.get("name") or
                     names.get(r["id"], {}).get("name") or "#" + r["id"]} for r in rows]
        q = request.GET.get("q", "").strip()[:100]
        number = request.GET.get("sort", "")
        online = request.GET.get("online") == "1"
        resource = request.GET.get("resource", "1")
        if resource not in ("0", "1", "2", "3", "4", "5"):
            resource = "1"
        minimum = request.GET.get("min", "")[:15]
        if not minimum.isdecimal():
            minimum = ""
        totals = []
        if tab in ("members", "resources"):
            rows = [r for r in rows if (not online or r.get("status") == "online") and
                    q.casefold() in (r["name"] + " " + r.get("cities", "")).casefold()]
            if tab == "resources":
                if minimum:
                    rows = [r for r in rows if r["values"][int(resource)] is not None
                            and r["values"][int(resource)] >= int(minimum)]
                for i in range(6):
                    values = [r["values"][i] for r in rows]
                    totals.append(sum(values) if values and None not in values else None)
                if number in ("0", "1", "2", "3", "4", "5"):
                    rows.sort(key=lambda r: r["values"][int(number)] if r["values"][int(number)] is not None else -1,
                              reverse=request.GET.get("dir") != "asc")
        size = request.GET.get("size", "20")
        page = Paginator(rows, int(size) if size in ("10", "20", "50") else 20).get_page(request.GET.get("page"))
        url = reverse("game:alliance") + "?account=" + str(ga.pk)
        query = request.GET.copy()
        query.pop("page", None)
        query.pop("account", None)
        query["tab"] = tab
        order = query.copy()
        order.pop("sort", None)
        order.pop("dir", None)
        return dict(ga=ga, data=data, sync_job=job, roles=sync.offices(data), tabs=tabs, tab=tab,
                    resource=resource, minimum=minimum, sizes=(10, 20, 50),
                    page=page, totals=totals, online=online, q=q, sort=number, direction=request.GET.get("dir"),
                    resources=list(zip(("Ouro","Madeira","Vinho","Mármore","Cristal","Enxofre"),
                                       ("gold","wood","wine","marble","glass","sulfur"))),
                    base_url=url, page_url=url+"&"+query.urlencode(), sort_url=url+"&"+order.urlencode(),
                    read_at=datetime.fromtimestamp(section["at"], timezone.utc) if section.get("at") else None,
                    can_update=tab in sync.VIEWS and inputs.get(tab, "off") != "off",
                    **(self.actions(ga, data, request.GET.get("form", "")) if tab == "manage" else {}))

    def actions(self, ga, data, chosen):
        """The "Ações" tab: each action the character may do, the screen its job read, the job on its way."""
        links = data.get("links", [])
        forms = (getattr(getattr(ga, "snapshot", None), "base_snapshot", None) or {}).get("alliance_forms") or {}
        running = alliance.active_action(ga)
        now = int(datetime.now(timezone.utc).timestamp())
        cards = []
        for key, (label, icon, risky) in alliance.ACTIONS.items():
            if key not in links:
                continue
            state = forms.get(key) or {}
            if state.get("tag") != data.get("tag"):
                state = {}
            fresh = state.get("stage") == "read" and now - int(state.get("at") or 0) <= READ_FRESH_SECONDS
            busy = bool(running and json.loads(running.inputs_json or "{}").get("key") == key)
            cards.append({"key": key, "label": label, "icon": icon, "risky": risky, "state": state, "fresh": fresh,
                          "busy": busy, "content": next((t["value"] for t in (state.get("form") or {}).get("textareas", [])), ""),
                          "homepage": next((t["value"] for t in (state.get("form") or {}).get("texts", [])
                                            if t["name"] == "homepage"), "")})
        if chosen not in [c["key"] for c in cards]:
            chosen = ""
        return {"action_cards": cards, "chosen": chosen, "running": running,
                "card": next((c for c in cards if c["key"] == chosen), None)}

    @transaction.atomic
    def update(self, request, ga, sections):
        """Ask the sync job (703) to read these sections now -- by job, never by manual control."""
        snapshot = AccountSnapshot.objects.select_for_update().get(game_account=ga)
        base = dict(snapshot.base_snapshot or {})
        data = sync.current(base)
        job = sync.active_job(ga)
        if job is None:
            tag = data.get("tag") or str((base.get("alliance") or {}).get("tag") or "").strip("[]")
            if not tag:
                raise alliance.Unavailable("Ainda sem a aliança desta personagem. Aguarde o próximo Verificar Status.")
            from apps.jobs.services.workflows import create_job_with_workflow
            inputs = {key: "manual" for key in sync.VIEWS}
            inputs.update(alliance_tag=tag, alliance_id=data.get("id") or "")
            job = create_job_with_workflow(account=ga.account, game_account=ga, node=ga.account.node,
                                           action_code=703, inputs=inputs, status="queued")
        job = type(job).objects.select_for_update().get(pk=job.pk)
        if job.status not in ("queued", "scheduled"):
            raise alliance.Unavailable("A leitura anterior ainda está rodando. Aguarde.")
        inputs = json.loads(job.inputs_json or "{}")
        if data.get("request"):
            raise alliance.Unavailable("Já existe uma leitura aguardando o agente.")
        wanted = [k for k in sections if k == "summary" or (k in sync.allowed(data) and inputs.get(k, "off") != "off")]
        if not wanted:
            raise alliance.Unavailable("Leitura desativada ou indisponível para esta personagem.")
        data = {**data, "request": {"sections": wanted, "token": uuid4().hex,
                                    "at": int(datetime.now(timezone.utc).timestamp())}}
        data.pop("timeout", None)
        base["embassy"] = data
        snapshot.base_snapshot = base
        snapshot.save(update_fields=["base_snapshot"])
        job.scheduled_for = datetime.now(timezone.utc)
        job.save(update_fields=["scheduled_for"])
        ga.snapshot = snapshot

    def _action_job(self, ga, inputs):
        from apps.jobs.services.workflows import create_job_with_workflow

        if not AccountProxyReservation.objects.filter(account=ga.account, proxy_profile__active=True).exists():
            raise alliance.Unavailable("Esta conta ainda não tem um proxy reservado.")
        if alliance.active_action(ga):
            raise alliance.Unavailable("Já existe uma ação na aliança em andamento para esta personagem.")
        return create_job_with_workflow(account=ga.account, game_account=ga, node=ga.account.node,
                                        action_code=704, inputs=inputs, status="queued")

    def read_screen(self, request, ga, key):
        data = sync.info(ga)
        if key not in alliance.ACTIONS or key not in data.get("links", []):
            raise alliance.Unavailable("A personagem não tem esta permissão na Embaixada.")
        self._action_job(ga, {"key": key, "stage": "read", "alliance_tag": data["tag"],
                              "alliance_id": data.get("id") or "", "request": uuid4().hex})

    def send(self, request, ga, key):
        data = sync.info(ga)
        card = next((c for c in self.actions(ga, data, key)["action_cards"] if c["key"] == key), None)
        if card is None or not card["fresh"]:
            raise alliance.Unavailable("Leia a tela de novo antes de confirmar.")
        state = card["state"]
        if request.POST.get("version") != state.get("version") or request.POST.get("confirm") != "yes":
            raise alliance.Unavailable("Confirme a ação para esta personagem.")
        inputs = {"key": key, "stage": "send", "alliance_tag": data["tag"], "alliance_id": data.get("id") or "",
                  "version": state["version"], "request": uuid4().hex}
        if card["risky"]:
            if request.POST.get("confirm_tag", "").strip().strip("[]").strip() != data["tag"]:
                raise alliance.Unavailable(f"Digite a tag [{data['tag']}] para confirmar.")
            form = state.get("form") or {}
            choices = {}
            for select in form.get("selects", []):
                value = request.POST.get("choice_" + select["name"], "")
                if value not in [o["value"] for o in select["options"]]:
                    raise alliance.Unavailable("Escolha uma das opções do jogo.")
                choices[select["name"]] = value
            for check in form.get("checks", []):
                if request.POST.get("check_" + check["name"]) == check["value"]:
                    choices[check["name"]] = check["value"]
            inputs.update(confirm_tag=data["tag"], choices=choices)
        else:
            content = request.POST.get("content", "").replace("\r\n", "\n")
            homepage = request.POST.get("homepage", "").strip()
            if not content.strip() or len(content) > 50000:
                raise alliance.Unavailable("Escreva o texto (até 50.000 caracteres).")
            if homepage and not homepage.startswith(("http://", "https://")):
                raise alliance.Unavailable("O endereço da página precisa começar com http:// ou https://.")
            inputs.update(content=content, homepage=homepage)
        self._action_job(ga, inputs)

    def post(self, request):
        try:
            ga = get_object_or_404(self.accounts(), pk=UUID(request.POST.get("account", "")))
        except ValueError:
            return HttpResponse(status=400)
        op, tab = request.POST.get("op", ""), request.POST.get("section") or "summary"
        try:
            if op == "read_now":
                self.update(request, ga, ["summary", *sync.VIEWS])
            elif "section" in request.POST and not op:
                self.update(request, ga, [request.POST["section"]])
            elif op == "form_read":
                self.read_screen(request, ga, request.POST.get("key", ""))
                tab = "manage"
            elif op == "form_send":
                self.send(request, ga, request.POST.get("key", ""))
                tab = "manage"
            else:
                return HttpResponse(status=400)
        except alliance.Unavailable as exc:
            if request.POST.get("reply") == "short":
                return HttpResponse(f'<span class="text-xs" style="color:var(--ik-bad)">{escape(str(exc))}</span>')
            ga = self.accounts().get(pk=ga.pk)
            context = self.dashboard(request, ga)
            context["error"] = str(exc)
            return render(request, PART, context)
        if request.POST.get("reply") == "short":
            return HttpResponse('<span class="text-xs text-muted"><i class="bi bi-arrow-repeat"></i> '
                                'Leitura pedida ao agente; reabra em instantes.</span>')
        ga = self.accounts().get(pk=ga.pk)
        request.GET = request.GET.copy()
        request.GET.setdefault("tab", tab)
        if op in ("form_read", "form_send"):
            request.GET.setdefault("form", request.POST.get("key", ""))
        return render(request, PART, self.dashboard(request, ga))
