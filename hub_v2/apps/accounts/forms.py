"""
Forms for Node and Account CRUD.
"""

from django import forms
from django.db import models
from django.utils.translation import get_language

from core.encryption import encrypt, decrypt
from apps.proxy.models import ProxyProfile
from .models import Account, DockerHost, Node


def _english_ui() -> bool:
    return (get_language() or "pt").lower().startswith("en")


class DockerHostForm(forms.ModelForm):
    class Meta:
        model = DockerHost
        fields = ["name", "description", "active"]
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-input", "placeholder": "ex: docker-escritorio"}),
            "description": forms.Textarea(attrs={"class": "form-input", "rows": 2}),
        }


# ── Node Forms ──

class _NodeFormBase(forms.ModelForm):
    """Shared logic for Node create/edit — proxy select + auto-sync."""

    proxy_profile = forms.ModelChoiceField(
        queryset=ProxyProfile.objects.filter(active=True),
        required=False,
        label="Proxy",
        empty_label="— Sem proxy —",
        widget=forms.Select(attrs={"class": "form-input"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if _english_ui():
            self.fields["docker_host"].label = "Docker host"
            self.fields["name"].label = "Name"
            self.fields["description"].label = "Description"
            self.fields["location"].label = "Location"
            self.fields["external_ip"].label = "Expected agent IP"
            self.fields["proxy_profile"].label = "Proxy"
            self.fields["proxy_profile"].empty_label = "— No proxy —"
        if self.instance and self.instance.pk:
            # Pre-select the currently assigned proxy
            try:
                self.fields["proxy_profile"].initial = self.instance.proxy_profile
            except ProxyProfile.DoesNotExist:
                pass
        # Show unassigned proxies + the one currently assigned to this node.
        # N-298: never one a lobby or another node already used (only never-used ones, or this node's own)
        saved = bool(self.instance and self.instance.pk)
        mine = models.Q(owner_node=self.instance, owner_account__isnull=True) if saved else models.Q(pk__in=[])
        current = models.Q(assigned_node=self.instance) if saved else models.Q(pk__in=[])
        unused = models.Q(assigned_node__isnull=True, account_reservation__isnull=True) & (models.Q(owned_since__isnull=True) | mine)
        qs = ProxyProfile.objects.filter(active=True).filter(current | unused)
        self.fields["proxy_profile"].queryset = qs

    def save(self, commit=True):
        instance = super().save(commit=False)
        new_profile = self.cleaned_data.get("proxy_profile")

        # Get old assignment
        old_profile = None
        if instance.pk:
            try:
                old_profile = instance.proxy_profile
            except ProxyProfile.DoesNotExist:
                pass

        if commit:
            # Update Node.proxy from profile
            instance.proxy = new_profile.proxy_url if new_profile else ""
            instance.save()

            # Unassign old proxy if changed
            if old_profile and old_profile != new_profile:
                old_profile.assigned_node = None
                old_profile.save(update_fields=["assigned_node"])

            # Assign new proxy
            if new_profile and new_profile.assigned_node != instance:
                new_profile.assigned_node = instance
                new_profile.save(update_fields=["assigned_node"])
            elif not new_profile and old_profile:
                # Cleared proxy — already unassigned above
                pass

        return instance


class NodeCreateForm(_NodeFormBase):
    class Meta:
        model = Node
        fields = ["docker_host", "name", "description", "location", "external_ip"]
        widgets = {
            "docker_host": forms.Select(attrs={"class": "form-input"}),
            "name": forms.TextInput(attrs={"class": "form-input", "placeholder": "ex: vps-us-east-1"}),
            "description": forms.Textarea(attrs={"class": "form-input", "rows": 2}),
            "location": forms.TextInput(attrs={"class": "form-input", "placeholder": "ex: São Paulo, BR"}),
            "external_ip": forms.TextInput(attrs={"class": "form-input", "placeholder": "IP esperado do agent"}),
        }


class NodeEditForm(_NodeFormBase):
    class Meta:
        model = Node
        fields = ["docker_host", "name", "description", "location", "external_ip", "active"]
        widgets = {
            "docker_host": forms.Select(attrs={"class": "form-input"}),
            "name": forms.TextInput(attrs={"class": "form-input"}),
            "description": forms.Textarea(attrs={"class": "form-input", "rows": 2}),
            "location": forms.TextInput(attrs={"class": "form-input"}),
            "external_ip": forms.TextInput(attrs={"class": "form-input"}),
        }


# ── Account (Lobby) Forms ──

GF_TOKEN_COOKIE = "gf-token-production="


def normalize_gf_token(raw: str) -> str:
    """N-318: the lobby token as pasted — only the value, the "gf-token-production=value" cookie, or the whole cookie
    line of the page — becomes just the value. Raises ValidationError when there is no token in it."""
    text = (raw or "").strip().strip("'\"`").strip()
    if not text:
        return ""
    if GF_TOKEN_COOKIE in text:
        text = text.split(GF_TOKEN_COOKIE, 1)[1].split(";", 1)[0]
    elif ";" in text or "=" in text:
        raise forms.ValidationError(
            "I could not find gf-token-production in the pasted text. Use Copy command."
            if _english_ui() else "Não achei o gf-token-production no que foi colado. Use o botão Copiar comando."
        )
    text = text.strip().strip("'\"`").strip()
    if len(text) < 16 or any(ch.isspace() for ch in text):
        raise forms.ValidationError(
            "This does not look like a lobby token. Use Copy command."
            if _english_ui() else "Esse texto não parece um token do lobby. Use o botão Copiar comando."
        )
    return text

class AccountCreateForm(forms.ModelForm):
    password = forms.CharField(
        widget=forms.PasswordInput(attrs={"class": "form-input", "autocomplete": "new-password"}),
        help_text="Senha do GameForge. Será armazenada com criptografia Fernet.",
    )
    gf_token = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form-input", "rows": 2, "placeholder": "gf-token-production cookie"}),
        help_text="Token gf-token-production (opcional). Será criptografado.",
    )

    class Meta:
        model = Account
        fields = ["node", "label", "email", "password", "gf_token", "notes"]
        labels = {"node": "Nó", "label": "Nome", "email": "E-mail do GameForge", "notes": "Observações"}
        help_texts = {"label": "", "email": "", "notes": ""}
        widgets = {
            "node": forms.Select(attrs={"class": "form-input"}),
            "label": forms.TextInput(attrs={"class": "form-input", "placeholder": "ex: Conta Principal"}),
            "email": forms.EmailInput(attrs={"class": "form-input"}),
            "notes": forms.Textarea(attrs={"class": "form-input", "rows": 2}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # A blank node means "use the platform agent".  AccountCreateView
        # resolves it after the form is valid, so the user does not need to
        # create a waiting node or reserve a proxy manually.
        self.fields["node"].required = False
        # N-207: a platform node runs one account: once it has one, it is not offered again
        busy = Node.objects.filter(platform_managed=True).filter(
            models.Q(accounts__isnull=False) | models.Q(docker_host__isnull=False)
        ).values_list("pk", flat=True)
        self.fields["node"].queryset = Node.objects.filter(active=True).exclude(pk__in=list(busy)).order_by("name")
        self.fields["node"].empty_label = "Choose a node" if _english_ui() else "Escolha o nó"
        self.fields["node"].error_messages["required"] = (
            "Choose the node that will run this account."
            if _english_ui() else "Escolha o nó que vai jogar por esta conta."
        )
        self.fields["password"].label = "GameForge password" if _english_ui() else "Senha do GameForge"
        self.fields["password"].help_text = ""
        self.fields["gf_token"].label = "Lobby token" if _english_ui() else "Token do lobby"
        self.fields["gf_token"].help_text = ""
        self.fields["gf_token"].widget.attrs["placeholder"] = (
            "paste the gf-token-production cookie here" if _english_ui() else "cole aqui o gf-token-production"
        )
        self.fields["label"].widget.attrs["placeholder"] = "e.g. Main account" if _english_ui() else "ex.: Principal"
        if _english_ui():
            self.fields["node"].label = "Node"
            self.fields["label"].label = "Label"
            self.fields["email"].label = "GameForge email"
            self.fields["notes"].label = "Notes"

    def clean_gf_token(self):
        return normalize_gf_token(self.cleaned_data.get("gf_token", ""))

    def save(self, commit=True):
        instance = super().save(commit=False)
        instance.password_enc = encrypt(self.cleaned_data["password"])
        gf_token = self.cleaned_data.get("gf_token", "")
        if gf_token:
            instance.gf_token_enc = encrypt(gf_token)
        if commit:
            instance.save()
        return instance


class AccountEditForm(forms.ModelForm):
    password = forms.CharField(
        required=False,
        widget=forms.PasswordInput(attrs={"class": "form-input", "autocomplete": "new-password"}),
        help_text="Deixe em branco para manter a senha atual.",
    )
    gf_token = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form-input", "rows": 2}),
        help_text="Deixe em branco para manter o token atual. Será criptografado.",
    )

    class Meta:
        model = Account
        fields = ["node", "label", "email", "password", "gf_token", "notes", "active"]
        widgets = {
            "node": forms.Select(attrs={"class": "form-input"}),
            "label": forms.TextInput(attrs={"class": "form-input"}),
            "email": forms.EmailInput(attrs={"class": "form-input"}),
            "notes": forms.Textarea(attrs={"class": "form-input", "rows": 2}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['node'].queryset = Node.objects.filter(active=True).filter(
            models.Q(platform_managed=False) | models.Q(pk=self.instance.node_id))
        if _english_ui():
            self.fields["node"].label = "Node"
            self.fields["label"].label = "Label"
            self.fields["email"].label = "GameForge email"
            self.fields["password"].label = "New GameForge password"
            self.fields["password"].help_text = "Leave blank to keep the current password."
            self.fields["gf_token"].label = "Lobby token"
            self.fields["gf_token"].help_text = "Leave blank to keep the current token."
            self.fields["notes"].label = "Notes"
        if self.instance.platform_agent:
            self.fields['node'].disabled = True
            self.fields['node'].help_text = (
                'Disable the platform agent before changing the node.'
                if _english_ui() else 'Desative o agente da plataforma antes de trocar o no.'
            )

    def clean_gf_token(self):
        return normalize_gf_token(self.cleaned_data.get("gf_token", ""))

    def save(self, commit=True):
        instance = super().save(commit=False)
        new_password = self.cleaned_data.get("password")
        if new_password:
            instance.password_enc = encrypt(new_password)
        gf_token = self.cleaned_data.get("gf_token", "")
        if gf_token:
            instance.gf_token_enc = encrypt(gf_token)
        if commit:
            instance.save()
        return instance
