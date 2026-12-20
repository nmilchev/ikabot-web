"""N-351: the alliance page. Everything by job: 703 reads the Embassy, 704 does what the player confirmed here."""
import json
import logging
import re
from datetime import datetime, timezone
from uuid import UUID, uuid4

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View

from apps.accounts.models import GameAccount
from apps.accounts.world_names import world_name
from apps.combat.services.report_parser import unit_icon
from apps.game import alliance
from apps.game import alliance_sync as sync
from apps.game.bbcode import ICONS as PAGE_ICONS, render as bbcode
from apps.game.safe_html import clean as clean_html
from apps.game.models import AccountSnapshot
from apps.proxy.models import AccountProxyReservation
from apps.jobs.services.eligibility import enabled_game_accounts

logger = logging.getLogger(__name__)
RESOURCES = [("gold", "Ouro", "icon_gold"), ("wood", "Madeira", "icon_wood"), ("wine", "Vinho", "icon_wine"),
             ("marble", "Mármore", "icon_marble"), ("crystal", "Cristal", "icon_glass"), ("sulfur", "Enxofre", "icon_sulfur")]
TABS = [("summary", "Resumo"), ("members", "Membros"), ("pages", "Páginas"), ("treaties", "Tratados"),
        ("military", "Militar"), ("offices", "Cargos e estatutos"), ("manage", "Gestão")]


def _when(ts):
    return datetime.fromtimestamp(ts, timezone.utc) if ts else None


# Each office: portrait of the advisor kit, accent color, what the game's Embassy menu gives it.
OFFICE_LOOK = {
    "Líder": ("mayor", "#b8862b", ["Aliança", "Cargos", "Liderança", "Pontos"]),
    "General": ("general", "#a33728", ["Tropas", "Ataques"]),
    "Diplomata": ("diplomat", "#2f6f9f", ["Tratados", "Página externa"]),
    "Secretário de Estado": ("scientist", "#4f7a3a", ["Recursos", "Estatutos", "Página interna", "Candidaturas"]),
}
OFFICE_KEYS = {"diplomat": "Diplomata", "general": "General", "homeSecretary": "Secretário de Estado"}


class AllianceAdvisorView(LoginRequiredMixin, View):
    """The advisor portrait shown beside an office (the kit the player chose for the account card)."""

    def get(self, request, kit, role):
        from apps.manual_control.gateway import _advisor_image

        return _advisor_image(f"advisors/{kit}/{role}.png") or HttpResponse(status=404)


