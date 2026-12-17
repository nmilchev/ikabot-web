"""N-356: trocar a sobra pelo que falta.

When a general market purchase lacks free gold, the account sells what it has too much of -- a resource above a
percentage of the city warehouse -- to the general market buy requests, only until the gold the purchase lacks is
reached. Between the accounts it happens through the internal market, when it is open (the accounts that lack a
resource already buy it from the open accounts that have it); here only the general market: sold to whoever is buying
(their buy requests), never an offer of our own.

The sale job (action 813) reads the buy requests when it runs -- the scans kept in the hub are too old to pick a buyer.
"""

from __future__ import annotations

import math
from datetime import timedelta

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.accounts.models import GameAccount
from apps.game.models import AccountSnapshot

from .models import InternalMarketOrder, PublicMarketOffer, PublicMarketOrder, PublicMarketPurchase, SurplusSale

SELL_SURPLUS_ACTION_CODE = 813
RESOURCE_KEYS = {0: "wood", 1: "wine", 2: "marble", 3: "crystal", 4: "sulfur"}
LABELS = {0: "madeira", 1: "vinho", 2: "mármore", 3: "cristal", 4: "enxofre"}
FAILED_COOLDOWN = timedelta(hours=1)
PRICE_WINDOW = timedelta(days=14)
MIN_SALE = 500          # less than this is not worth a trip
AGENT_MIN_VERSION = (0, 6, 20)   # the first agent with the sale job (813); an older one would leave the sale open
INTERNAL_ACTIVE = ("created", "matched", "jobs_created", "jobs_running")


def _int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _fmt(value: int) -> str:
    return f"{int(value):,}".replace(",", ".")


def price_estimate(ga: GameAccount, resource_idx: int) -> int:
    """Gold per unit a purchase of this resource will cost: the account's price limit, else what the hub paid in the
    general market lately on this server, else the cheapest offer ever scanned there; 0 when nothing is known."""
    if _int(ga.public_market_max_price) > 0:
        return _int(ga.public_market_max_price)
    paid = (PublicMarketPurchase._base_manager
            .filter(order__game_account__server_id=ga.server_id, order__resource_idx=resource_idx,
                    bought_at__gte=timezone.now() - PRICE_WINDOW)
            .aggregate(gold=Sum("total_gold"), amount=Sum("amount")))
    if _int(paid["amount"]) > 0:
        return int(math.ceil(_int(paid["gold"]) / _int(paid["amount"])))
    offer = (PublicMarketOffer._base_manager
             .filter(kind="sell", resource_idx=resource_idx, is_internal=False, unit_price__gt=0,
                     scan__game_account__server_id=ga.server_id)
             .order_by("unit_price").values_list("unit_price", flat=True).first())
    return _int(offer)


def _busy_resources(ga: GameAccount) -> set[int]:
    """Resources the account is buying right now: never sold."""
    busy = set(PublicMarketOrder._base_manager.filter(game_account=ga, status__in=PublicMarketOrder.ACTIVE_STATUSES)
               .values_list("resource_idx", flat=True))
    busy |= set(InternalMarketOrder._base_manager.filter(buyer_game_account=ga, status__in=INTERNAL_ACTIVE)
                .values_list("resource_idx", flat=True))
    return busy


def surplus(ga: GameAccount, *, exclude: set[int] | None = None) -> list[dict]:
    """What each city with a Branch Office holds above the account's warehouse percentage, largest first:
    [{city_id, city_name, branchoffice_pos, resource_idx, amount, stock, keep}]."""
    from .services import _cities_from_snapshot, _city_name, _city_stock, _find_branchoffice_info

    snap = AccountSnapshot._base_manager.filter(game_account=ga).first()
    if snap is None:
        return []
    pct = min(100, max(1, _int(ga.surplus_swap_pct, 80)))
    exclude = set(exclude or ())
    rows = []
    for city in _cities_from_snapshot(snap):
        info = _find_branchoffice_info(city)
        capacity = _int(city.get("warehouse_capacity"))
        if not info or capacity <= 0:
            continue
        keep = capacity * pct // 100
        for idx in RESOURCE_KEYS:
            if idx in exclude:
                continue
            stock = _city_stock(city, idx)
            if stock - keep >= MIN_SALE:
                rows.append({"city_id": _int(city.get("id")), "city_name": _city_name(city, _int(city.get("id")))[:128],
                             "branchoffice_pos": _int(info.get("position")), "resource_idx": idx,
                             "amount": stock - keep, "stock": stock, "keep": keep})
    rows.sort(key=lambda row: row["amount"], reverse=True)
    return rows


