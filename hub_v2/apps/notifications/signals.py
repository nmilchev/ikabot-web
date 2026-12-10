"""N-235: security notices, from what the audit already records (login, password, e-mail)."""
from __future__ import annotations

import re
from datetime import timedelta

from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone

_ACCOUNT_CHANGES = {
    "user.password": "Sua senha foi trocada",
    "user.password_reset": "Sua senha foi redefinida pelo e-mail",
    "user.email_changed": "O e-mail da sua conta foi trocado",
}


def device_of(user_agent: str) -> str:
    """"Windows · Chrome" -- the kind of device, never the address it came from."""
    ua = user_agent or ""
    system = next((name for token, name in (("Windows", "Windows"), ("Android", "Android"), ("iPhone", "iPhone"),
                                            ("iPad", "iPad"), ("Mac OS", "Mac"), ("Linux", "Linux")) if token in ua), "")
    browser = next((name for token, name in (("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"),
                                             ("Chrome/", "Chrome"), ("Safari/", "Safari")) if token in ua), "")
    return " · ".join(part for part in (system, browser) if part) or "aparelho desconhecido"


@receiver(post_save, sender="audit.AuditEvent")
def security_notice(sender, instance, created, raw=False, **kwargs):
    if raw or not created or instance.actor_id is None or instance.result != "ok":
        return
    from . import services

    user = instance.actor
    if instance.action == "login":
        device = device_of(instance.user_agent)
        earlier = (sender.objects.filter(actor_id=user.pk, action="login", created_at__lte=instance.created_at,
                                         created_at__gte=timezone.now() - timedelta(days=90))
                   .exclude(pk=instance.pk).values_list("user_agent", flat=True)[:200])
        known = [device_of(ua) for ua in earlier]
        if not known or device in known:
            return                       # the first login ever, or a device already seen
        services.deliver([user], kind="login", title="Novo acesso à sua conta",
                         body=f"{device} · {timezone.localtime(instance.created_at):%d/%m %H:%M} · não foi você? Troque a senha",
                         url="/conta/?tab=security", source_key=f"login:{instance.pk}")
    elif instance.action in _ACCOUNT_CHANGES:
        services.deliver([user], kind="account_change", title=_ACCOUNT_CHANGES[instance.action],
                         body=f"{timezone.localtime(instance.created_at):%d/%m %H:%M} · não foi você? Fale com o suporte",
                         url="/conta/?tab=security", source_key=f"{instance.action}:{instance.pk}")
