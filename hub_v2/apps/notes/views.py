from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.shortcuts import redirect
from django.shortcuts import get_object_or_404
from django.urls import reverse_lazy
from django.utils import timezone
from django.views import View
from django.views.generic import CreateView, DetailView, ListView, UpdateView

from apps.accounts.models import Node
from apps.accounts.services.agent_versions import classify_agent_version

from .forms import NoteEventForm, NoteForm
from .models import ChangeLogEntry, Note, NoteEvent
from .services import clear_release_cache, get_registry_release


def _actor_label(request) -> str:
    user = getattr(request, "user", None)
    if user and getattr(user, "is_authenticated", False):
        return str(user.get_username() or user)
    return "sistema"


def _record_note_event(note: Note, event_type: str, message: str, actor_label: str = "", **metadata):
    return NoteEvent.objects.create(
        note=note,
        event_type=event_type,
        message=message,
        actor_label=actor_label,
        metadata=metadata,
    )


class NoteListView(LoginRequiredMixin, ListView):
    model = Note
    template_name = "notes/list.html"
    context_object_name = "notes"
    paginate_by = 30

    def get_queryset(self):
        qs = Note.objects.select_related("created_by")
        status = self._status_filter()
        note_type = (self.request.GET.get("type") or "").strip()
        priority = (self.request.GET.get("priority") or "").strip()
        q = (self.request.GET.get("q") or "").strip()
        if status == "active":
            qs = qs.exclude(status__in=["done", "archived"])
        elif status != "all":          # N-314: "Todas" shows every note
            qs = qs.filter(status=status)
        if note_type:
            qs = qs.filter(note_type=note_type)
        if priority:
            qs = qs.filter(priority=priority)
        if q:
            qs = qs.filter(Q(title__icontains=q) | Q(body__icontains=q) | Q(tags__icontains=q))
        # N-314: most recently touched first — grouped by the status code, the open ones fell to the later pages
        return qs.order_by("-updated_at")

    def _status_filter(self) -> str:
        status = (self.request.GET.get("status") or "").strip()
        if status == "all" or status in dict(Note.STATUS_CHOICES):
            return status
        return "active"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["status_filter"] = self._status_filter()
        ctx["status_label"] = dict(Note.STATUS_CHOICES).get(ctx["status_filter"], "Todas" if ctx["status_filter"] == "all" else "")
        ctx["type_filter"] = (self.request.GET.get("type") or "").strip()
        ctx["priority_filter"] = (self.request.GET.get("priority") or "").strip()
        ctx["q"] = (self.request.GET.get("q") or "").strip()
        # N-314: the page links keep the filters
        params = self.request.GET.copy()
        params.pop("page", None)
        ctx["page_query"] = params.urlencode()
        ctx["status_choices"] = Note.STATUS_CHOICES
        ctx["type_choices"] = Note.TYPE_CHOICES
        ctx["priority_choices"] = Note.PRIORITY_CHOICES
        ctx["open_count"] = Note.objects.exclude(status__in=["done", "archived"]).count()
        ctx["waiting_count"] = Note.objects.filter(status="open").count()
        ctx["authorized_count"] = Note.objects.filter(status="authorized").count()
        ctx["done_count"] = Note.objects.filter(status="done").count()
        ctx["doing_count"] = Note.objects.filter(status="doing").count()
        ctx["pending_approval_count"] = Note.objects.filter(status="pending_approval").count()
        ctx["urgent_count"] = Note.objects.filter(priority="urgent").exclude(status__in=["done", "archived"]).count()
        ctx["has_filters"] = bool(
            ctx["q"]
            or ctx["type_filter"]
            or ctx["priority_filter"]
            or ctx["status_filter"] != "active"
        )
        return ctx


class NoteDetailView(LoginRequiredMixin, DetailView):
    model = Note
    template_name = "notes/detail.html"
    context_object_name = "note"

    def get_queryset(self):
        return Note.objects.select_related("created_by").prefetch_related("changes", "events")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["event_form"] = NoteEventForm()
        return ctx


class NoteCreateView(LoginRequiredMixin, CreateView):
    model = Note
    form_class = NoteForm
    template_name = "notes/form.html"
    success_url = reverse_lazy("notes:list")

    def form_valid(self, form):
        form.instance.created_by = self.request.user
        response = super().form_valid(form)
        _record_note_event(self.object, "created", "Nota criada.", _actor_label(self.request))
        messages.success(self.request, f"Nota {self.object.code} criada.")
        return response