def gold_gap(ga: GameAccount, *, resource_idx: int, amount: int, position: dict) -> int:
    """The gold a purchase of `amount` lacks: its estimated cost minus the free gold (current - reserved - Res. Ouro)."""
    free = _int(position.get("current")) - _int(position.get("reserved")) - _int(position.get("minimum"))
    cost = max(0, _int(amount)) * price_estimate(ga, resource_idx)
    return max(0, cost - free) if cost else max(0, -free)


def plan_sale(ga: GameAccount, *, for_resource_idx: int, gold_needed: int, purpose: str = "",
              order: PublicMarketOrder | None = None, source_job=None) -> SurplusSale | None:
    """The sale that pays for a purchase: the one already open for the account, or a new one of its largest surplus.
    None when the account does not swap, nothing is above the percentage, or a sale failed less than an hour ago."""
    from apps.jobs.services.workflows import create_job_with_workflow

    from apps.accounts.services.agent_versions import parse_version

    if not ga.surplus_swap_enabled or _int(gold_needed) <= 0:
        return None
    node = getattr(ga.account, "node", None)
    if (parse_version(getattr(node, "agent_version", "")) or (0, 0, 0)) < AGENT_MIN_VERSION:
        return None
    active = SurplusSale._base_manager.filter(game_account=ga, status__in=SurplusSale.ACTIVE_STATUSES).first()
    if active is not None:
        if active.job is None or active.job.status not in ("finished", "error", "cancelled"):
            return active
        # the job ended without closing the sale (agent restarted, an error before the end): it no longer blocks
        finish_sale(active, status="failed" if active.amount_sold <= 0 else "done",
                    reason=active.reason or "a venda terminou sem resposta do agente")
    if SurplusSale._base_manager.filter(game_account=ga, status="failed",
                                        finished_at__gte=timezone.now() - FAILED_COOLDOWN).exists():
        return None
    rows = surplus(ga, exclude=_busy_resources(ga) | {int(for_resource_idx)})
    if not rows:
        return None
    best = rows[0]
    with transaction.atomic():
        sale = SurplusSale.objects.create(
            game_account=ga, order=order, city_id=best["city_id"], city_name=best["city_name"],
            branchoffice_pos=best["branchoffice_pos"], resource_idx=best["resource_idx"], amount_max=best["amount"],
            gold_target=int(gold_needed), min_unit_price=_int(ga.surplus_swap_min_price),
            for_resource_idx=int(for_resource_idx), purpose=purpose[:255],
        )
        job = create_job_with_workflow(
            account=ga.account, game_account=ga, node=ga.account.node, action_code=SELL_SURPLUS_ACTION_CODE,
            source_job=source_job,
            inputs={
                "surplus_sale_id": str(sale.pk), "city_id": sale.city_id, "city_name": sale.city_name,
                "branchoffice_pos": sale.branchoffice_pos, "resource_idx": sale.resource_idx,
                "amount_max": sale.amount_max, "gold_target": sale.gold_target,
                "min_unit_price": sale.min_unit_price, "purpose": sale.purpose,
                "keep_pct": min(100, max(1, _int(ga.surplus_swap_pct, 80))),
            },
            status="queued", timeout_sec=1800, start_new_run=False, trigger_type="surplus_sale",
        )
        sale.job = job
        sale.save(update_fields=["job", "updated_at"])
    return sale


def describe(sale: SurplusSale) -> str:
    """'vendendo até 12.000 de enxofre de Atena (pagar 80.000 de ouro)' for the plan's log."""
    return (f"vendendo até {_fmt(sale.amount_max)} de {LABELS.get(sale.resource_idx, '')} de {sale.city_name} "
            f"para juntar {_fmt(sale.gold_target)} de ouro")


def record_sale(sale: SurplusSale, data: dict) -> SurplusSale:
    """One buyer served: what went, at what price."""
    amount, price = max(0, _int(data.get("amount"))), max(0, _int(data.get("unit_price")))
    entry = {"buyer_city_id": _int(data.get("buyer_city_id")), "buyer_city": str(data.get("buyer_city") or "")[:128],
             "buyer_player": str(data.get("buyer_player") or "")[:128], "amount": amount, "unit_price": price,
             "ships": _int(data.get("ships")), "at": timezone.now().isoformat()}
    with transaction.atomic():
        sale = SurplusSale._base_manager.select_for_update().get(pk=sale.pk)
        sale.sales = [s for s in (sale.sales or []) if isinstance(s, dict)] + [entry]
        sale.amount_sold += amount
        sale.gold_received += amount * price
        sale.save(update_fields=["sales", "amount_sold", "gold_received", "updated_at"])
    return sale


def finish_sale(sale: SurplusSale, *, status: str, reason: str = "") -> None:
    if status not in ("done", "stopped", "failed", "cancelled"):
        return
    sale.status = status
    sale.reason = reason[:255]
    sale.finished_at = timezone.now()
    sale.save(update_fields=["status", "reason", "finished_at", "updated_at"])
