"""N-350: construction plans buying what they lack from other players (Mercado geral).

An account opened to the general market on the market page (like the internal one) gets, for a city and resource
whose level cannot start, an order bought by the purchase job (action 812) in as many trips as the free merchant
ships need. Each trip is recorded (seller, price, ships, going and coming back) and its gold leaves the snapshot when
the game takes it. Never from a city of an account registered in this hub, of any organization.
"""

from __future__ import annotations

import math
from datetime import timedelta

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.accounts.models import GameAccount
from apps.game.models import AccountSnapshot

from .models import PublicMarketOrder, PublicMarketPurchase

BUY_ACTION_CODE = 812
MIN_ORDER_AMOUNT = 5_000
ROUND_TO = 100
STOPPED_COOLDOWN = timedelta(hours=1)
RESOURCE_LABELS = {0: "Madeira", 1: "Vinho", 2: "Mármore", 3: "Cristal", 4: "Enxofre"}


def _int(value, default=0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def terms(ga: GameAccount) -> dict:
    """What the agent needs to decide: open to the general market, the internal market, price and gold reserve."""
    return {
        "open": bool(ga.open_for_public_market),
        "internal_open": bool(ga.open_for_market),
        "max_price": int(ga.public_market_max_price or 0),
        "min_gold": int(ga.market_min_gold or 0),
    }


def registered_city_ids(server_id: str) -> set[int]:
    """Every city of every account registered in this hub on the server -- of any organization."""
    ids: set[int] = set()
    rows = AccountSnapshot._base_manager.filter(game_account__server_id=server_id).values_list("cities", flat=True)
    for cities in rows:
        for city in cities if isinstance(cities, list) else []:
            if isinstance(city, dict) and _int(city.get("id")) > 0:
                ids.add(_int(city.get("id")))
    return ids


def registered_player_names(server_id: str) -> set[str]:
    names = GameAccount._base_manager.filter(server_id=server_id).exclude(name="").values_list("name", flat=True)
    return {str(name).strip().lower() for name in names if str(name).strip()}


def allowed_offers(ga: GameAccount, offers: list) -> list[int]:
    """The offer cities the account may buy from: none of a city or player registered in this hub."""
    cities = registered_city_ids(ga.server_id)
    players = registered_player_names(ga.server_id)
    allowed = []
    for offer in offers if isinstance(offers, list) else []:
        if not isinstance(offer, dict):
            continue
        city_id = _int(offer.get("city_id"))
        player = str(offer.get("player_name") or "").strip().lower()
        if city_id > 0 and city_id not in cities and (not player or player not in players):
            allowed.append(city_id)
    return allowed


def order_amount(needed: int, target: int) -> int:
    """What the plan asked (it applies the minimum of 5.000 and the warehouse), never less than the level lacks,
    rounded up."""
    amount = max(_int(needed), _int(target))
    return int(math.ceil(amount / ROUND_TO) * ROUND_TO)


def _city(ga: GameAccount, city_id: int) -> dict | None:
    snap = AccountSnapshot._base_manager.filter(game_account=ga).first()
    for city in (snap.cities if snap and isinstance(snap.cities, list) else []):
        if isinstance(city, dict) and _int(city.get("id")) == int(city_id):
            return city
    return None


def create_order(ga: GameAccount, *, target_city_id: int, resource_idx: int, amount_needed: int, amount_target: int,
                 source_job=None) -> dict:
    """One order per city and resource at a time. Returns {ok, created, order_id, status} or {ok: False, error}."""
    from apps.jobs.services.workflows import create_job_with_workflow

    from .services import _city_name, find_buyer_branchoffice

    if not ga.open_for_public_market:
        return {"ok": False, "error": "closed"}
    if resource_idx not in RESOURCE_LABELS or _int(target_city_id) <= 0 or _int(amount_needed) <= 0:
        return {"ok": False, "error": "invalid"}
    key = {"game_account": ga, "target_city_id": int(target_city_id), "resource_idx": int(resource_idx)}
    active = PublicMarketOrder._base_manager.filter(status__in=PublicMarketOrder.ACTIVE_STATUSES, **key).first()
    if active is not None:
        return {"ok": True, "created": False, "order_id": str(active.pk), "status": active.status}
    recent = (PublicMarketOrder._base_manager.filter(status__in=("stopped", "failed"), **key,
                                                     finished_at__gte=timezone.now() - STOPPED_COOLDOWN)
              .order_by("-finished_at").first())
    if recent is not None:
        return {"ok": False, "error": "cooldown", "detail": recent.reason}
    buyer_city_id, bo_pos = find_buyer_branchoffice(ga, preferred_city_id=int(target_city_id),
                                                    target_city_id=int(target_city_id))
    if buyer_city_id is None or bo_pos < 0:
        return {"ok": False, "error": "no_branch_office"}
    target_city = _city(ga, int(target_city_id))
    buyer_city = _city(ga, int(buyer_city_id))
    amount = order_amount(amount_needed, amount_target)
    with transaction.atomic():
        order = PublicMarketOrder.objects.create(
            game_account=ga, source_job=source_job, resource_idx=int(resource_idx),
            target_city_id=int(target_city_id), target_city_name=_city_name(target_city, target_city_id)[:128],
            buyer_city_id=int(buyer_city_id), buyer_city_name=_city_name(buyer_city, buyer_city_id)[:128],
            buyer_branchoffice_pos=int(bo_pos), amount_needed=int(amount_needed), amount_target=amount,
        )
        job = create_job_with_workflow(
            account=ga.account, game_account=ga, node=ga.account.node, action_code=BUY_ACTION_CODE,
            source_job=source_job,
            inputs={
                "public_order_id": str(order.pk),
                "resource_idx": order.resource_idx,
                "target_city_id": order.target_city_id, "target_city_name": order.target_city_name,
                "buyer_city_id": order.buyer_city_id, "buyer_city_name": order.buyer_city_name,
                "buyer_branchoffice_pos": order.buyer_branchoffice_pos,
                "amount_total": amount, "amount_needed": order.amount_needed,
            },
            status="queued", timeout_sec=7200, start_new_run=False, trigger_type="public_market_buy",
        )
        order.job = job
        order.save(update_fields=["job", "updated_at"])
    return {"ok": True, "created": True, "order_id": str(order.pk), "status": order.status}


def _set_snapshot_gold(ga: GameAccount, gold: int) -> None:
    snap = AccountSnapshot._base_manager.filter(game_account=ga).first()
    if snap is None:
        return
    base = dict(snap.base_snapshot or {})
    base["gold"] = int(gold)
    AccountSnapshot._base_manager.filter(pk=snap.pk).update(base_snapshot=base)


def record_purchase(order: PublicMarketOrder, data: dict) -> PublicMarketPurchase:
    """A trip bought: the order counts it and the snapshot gets the gold the game shows after it."""
    amount = max(0, _int(data.get("amount")))
    price = max(0, _int(data.get("unit_price")))
    total = amount * price
    before = data.get("gold_before")
    after = data.get("gold_after")
    charged = True
    if before is not None and after is not None:
        charged = _int(before) - _int(after) >= int(total * 0.9)
    eta = _int(data.get("arrival_seconds"))
    now = timezone.now()
    with transaction.atomic():
        purchase = PublicMarketPurchase.objects.create(
            order=order, seller_city_id=_int(data.get("seller_city_id")),
            seller_city_name=str(data.get("seller_city_name") or "")[:128],
            seller_player=str(data.get("seller_player") or "")[:128],
            amount=amount, unit_price=price, total_gold=total, ships=max(0, _int(data.get("ships"))),
            gold_before=_int(before) if before is not None else None,
            gold_after=_int(after) if after is not None else None,
            charged=charged, bought_at=now, arrival_at=now + timedelta(seconds=eta) if eta > 0 else None,
        )
        PublicMarketOrder.objects.filter(pk=order.pk).update(
            amount_bought=order.amount_bought + amount, gold_spent=order.gold_spent + total, updated_at=now,
        )
        if after is not None:
            _set_snapshot_gold(order.game_account, _int(after))
    order.refresh_from_db()
    return purchase


def update_purchase(purchase: PublicMarketPurchase, *, status: str, forwarded: bool = False, note: str = "") -> None:
    now = timezone.now()
    fields = ["status", "updated_at"]
    purchase.status = status if status in dict(PublicMarketPurchase.STATUS_CHOICES) else purchase.status
    if purchase.status == "delivered" and purchase.delivered_at is None:
        purchase.delivered_at = now
        fields.append("delivered_at")
        PublicMarketOrder.objects.filter(pk=purchase.order_id).update(
            amount_delivered=purchase.order.amount_delivered + purchase.amount, updated_at=now,
        )
    if forwarded:
        purchase.forwarded = True
        fields.append("forwarded")
    if note:
        purchase.note = note[:255]
        fields.append("note")
    purchase.save(update_fields=fields)


def finish_order(order: PublicMarketOrder, *, status: str, reason: str = "") -> None:
    if status not in ("done", "stopped", "failed", "cancelled"):
        return
    order.status = status
    order.reason = reason[:255]
    order.finished_at = timezone.now()
    order.save(update_fields=["status", "reason", "finished_at", "updated_at"])


def uncharged_gold(ga: GameAccount) -> int:
    """Gold of trips on their way that the game has not taken yet (counted as reserved, like internal orders)."""
    total = (PublicMarketPurchase._base_manager.filter(order__game_account=ga, status="traveling", charged=False)
             .aggregate(total=Sum("total_gold"))["total"])
    return int(total or 0)


def orders_for_plan(job) -> list[PublicMarketOrder]:
    """The general market orders of a construction plan (any job of its chain)."""
    from apps.jobs.models import Job

    root = job.root_job_id or job.pk
    chain = Job.objects.filter(game_account_id=job.game_account_id).filter(pk=root) | \
        Job.objects.filter(game_account_id=job.game_account_id, root_job_id=root)
    return list(PublicMarketOrder.objects.filter(source_job__in=chain).prefetch_related("purchases")[:30])


def recent_orders(limit: int = 20) -> list[PublicMarketOrder]:
    return list(PublicMarketOrder.objects.select_related("game_account").prefetch_related("purchases")[:limit])