class NoteUpdateView(LoginRequiredMixin, UpdateView):
    model = Note
    form_class = NoteForm
    template_name = "notes/form.html"

    def get_success_url(self):
        return reverse_lazy("notes:detail", kwargs={"pk": self.object.pk})

    def form_valid(self, form):
        old_status = Note.objects.filter(pk=self.object.pk).values_list("status", flat=True).first()
        response = super().form_valid(form)
        if old_status != self.object.status:
            event_type = "authorized" if self.object.status == "authorized" else "status_change"
            _record_note_event(
                self.object,
                event_type,
                f"Status alterado de {old_status or '-'} para {self.object.status}.",
                _actor_label(self.request),
                old_status=old_status,
                new_status=self.object.status,
            )
        else:
            _record_note_event(self.object, "progress", "Nota atualizada.", _actor_label(self.request))
        messages.success(self.request, "Nota atualizada.")
        return response


class NoteClaimView(LoginRequiredMixin, View):
    def post(self, request, pk):
        note = get_object_or_404(Note, pk=pk)
        actor = request.POST.get("actor_label") or _actor_label(request)
        note.status = "doing"
        note.claimed_by_label = actor
        note.claimed_at = timezone.now()
        note.save(update_fields=["status", "claimed_by_label", "claimed_at", "updated_at"])
        _record_note_event(note, "claimed", f"Task assumida por {actor}.", actor)
        messages.success(request, f"{note.code} assumida por {actor}.")
        return redirect("notes:detail", pk=note.pk)


def _back_or_detail(request, note):
    """N-322: a button on the notes list stays on the list (it used to open the note)."""
    from django.utils.http import url_has_allowed_host_and_scheme

    target = request.POST.get("next") or ""
    if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()},
                                                  require_https=request.is_secure()):
        return redirect(target)
    return redirect("notes:detail", pk=note.pk)


class NoteDoneView(LoginRequiredMixin, View):
    def post(self, request, pk):
        note = get_object_or_404(Note, pk=pk)
        if note.status == "done":
            messages.info(request, "Nota já concluída.")
            return _back_or_detail(request, note)
        note.status = "pending_approval"
        note.completed_at = None
        note.save(update_fields=["status", "completed_at", "updated_at"])
        _record_note_event(
            note,
            "approval_requested",
            "Entrega enviada para aprovação. Revise as informações, validações e pendências registradas antes de concluir.",
            _actor_label(request),
        )
        messages.success(request, f"{note.code} enviada para aprovação.")
        return _back_or_detail(request, note)


class NoteApproveView(LoginRequiredMixin, View):
    def post(self, request, pk):
        note = get_object_or_404(Note, pk=pk, status="pending_approval")
        actor = _actor_label(request)
        _record_note_event(note, "approved", "Entrega aprovada.", actor)
        note.status = "done"
        note.completed_at = timezone.now()
        note.save(update_fields=["status", "completed_at", "updated_at"])
        _record_note_event(note, "completed", "Nota concluída após aprovação.", actor)
        messages.success(request, f"{note.code} concluída.")
        return _back_or_detail(request, note)


class NoteEventCreateView(LoginRequiredMixin, View):
    def post(self, request, pk):
        note = get_object_or_404(Note, pk=pk)
        form = NoteEventForm(request.POST)
        if form.is_valid():
            event = form.save(commit=False)
            event.note = note
            event.actor_label = _actor_label(request)
            event.save()
            messages.success(request, "Histórico registrado.")
        else:
            messages.error(request, "Não foi possível registrar o histórico.")
        return redirect("notes:detail", pk=note.pk)


