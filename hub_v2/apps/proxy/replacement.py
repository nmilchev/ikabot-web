"""N-328: proxies replaced by Webshare when they failed or got stuck with an owner.

A proxy a lobby used is never handed to another lobby (N-298), so a failing one, or a parked one that fails,
would stay dead in the pool for good. The plan gives 10 replacements per 30-day period; the hub uses at most
AUTO_MAX of them and always leaves MANUAL_MARGIN for Rodrigo. The old proxy keeps its owner and history; the
new address arrives as a new, never-used proxy on the next sync.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from django.db.models import Q
from django.utils import timezone

logger = logging.getLogger(__name__)

AUTO_MAX = 7                        # per period, by the hub
MANUAL_MARGIN = 3                   # always left for a replacement by hand
STUCK_AFTER = timedelta(hours=24)   # a parked proxy failing this long is replaced
OUTAGE_LOBBIES = 3                  # this many lobbies reporting in an hour looks like the game, not the proxies
COUNTRY = "BR"
FOLLOW_TRIES, FOLLOW_SECONDS = 6, 5    # waited for right after asking


def _models():
    from .models import ProxyProfile, ProxyReplacement

    return ProxyProfile, ProxyReplacement


def _open(proxy):
    _, ProxyReplacement = _models()
    return ProxyReplacement._base_manager.filter(
        proxy=proxy, state__in=[ProxyReplacement.QUEUED, ProxyReplacement.REQUESTED]).first()


def queue(proxy, *, reason: str, account=None):
    """Put a proxy in line for replacement (once). Never one a node uses."""
    _, ProxyReplacement = _models()
    if proxy is None or proxy.assigned_node_id or not proxy.webshare_id or not proxy.active:
        return None
    existing = _open(proxy)
    if existing is not None:
        return existing
    return ProxyReplacement._base_manager.create(
        proxy=proxy, proxy_label=f"P{proxy.pk}", address=proxy.address, reason=reason,
        account_id=getattr(account, "pk", None) or proxy.owner_account_id)


def _queue_stuck(now) -> None:
    """Parked with an owner (nobody uses it, nobody else may) and failing the test."""
    ProxyProfile, ProxyReplacement = _models()
    stuck = ProxyProfile._base_manager.filter(
        active=True, account_reservation__isnull=True, assigned_node__isnull=True, lent_to__isnull=True,
    ).filter(Q(owner_account__isnull=False) | Q(owner_node__isnull=False)).exclude(webshare_id__isnull=True).exclude(webshare_id="")
    for proxy in stuck.filter(last_test_status=False):
        queue(proxy, reason=ProxyReplacement.STUCK)
    # one that came back to life leaves the line
    ProxyReplacement._base_manager.filter(state=ProxyReplacement.QUEUED, reason=ProxyReplacement.STUCK,
                                          proxy__last_test_status=True).update(state=ProxyReplacement.DROPPED, error="voltou a funcionar")


def _ready(item, now) -> bool:
    _, ProxyReplacement = _models()
    proxy = item.proxy
    if proxy is None or not proxy.active or proxy.assigned_node_id:
        return False
    if item.reason == ProxyReplacement.STUCK:
        return now - item.created_at >= STUCK_AFTER
    # a lobby's own failing proxy: only while that lobby has another one that works
    from .models import AccountProxyReservation

    others = AccountProxyReservation._base_manager.filter(account_id=item.account_id).exclude(proxy_profile=proxy)
    return others.filter(proxy_profile__active=True, proxy_profile__last_test_status=True).exists()


def _parse(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _allowance(plan: dict, used_by_hub: int) -> int:
    available = int(plan.get("proxy_replacements_available") or 0)
    return max(0, min(available - MANUAL_MARGIN, AUTO_MAX - used_by_hub))


def _follow(client, report) -> bool:
    """Webshare's answer for the ones asked; True when one finished (the list must be synced)."""
    _, ProxyReplacement = _models()
    finished = False
    pending = ProxyReplacement._base_manager.filter(state=ProxyReplacement.REQUESTED).exclude(webshare_id__isnull=True)
    for webshare_id in set(pending.values_list("webshare_id", flat=True)):
        try:
            answer = client.replacement(webshare_id)
        except Exception as exc:  # noqa: BLE001 - asked again on the next run
            logger.warning("Webshare replacement %s not read: %s", webshare_id, type(exc).__name__)
            continue
        state = answer.get("state")
        if state == "completed":
            pending.filter(webshare_id=webshare_id).update(state=ProxyReplacement.COMPLETED, completed_at=timezone.now())
            finished = True
        elif state == "failed":
            pending.filter(webshare_id=webshare_id).update(
                state=ProxyReplacement.FAILED, error=str(answer.get("error_code") or answer.get("error") or "")[:200])
    return finished


