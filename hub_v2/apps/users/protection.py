"""Login and reauthentication for personal data operations."""
import base64
import ipaddress
import logging
import secrets
import threading
import time

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.twofactor.totp import TOTP
from django import forms
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth.forms import AuthenticationForm
from django.core.cache import cache
from django.db import transaction
from django.utils.crypto import salted_hmac

from apps.audit.services import client_ip
from core.encryption import decrypt
from .models import AccountProtection

logger = logging.getLogger(__name__)


def fingerprint(kind, value):
    return salted_hmac("hub." + kind, str(value).strip().casefold(), algorithm="sha256").hexdigest()


def public_ip(ip):
    """Only a public address names a person: loopback and private ones are the hub's own paths and shared by many."""
    try:
        return bool(ip) and ipaddress.ip_address(ip).is_global
    except ValueError:
        return False


def limit(key, maximum, seconds):
    if cache.add(key, 1, seconds):
        return False
    try:
        return cache.incr(key) > maximum
    except ValueError:
        return not cache.add(key, 1, seconds)


def current_code(secret, step):
    return TOTP(base64.b32decode(secret), 6, hashes.SHA1(), 30).generate(step * 30).decode()


def consume(protection, code):
    if not protection.encrypted_secret:
        return True
    code = (code or "").strip()
    if not code.isascii() or not code:
        return False
    if len(code) == 6 and code.isdigit():
        secret = decrypt(protection.encrypted_secret)
        now = int(time.time()) // 30
        for step in (now, now - 1, now + 1):
            if step > protection.last_step and secrets.compare_digest(current_code(secret, step), code):
                protection.last_step = step
                return True
    digest = fingerprint("recovery", code)
    if digest in protection.recovery:
        protection.recovery.remove(digest)
        return True
    return False


@transaction.atomic
def verify(user, code):
    item = AccountProtection.objects.select_for_update().filter(user=user).first()
    if not item or not item.encrypted_secret:
        return True
    if not consume(item, code):
        return False
    item.save(update_fields=["last_step", "recovery"])
    return True


def login_target(typed):
    """The person a login names (username, or an e-mail that is exactly one person's), else None."""
    from django.contrib.auth import get_user_model

    User = get_user_model()
    typed = (typed or "").strip()
    if not typed:
        return None
    user = User._default_manager.filter(**{User.USERNAME_FIELD: typed}).first()
    if user is None and "@" in typed:
        matches = list(User._default_manager.filter(email__iexact=typed)[:2])
        user = matches[0] if len(matches) == 1 else None
    return user


def _send_lock_mail(email, minutes, attempts, ip, when):
    from django.core.mail import send_mail

    try:
        send_mail("IkaHub · Acesso bloqueado por segurança",
                  f"Houve {attempts} tentativas seguidas de entrar na sua conta com a senha ou o código errado "
                  f"(última em {when:%d/%m/%Y às %H:%M}{', a partir do IP ' + ip if ip else ''}).\n\n"
                  f"Por segurança, o acesso ficou bloqueado por {minutes} minutos.\n\n"
                  "Se foi você, aguarde e tente de novo. Se não foi, troque a senha assim que o bloqueio terminar "
                  "e considere ativar a verificação em duas etapas em Minha conta.",
                  None, [email], fail_silently=True)
    except Exception:  # noqa: BLE001 - the lock holds either way
        logger.warning("Could not send the login lock notice", exc_info=True)


def alert_owner(user, minutes, attempts, ip):
    from django.conf import settings
    from django.utils import timezone

    if not user or not user.email or not getattr(settings, "EMAIL_READY", False):
        return
    when = timezone.localtime()
    threading.Thread(target=_send_lock_mail, args=(user.email, minutes, attempts, ip if public_ip(ip) else "", when),
                     daemon=True).start()


class ProtectedLogin(AuthenticationForm):
    """N-121: a few wrong tries lock the account (and the public address) for a while; the owner gets an e-mail."""

    otp = forms.CharField(required=False, max_length=32, label="Código do autenticador ou de recuperação")

    def clean(self):
        from apps.settings_app.operations import policy

        rules = policy()
        attempts, minutes = rules["login_limit"], rules["login_lock_minutes"]
        seconds = minutes * 60
        ip = client_ip(self.request) if self.request else None
        target = login_target(self.cleaned_data.get("username", ""))
        who = f"user:{target.pk}" if target else fingerprint("login", self.cleaned_data.get("username", ""))
        count_key, lock_key = "auth:login:" + who, "auth:lock:" + who
        ip_key = "auth:ip:" + ip if public_ip(ip) else ""
        locked = "Acesso bloqueado por segurança após tentativas erradas. Tente novamente em alguns minutos."
        if cache.get(lock_key) or (ip_key and cache.get(ip_key + ":lock")):
            raise forms.ValidationError(locked)
        try:
            data = super().clean()
            if self.get_user() and not verify(self.get_user(), data.get("otp")):
                raise forms.ValidationError("Informe um código válido do autenticador ou de recuperação.")
        except forms.ValidationError:
            if limit(count_key, attempts - 1, seconds):
                cache.set(lock_key, 1, seconds)
                cache.delete(count_key)
                alert_owner(target, minutes, attempts, ip)
                if ip_key and limit(ip_key, 2, seconds):     # the third locked account from one address locks it
                    cache.set(ip_key + ":lock", 1, seconds)
                raise forms.ValidationError(locked)
            raise
        cache.delete(count_key)
        return data


class ProtectedAdminLogin(ProtectedLogin, AdminAuthenticationForm):
    pass