class AllianceView(LoginRequiredMixin, View):
    def accounts(self):
        # 20/12: also blocked characters and disabled agents stay out
        return GameAccount.objects.filter(enabled_game_accounts()).select_related("account__node")

    # ------------------------------------------------------------------ reading
    def characters(self, accounts):
        """Every character of the organization with its alliance, without loading whole snapshots."""
        rows = {str(r["game_account_id"]): r for r in AccountSnapshot.objects.filter(game_account__in=accounts).values(
            "game_account_id", "base_snapshot__alliance", "base_snapshot__embassy__tag",
            "base_snapshot__embassy__name", "base_snapshot__embassy__links")}
        out = []
        for ga in accounts:
            row = rows.get(str(ga.pk), {})
            own = row.get("base_snapshot__alliance") or {}
            tag = row.get("base_snapshot__embassy__tag") or str(own.get("tag") or "").strip("[]")
            embassy = {"links": row.get("base_snapshot__embassy__links") or []}
            out.append({"id": str(ga.pk), "name": ga.name, "world": world_name(ga.server_id) or ga.server_id,
                        "tag": tag, "ally": row.get("base_snapshot__embassy__name") or "",
                        "roles": sync.offices(embassy) if tag else []})
        return out

    def get(self, request):
        accounts = list(self.accounts().order_by("name", "server_id"))
        chosen = request.GET.get("account")
        ga = None
        if chosen:
            try:
                ga = next((a for a in accounts if a.pk == UUID(chosen)), None)
            except ValueError:
                return HttpResponse(status=400)
            if ga is None:
                return HttpResponse(status=404)
        characters = self.characters(accounts)
        if ga is None and accounts:
            first = next((c for c in characters if c["tag"]), characters[0])
            ga = next(a for a in accounts if str(a.pk) == first["id"])
        context = {"characters": characters, "chars_json": characters,
                   "alliances": len({(c["world"], c["tag"]) for c in characters if c["tag"]}),
                   "without": sum(1 for c in characters if not c["tag"])}
        if ga:
            context.update(self.dashboard(request, ga))
        return render(request, "game/alliance.html", context)

    def dashboard(self, request, ga):
        data = sync.info(ga)
        sections = data.get("sections", {})
        links = data.get("links", [])
        members = sections.get("members", {}).get("rows") or []
        own = next((m for m in members if m.get("own")), None)
        if own is None:          # the game marks the player's own row only for some ranks
            own = next((m for m in members if (m.get("name") or "").casefold() == (ga.name or "").casefold()), None)
            members = [{**m, "own": m is own} for m in members]
            own = next((m for m in members if m.get("own")), None)
        stock = {r["id"]: r["values"] for r in sections.get("resources", {}).get("rows") or []}
        hidden = {m["id"] for m in members if m.get("id") and not m.get("cities")}
        mapped, map_at = alliance.map_cities(ga, hidden) if hidden else ({}, None)
        roster = []
        for m in members:
            row = {**m, "values": stock.get(m.get("id"))}
            if m.get("id") in mapped:
                row.update(cities=mapped[m["id"]], city_count=len(mapped[m["id"]]), city_source="map")
            roster.append(row)
        cities_from_map = map_at if mapped else None
        allowed = sync.allowed(data) if data.get("tag") else []
        acts = {k: alliance.allowed(data, k, members) for k in alliance.ACTIONS}
        tabs = []
        for key, label in TABS:
            show = {"summary": bool(data.get("tag")), "members": "members" in allowed,
                    "pages": "pages" in allowed or acts["interior"] or acts["exterior"],
                    "treaties": "treaties" in allowed, "military": "attacks" in allowed or "troops" in allowed,
                    "offices": "offices" in allowed or "ranks" in allowed or acts["rank"],
                    "manage": acts["ally"] or acts["leader"] or "applications" in allowed}[key]
            if show:
                tabs.append((key, label))
        tab = request.GET.get("tab", "summary")
        if tab not in dict(tabs):
            tab = "summary"
        pages = {r.get("type"): {**r, **{k: "" for k in ("source", "homepage")            # the game's editor shows
                                         if (r.get(k) or "").strip() == alliance.EDITOR_BLANK}}  # "..." when unknown
                 for r in sections.get("pages", {}).get("rows") or []}
        page_views = {}
        for kind in ("interior", "exterior"):
            src = pages.get(kind, {}).get("source")
            if src:
                page_views[kind] = {"html": bbcode(src), "source": src, "homepage": pages[kind].get("homepage", "")}
        view = pages.get("view", {})
        if view.get("html"):     # as the game renders it to members: the source may not be readable, the result is
            page_views.setdefault("interior", {"source": None, "homepage": ""})["html"] = clean_html(view["html"])
        elif "interior" not in page_views and view.get("text"):
            page_views["interior"] = {"html": bbcode(view["text"]), "source": None, "homepage": ""}
        public = pages.get("public", {})
        if public.get("html"):   # the alliance's public page, as any player sees it (plain members included)
            page_views.setdefault("exterior", {"source": None, "homepage": ""})["html"] = clean_html(public["html"])
        troops = sections.get("troops", {}).get("rows") or []
        names = troops[0].get("unit_names", {}) if troops else {}
        units = [{"id": u, "name": n, "icon": unit_icon(u)} for u, n in names.items()
                 if any(r["units"].get(u) for r in troops)]
        attacks = sections.get("attacks", {}).get("rows") or []
        forms = (getattr(getattr(ga, "snapshot", None), "base_snapshot", None) or {}).get("alliance_forms") or {}
        results = {k: v for k, v in forms.items() if k in alliance.ACTIONS and v.get("tag") == data.get("tag")}
        running = alliance.active_action(ga)
        offices = sections.get("offices", {}).get("rows") or []
        for row in offices:
            row["label"] = alliance.OFFICE_NAMES.get(row.get("office"), row.get("office"))
        from apps.game.services.card_prefs import advisor_kit

        kit = advisor_kit(request.user, ga)
        kit = "ikabot" if kit == "original" else kit
        look = {name: {"name": name, "img": reverse("game:alliance-advisor", args=[kit, role]), "color": color,
                       "powers": powers} for name, (role, color, powers) in OFFICE_LOOK.items()}
        leader = next((m for m in members if "Líder" in (m.get("rank") or "")), None)
        holders = {OFFICE_KEYS[o["office"]]: o.get("name") or "—" for o in offices if o.get("office") in OFFICE_KEYS}
        if leader:
            holders["Líder"] = leader.get("name")
        office_cards = [{**look[name], "holder": holders[name]} for name in OFFICE_LOOK if name in holders]
        return dict(
            look=look, office_cards=office_cards, look_json={k: {"img": v["img"], "color": v["color"]} for k, v in look.items()},
            ga=ga, data=data, links=links, tabs=tabs, tab=tab, acts=acts, own=own,
            roles=sync.offices(data, own.get("id") if own else ""), sync_job=sync.active_job(ga),
            running=running, running_label=alliance.ACTIONS.get(
                json.loads(running.inputs_json or "{}").get("key"), ("", "Ação"))[1] if running else "",
            results=results,
            facts=data.get("facts", []), members=roster, member_count=len(members), cities_from_map=cities_from_map,
            online=sum(1 for m in members if m.get("status") == "online"),
            ranks=[{**r, "permissions": [alliance.RANK_PERMISSIONS.get(p, p) for p in r.get("permissions") or []
                                         if p in alliance.RANK_PERMISSIONS]}
                   for r in sections.get("ranks", {}).get("rows") or []], offices=offices,
            rank_permissions=alliance.RANK_PERMISSIONS, forum_rights=alliance.FORUM_RIGHTS,
            page_icons=list(PAGE_ICONS.items()),
            applications=sections.get("applications", {}).get("rows") or [],
            treaties=sections.get("treaties", {}).get("rows") or [],
            treaty_kinds=list((sections.get("treaties", {}).get("rows") or [{}])[0].get("counts", {}))[:-1],
            troops=troops, units=units,
            attacks_in=[a for a in attacks if a.get("direction") == "in"],
            attacks_out=[a for a in attacks if a.get("direction") == "out"],
            pages=page_views, resources=RESOURCES, has_resources=bool(stock),
            read={k: _when(v.get("at")) for k, v in sections.items()},
            errors=data.get("errors", []), world=world_name(ga.server_id) or ga.server_id,
            circular_limit=alliance.CIRCULAR_LIMIT,
            page_kinds=[(k, label) for k, label in (("interior", "página interna"), ("exterior", "página externa"))
                        if acts[k]],
            page_src={k: {"source": (pages.get(k) or {}).get("source") or "",
                          "homepage": (pages.get(k) or {}).get("homepage") or ""} for k in ("interior", "exterior") if acts[k]},
            ally_form={"name": data.get("name", ""), "tag": data.get("tag", ""),
                       "shortdesc": next((v for k, v in data.get("facts", []) if k.startswith("Descrição")), "")},
        )

    # ------------------------------------------------------------------ reading on demand (703)
    @transaction.atomic
    def update(self, request, ga, sections):
        """Ask the sync job (703) to read these sections now -- by job, never by manual control."""
        snapshot = AccountSnapshot.objects.select_for_update().get(game_account=ga)
        base = dict(snapshot.base_snapshot or {})
        data = sync.current(base)
        job = sync.active_job(ga)
        if job is None:
            tag = data.get("tag") or str((base.get("alliance") or {}).get("tag") or "").strip("[]")
            from apps.jobs.services.workflows import create_job_with_workflow
            inputs = {key: "manual" for key in sync.VIEWS}
            inputs.update(alliance_tag=tag, alliance_id=data.get("id") or "")
            job = create_job_with_workflow(account=ga.account, game_account=ga, node=ga.account.node,
                                           action_code=703, inputs=inputs, status="queued")
        job = type(job).objects.select_for_update().get(pk=job.pk)
        if job.status not in ("queued", "scheduled"):
            raise alliance.Unavailable("A leitura anterior ainda está rodando. Aguarde.")
        inputs = json.loads(job.inputs_json or "{}")
        added = {k: "manual" for k in sync.VIEWS if k not in inputs}  # sections newer than the job: read on demand
        if added:
            inputs.update(added)
            job.inputs_json = json.dumps(inputs)
            job.save(update_fields=["inputs_json"])
        if data.get("request"):
            raise alliance.Unavailable("Já existe uma leitura aguardando o agente.")
        known = sync.allowed(data) if data.get("tag") else list(sync.VIEWS)  # first reading: skips what it cannot see
        wanted = [k for k in sections if k == "summary" or (k in known and inputs.get(k, "off") != "off")]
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

    # ------------------------------------------------------------------ actions (704)
    def act(self, request, ga, key):
        """Validate what the player confirmed and queue the 704 job that sends it once."""
        if key not in alliance.ACTIONS:
            raise alliance.Unavailable("Ação desconhecida.")
        data = sync.info(ga)
        if not data.get("tag"):
            raise alliance.Unavailable("A Embaixada desta personagem ainda não foi lida.")
        sections = data.get("sections", {})
        members = sections.get("members", {}).get("rows") or []
        if not alliance.allowed(data, key, members):
            raise alliance.Unavailable("A personagem não tem esta permissão na Embaixada.")
        if request.POST.get("confirm") != "yes":
            raise alliance.Unavailable("Confirme antes de enviar.")
        post = request.POST
        inputs = {"key": key, "alliance_tag": data["tag"], "alliance_id": data.get("id") or "", "request": uuid4().hex}
        ids = {m["id"] for m in members if m.get("id")}
        if key == "circular":
            content = post.get("content", "").replace("\r\n", "\n").strip()
            if not content or len(content) > alliance.CIRCULAR_LIMIT:
                raise alliance.Unavailable(f"Escreva a mensagem (até {alliance.CIRCULAR_LIMIT} caracteres).")
            inputs["content"] = content
        elif key in ("interior", "exterior"):
            text = post.get("text", "").replace("\r\n", "\n")
            homepage = post.get("homepage", "").strip()
            if len(text) > alliance.PAGE_LIMIT:
                raise alliance.Unavailable("O texto passou de 50.000 caracteres.")
            if homepage and not re.match(r"^https?://\S+$", homepage):
                raise alliance.Unavailable("O endereço precisa começar com http:// ou https://.")
            inputs.update(text=text, homepage=homepage)
        elif key == "offices":
            for office in alliance.OFFICE_NAMES:
                value = post.get(office, "")
                if value not in ids:
                    raise alliance.Unavailable("Escolha um membro da aliança para cada cargo.")
                inputs[office] = value
        elif key == "rank":
            target, rid = post.get("with", ""), post.get("rid", "")
            member = next((m for m in members if m.get("id") == target), None)
            if not member or not member.get("can_assign") or not rid.isdigit():
                raise alliance.Unavailable("Escolha o membro e o estatuto.")
            inputs.update({"with": target, "rid": rid})
        elif key == "ally":
            name, tag = post.get("name", "").strip(), post.get("tag", "").strip()
            shortdesc = " ".join(post.get("shortdesc", "").split())
            if not (3 <= len(name) <= alliance.ALLY_NAME_LIMIT) or not (2 <= len(tag) <= 5) or len(shortdesc) > 300:
                raise alliance.Unavailable(f"Nome de 3 a {alliance.ALLY_NAME_LIMIT} letras, tag de 2 a 5 e descrição até 300.")
            if not alliance.ALLY_TEXT.match(name) or (shortdesc and not alliance.ALLY_TEXT.match(shortdesc)):
                raise alliance.Unavailable("O jogo só aceita letras sem acento, números e espaços no nome e na descrição.")
            inputs.update(name=name, tag=tag, shortdesc=shortdesc)
        elif key == "addrank":
            name = post.get("rank_name", "").strip()
            known = {r.get("name", "").casefold() for r in sections.get("ranks", {}).get("rows") or []}
            if not (1 <= len(name) <= 30) or name.casefold() in known:
                raise alliance.Unavailable("Dê um nome novo ao estatuto (até 30 letras).")
            perms = post.getlist("permissions")
            if any(p not in alliance.RANK_PERMISSIONS for p in perms) or post.get("forum", "0") not in alliance.FORUM_RIGHTS:
                raise alliance.Unavailable("Permissão desconhecida.")
            special = post.get("mode") == "special"
            points = post.get("points", "0").strip() or "0"
            if not special and not points.isdigit():
                raise alliance.Unavailable("Informe os pontos para a promoção automática.")
            inputs.update(rank_name=name, special=special, points="" if special else points,
                          permissions=perms, forum=post.get("forum", "0"))
        elif key == "leader":
            leader = post.get("leader", "")
            if leader not in ids or (next((m for m in members if m.get("own")), {}) or {}).get("id") == leader:
                raise alliance.Unavailable("Escolha o novo líder entre os membros.")
            if post.get("confirm_tag", "").strip().strip("[]").strip() != data["tag"]:
                raise alliance.Unavailable(f"Digite a tag [{data['tag']}] para confirmar.")
            inputs.update(leader=leader, confirm_tag=data["tag"])
        if not AccountProxyReservation.objects.filter(account=ga.account, proxy_profile__active=True).exists():
            raise alliance.Unavailable("Esta conta ainda não tem um proxy reservado.")
        if alliance.active_action(ga):
            raise alliance.Unavailable("Já existe uma ação na aliança em andamento para esta personagem.")
        from apps.jobs.services.workflows import create_job_with_workflow
        create_job_with_workflow(account=ga.account, game_account=ga, node=ga.account.node,
                                 action_code=704, inputs=inputs, status="queued")
        return alliance.ACTIONS[key][1]

    def post(self, request):
        try:
            ga = get_object_or_404(self.accounts(), pk=UUID(request.POST.get("account", "")))
        except ValueError:
            return HttpResponse(status=400)
        op, tab = request.POST.get("op", ""), request.POST.get("tab", "summary")
        try:
            if op == "read_now":
                self.update(request, ga, ["summary", *sync.VIEWS])
                messages.success(request, "Leitura pedida ao agente.")
            elif op == "act":
                label = self.act(request, ga, request.POST.get("key", ""))
                messages.success(request, f"{label}: job criado. O agente envia uma vez e confere no jogo.")
            else:
                return HttpResponse(status=400)
        except alliance.Unavailable as exc:
            messages.error(request, str(exc))
        return redirect(f"{reverse('game:alliance')}?account={ga.pk}&tab={tab}")