def run(report: dict, now=None) -> None:
    """Called by the proxy maintenance: follow what was asked, queue the stuck ones, ask for what is due."""
    from django.conf import settings

    from apps.settings_app.views import _get_encrypted_setting
    from core.webshare import WebshareClient

    _, ProxyReplacement = _models()
    now = now or timezone.now()
    api_key = _get_encrypted_setting("webshare_api_key", "") or getattr(settings, "WEBSHARE_API_KEY", "")
    if not api_key:
        return
    client = WebshareClient(api_key=api_key)
    section = report.setdefault("replacements", {"asked": [], "done": 0, "held": ""})
    if _follow(client, report):
        section["done"] += 1
        from .services import sync_webshare

        sync_webshare()                          # the replaced ones go inactive; the new ones come in
    _queue_stuck(now)

    try:
        plan = client.subscription_plan()
    except Exception as exc:  # noqa: BLE001 - without the allowance nothing is asked
        section["held"] = f"cota não lida ({type(exc).__name__})"
        return
    start, end = _parse(plan.get("period_start")), _parse(plan.get("period_end"))
    report["webshare_quota"] = {
        "total": plan.get("proxy_replacements_total"), "used": plan.get("proxy_replacements_used"),
        "available": plan.get("proxy_replacements_available"), "until": end.isoformat() if end else "",
    }
    if ProxyReplacement._base_manager.filter(state=ProxyReplacement.REQUESTED).exists():
        section["held"] = "pedido anterior em andamento"
        return
    recent_lobbies = ProxyReplacement._base_manager.filter(
        reason=ProxyReplacement.LOGIN, created_at__gte=now - timedelta(hours=1)).values("account_id").distinct().count()
    if recent_lobbies >= OUTAGE_LOBBIES:
        section["held"] = f"{recent_lobbies} lobbies falharam na mesma hora: parece o jogo, não os proxies"
        return
    used_by_hub = ProxyReplacement._base_manager.filter(
        state__in=[ProxyReplacement.REQUESTED, ProxyReplacement.COMPLETED],
        reason__in=[ProxyReplacement.LOGIN, ProxyReplacement.STUCK], requested_at__gte=start or now - timedelta(days=30),
    ).count()
    room = _allowance(plan, used_by_hub)
    due = [item for item in ProxyReplacement._base_manager.filter(state=ProxyReplacement.QUEUED).select_related("proxy")
           .order_by("created_at") if _ready(item, now)][:room]
    if not due:
        if room == 0:
            section["held"] = "sem substituições livres no período (margem de %d guardada)" % MANUAL_MARGIN
        return
    try:
        answer = client.replace_proxies([item.address for item in due], country=COUNTRY, plan_id=plan.get("id"))
    except Exception as exc:  # noqa: BLE001 - stays in line for the next run
        section["held"] = f"Webshare recusou: {exc}"[:160]
        logger.warning("Webshare replacement refused: %s", exc)
        return
    ProxyReplacement._base_manager.filter(pk__in=[item.pk for item in due]).update(
        state=ProxyReplacement.REQUESTED, webshare_id=answer.get("id"), requested_at=now)
    section["asked"] = [item.proxy_label for item in due]
    logger.warning("Webshare replacement %s asked for %s", answer.get("id"), section["asked"])
    import time

    for _ in range(FOLLOW_TRIES):                # it usually finishes in seconds: bring the new ones in now
        time.sleep(FOLLOW_SECONDS)
        if _follow(client, report):
            section["done"] += 1
            from .services import sync_webshare

            sync_webshare()
            break


def month_summary(now=None) -> dict:
    """For the proxies page: what the hub asked this period and the last ones."""
    _, ProxyReplacement = _models()
    now = now or timezone.now()
    recent = list(ProxyReplacement._base_manager.select_related("account").order_by("-created_at")[:6])
    replaced = set(ProxyReplacement._base_manager.filter(state=ProxyReplacement.COMPLETED).values_list("proxy_id", flat=True))
    return {"recent": recent, "replaced_ids": replaced}