class ChangeLogListView(LoginRequiredMixin, ListView):
    model = ChangeLogEntry
    template_name = "notes/changelog.html"
    context_object_name = "entries"
    paginate_by = 40

    def get_queryset(self):
        qs = ChangeLogEntry.objects.select_related("created_by", "note")
        component = (self.request.GET.get("component") or "").strip()
        visibility = (self.request.GET.get("visibility") or "").strip()
        if component:
            qs = qs.filter(component=component)
        if visibility:
            qs = qs.filter(visibility=visibility)
        return qs.order_by("-created_at")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["component_filter"] = (self.request.GET.get("component") or "").strip()
        ctx["visibility_filter"] = (self.request.GET.get("visibility") or "").strip()
        ctx["component_choices"] = ChangeLogEntry.COMPONENT_CHOICES
        ctx["visibility_choices"] = ChangeLogEntry.VISIBILITY_CHOICES
        ctx["dev_count"] = ChangeLogEntry.objects.filter(visibility="dev").count()
        ctx["published_count"] = ChangeLogEntry.objects.filter(visibility="published").count()
        if self.request.GET.get("refresh") == "1":
            clear_release_cache()

        hub_release = get_registry_release("hub")
        agent_release = get_registry_release("agent")
        hub_version = str(settings.VERSION or "").strip()
        from apps.access_control.policy import allowed
        from apps.accounts.models import AgentUpdateRequest
        from apps.accounts.rollout import eligible
        from apps.orgs.services import DEFAULT_SLUG
        from django.db.models import OuterRef, Subquery

        global_view = allowed(self.request.user, "platform.releases.view")
        can_rollout = allowed(self.request.user, "platform.releases.manage")
        queryset = Node._base_manager if global_view else Node.objects
        last_request = AgentUpdateRequest._base_manager.filter(node_id=OuterRef("pk")).order_by("-created_at", "-pk")
        nodes = list(queryset.filter(active=True).select_related("docker_host", "organization")
                     .annotate(latest_update_id=Subquery(last_request.values("pk")[:1]))
                     .order_by("organization__name", "name"))
        latest = AgentUpdateRequest._base_manager.in_bulk(n.latest_update_id for n in nodes if n.latest_update_id)
        for node in nodes:
            node.release_state = classify_agent_version(
                node.agent_version,
                agent_release.version,
            )
            node.latest_update = latest.get(node.latest_update_id)
            node.central_update = bool(node.platform_managed or (node.organization and node.organization.slug == DEFAULT_SLUG))
            node.can_queue_update = can_rollout and node.central_update and eligible(node, agent_release) and (
                node.latest_update is None or node.latest_update.status not in {"queued", "running"}
            )
            if node.latest_update is not None and node.latest_update.status == "queued":
                from apps.accounts.node_drain import busy_jobs

                node.update_waiting_jobs = busy_jobs(node)       # N-261: what the queued update still waits for

        ctx.update(
            {
                "hub_release": hub_release,
                "hub_version": hub_version,
                "hub_state": classify_agent_version(
                    hub_version,
                    hub_release.version,
                ),
                "agent_release": agent_release,
                "agent_nodes": nodes,
                "global_rollout_view": global_view,
                "can_manage_rollout": can_rollout,
                "eligible_update_count": sum(node.can_queue_update for node in nodes),
                "agent_current_count": sum(
                    node.release_state.code == "current" for node in nodes
                ),
                "agent_update_count": sum(
                    node.release_state.code == "outdated" for node in nodes
                ),
                "hub_update_command": (
                    "docker compose pull hub && "
                    "docker compose up -d --no-deps --wait hub"
                ),
                "agent_update_command": (
                    "docker compose pull <servico-do-agent> && "
                    "docker compose up -d --no-deps <servico-do-agent>"
                ),
            }
        )
        return ctx


class GlobalAgentUpdateView(LoginRequiredMixin, View):
    def post(self, request, pk=None):
        from apps.access_control.policy import allowed
        from apps.accounts.rollout import centrally_managed_nodes, enqueue
        from apps.accounts.models import AgentUpdateRequest

        if not allowed(request.user, "platform.releases.manage"):
            raise PermissionDenied
        nodes = centrally_managed_nodes().filter(active=True)
        if pk:
            node = get_object_or_404(nodes, pk=pk)
            if request.POST.get("cancel") == "1":
                cancelled = AgentUpdateRequest._base_manager.filter(node=node, status="queued").update(
                    status="cancelled", finished_at=timezone.now(), updated_at=timezone.now(),
                    status_message="Cancelada antes de ser aplicada.",
                )
                if cancelled:
                    messages.success(request, "Atualização cancelada.")
                return redirect("notes:changelog")
            nodes = nodes.filter(pk=pk)
        release = get_registry_release("agent")
        if not release.version or request.POST.get("version") != release.version or release.error:
            messages.warning(request, "A versão disponível mudou ou está indisponível. Confira antes de atualizar.")
        else:
            count = enqueue(nodes, release, request.user)
            if count:
                messages.success(request, f"Solicitações na fila: {count}. Os jobs em execução podem terminar.")
            else:
                messages.info(request, "Nenhum agente elegível para uma nova solicitação.")
        return redirect("notes:changelog")
