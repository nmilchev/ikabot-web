"""Runner Compra no Mercado Geral (ac=812, N-350).

Created by the hub when a construction plan of an account open to the general market lacks a resource. Buys it from
other players' offers in trips, as many as the free merchant ships need: each run either follows the trip at sea
(the ships going to the seller and coming back, "Trocar(Comprar)" in the military advisor, confirmed by the trade
advisor) or buys the next trip. Rules:

- never from a city or player registered in the hub (the hub filters the offers);
- cheapest first, never above the account's price per unit; the price is checked again when buying;
- the gold kept is the account's reserve (Res. Ouro), read live from the game;
- the offers read go to the general market page (only the resource read is replaced there);
- a trip bought for a city without a Branch Office is sent on to it when it arrives.

Inputs (from the hub): public_order_id, resource_idx, target_city_id/name, buyer_city_id/name,
buyer_branchoffice_pos, amount_total, amount_needed; delivered (carried between runs); the trip being followed.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from core.runner_registry import register_runner
from runners.base import RunnerResult
from runners.market import RESOURCE_INPUT_KEYS, RESOURCE_LABELS, InternalMarketBuyRunner
from sessions.game_session_service import LoginCooldownActive

logger = logging.getLogger(__name__)

MAX_PAGES = 2
SHIPS_RETRY_SECONDS = 10 * 60
OFFER_GONE_RETRIES = 5
_TRIP_KEYS = ("purchase_monitor_mode", "trip_purchase_id", "trip_amount", "trip_seller_city_id", "purchase_started_at",
              "purchase_expected_outbound_seconds", "purchase_expected_total_seconds", "purchase_baseline_amount")


def _to_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _fmt(value: int) -> str:
    return f"{int(value):,}".replace(",", ".")


def live_gold(client) -> int | None:
    """The account's gold now, from the game's header (None = could not read)."""
    try:
        resp = client._request(
            "GET", client._server_url, params={"view": "updateGlobalData", "ajax": "1"},
            headers={"Accept": "*/*", "X-Requested-With": "XMLHttpRequest", "Referer": client._server_url},
        )
        for cmd in resp.json():
            if isinstance(cmd, (list, tuple)) and len(cmd) >= 2 and cmd[0] == "updateGlobalData" and isinstance(cmd[1], dict):
                header = cmd[1].get("headerData")
                if isinstance(header, dict) and header.get("gold") is not None:
                    return int(float(str(header.get("gold")).replace(",", "")))
    except Exception as exc:
        logger.debug("Failed to read live gold: %s", exc)
    return None


def pick_offer(offers: list[dict], allowed: set[int], max_price: int) -> dict | None:
    """The cheapest offer of a city the account may buy from, within the price per unit (then the nearest)."""
    fits = [o for o in offers
            if _to_int(o.get("city_id")) in allowed and _to_int(o.get("unit_price")) > 0 and _to_int(o.get("amount")) > 0
            and (not max_price or _to_int(o.get("unit_price")) <= max_price)]
    return min(fits, key=lambda o: (_to_int(o.get("unit_price")), _to_int(o.get("distance")))) if fits else None


@register_runner(812)
class PublicMarketBuyRunner(InternalMarketBuyRunner):
    _PURCHASE_LABEL = "Compra no mercado geral"

    def execute(self, job: dict[str, Any]) -> RunnerResult:
        jid, aid, ga_id = job["job_id"], job["account_id"], job.get("game_account_id")
        inputs = dict(job.get("inputs") or {})
        order_id = str(inputs.get("public_order_id") or "")
        resource_idx = _to_int(inputs.get("resource_idx"))
        buyer_city_id = _to_int(inputs.get("buyer_city_id"))
        target_city_id = _to_int(inputs.get("target_city_id"))
        bo_pos = _to_int(inputs.get("buyer_branchoffice_pos"), -1)
        total = _to_int(inputs.get("amount_total"))
        delivered = _to_int(inputs.get("delivered"))
        label = RESOURCE_LABELS.get(resource_idx, str(resource_idx)).lower()
        buyer_name = str(inputs.get("buyer_city_name") or buyer_city_id)
        target_name = str(inputs.get("target_city_name") or target_city_id)
        if not order_id or buyer_city_id <= 0 or bo_pos < 0 or total <= 0:
            self.log(jid, "error", "Compra no mercado geral sem os dados da ordem")
            return RunnerResult(success=False, data={"error": "missing_inputs"})

        creds = self.resolve_credentials(aid, inputs, game_account_id=ga_id)
        if not creds:
            self.log(jid, "error", "Credenciais nao encontradas")
            return RunnerResult(success=False, data={"error": "missing_credentials"})
        try:
            client = self.get_or_login_game_client(jid, aid, ga_id, creds)

            # 1. a trip at sea: follow it until the goods are in the buyer city
            if inputs.get("purchase_monitor_mode") == "await_arrival":
                trip_amount = _to_int(inputs.get("trip_amount"))
                status = self._check_purchase_arrival_status(
                    jid=jid, client=client, buyer_city_id=buyer_city_id,
                    seller_city_id=_to_int(inputs.get("trip_seller_city_id")), resource_idx=resource_idx,
                    amount=trip_amount, baseline_amount=_to_int(inputs.get("purchase_baseline_amount")),
                    purchase_started_at=_to_int(inputs.get("purchase_started_at")),
                    expected_outbound_seconds=_to_int(inputs.get("purchase_expected_outbound_seconds")),
                    expected_total_seconds=_to_int(inputs.get("purchase_expected_total_seconds")),
                )
                if status["state"] == "pending":
                    self.save_game_client(ga_id or aid, client)
                    return RunnerResult(success=True, reschedule_seconds=int(status["delay_seconds"]),
                                        reschedule_inputs=inputs, data={"status": "trip_at_sea", "phase": status["mode"]})
                trip_id = str(inputs.get("trip_purchase_id") or "")
                if status["state"] != "arrived":
                    reason = f"viagem nao confirmada: {status.get('error') or status.get('mode')}"
                    self._report_trip(order_id, trip_id, {"status": "failed", "note": reason})
                    self._finish(order_id, "failed", reason)
                    self.log(jid, "error", f"Mercado geral: {reason}")
                    return RunnerResult(success=False, data={"error": "trip_not_confirmed"})
                forwarded = self._forward(jid, client, buyer_city_id, target_city_id, resource_idx, trip_amount,
                                          buyer_name, target_name)
                self._report_trip(order_id, trip_id, {"status": "delivered", "forwarded": forwarded})
                delivered += trip_amount
                self.log(jid, "info", f"Mercado geral: {_fmt(trip_amount)} de {label} chegaram em {buyer_name}"
                         + (f" e seguem para {target_name}" if forwarded else "")
                         + f" | {_fmt(delivered)} de {_fmt(total)}")
                inputs = {k: v for k, v in inputs.items() if k not in _TRIP_KEYS}
                inputs["delivered"] = delivered
                inputs["offer_gone_retries"] = 0

            if delivered >= total:
                self.save_game_client(ga_id or aid, client)
                self._finish(order_id, "done", f"{_fmt(delivered)} de {label} comprados")
                self.log(jid, "info", f"Mercado geral: compra concluida -- {_fmt(delivered)} de {label} para {target_name}")
                return RunnerResult(success=True, data={"status": "done", "delivered": delivered})

            # 2. the next trip
            return self._buy_trip(jid, job, client, inputs, order_id=order_id, resource_idx=resource_idx,
                                  buyer_city_id=buyer_city_id, bo_pos=bo_pos, total=total, delivered=delivered,
                                  label=label, buyer_name=buyer_name, target_name=target_name)
        except LoginCooldownActive:
            raise
        except Exception as exc:
            self.log(jid, "error", f"Mercado geral: compra falhou ({exc})")
            self._finish(order_id, "failed", str(exc)[:200])
            return RunnerResult(success=False, data={"error": str(exc)})

    def _buy_trip(self, jid, job, client, inputs, *, order_id, resource_idx, buyer_city_id, bo_pos, total, delivered,
                  label, buyer_name, target_name) -> RunnerResult:
        from game_client.actions.market import BuyAction
        from game_client.actions.market_scan import OFFER_TYPE_SELL, MarketScanAction
        from services.resource_transport import estimate_next_ship_availability, fetch_city_state

        ga_id = str(job.get("game_account_id") or "")
        aid = job["account_id"]
        terms = self.hub.get_public_market_terms(ga_id) or {}
        if not terms.get("open"):
            return self._stop(jid, client, ga_id or aid, order_id, "cancelled", "conta fechada para o mercado geral")
        max_price, min_gold = _to_int(terms.get("max_price")), _to_int(terms.get("min_gold"))
        gold = live_gold(client)
        if gold is None:
            return self._stop(jid, client, ga_id or aid, order_id, "stopped", "ouro da conta nao lido")
        left = gold - min_gold
        if left <= 0:
            return self._stop(jid, client, ga_id or aid, order_id, "stopped",
                              f"ouro ({_fmt(gold)}) na reserva de {_fmt(min_gold)}")

        listing = MarketScanAction(client).search(buyer_city_id, bo_pos, resource_idx, offer_type=OFFER_TYPE_SELL,
                                                  max_pages=MAX_PAGES)
        offers = list(listing.get("offers") or [])
        try:     # the general market page sees what was read (only this resource is replaced there)
            self.hub.save_public_market_scan(game_account_id=ga_id, job_id=jid, scans=[{
                "city_id": buyer_city_id, "city_name": buyer_name, "kind": "full", "bo_level": 0,
                "max_range": _to_int(listing.get("max_range")), "range_before": _to_int(listing.get("max_range")),
                "offers": offers, "resources": [resource_idx],
            }])
        except Exception as exc:
            self.log(jid, "warn", f"Mercado geral: pagina do mercado nao atualizada ({exc})")
        allowed = set(self.hub.allowed_public_offers(game_account_id=ga_id, offers=offers)) if offers else set()
        offer = pick_offer(offers, allowed, max_price)
        if offer is None:
            why = f"sem oferta de {label} ate {max_price} de ouro por unidade" if max_price else f"sem oferta de {label} ao alcance"
            return self._stop(jid, client, ga_id or aid, order_id, "stopped", why)
        price = _to_int(offer.get("unit_price"))
        seller_id = _to_int(offer.get("city_id"))
        qty = min(total - delivered, _to_int(offer.get("amount")), left // price)
        if qty <= 0:
            return self._stop(jid, client, ga_id or aid, order_id, "stopped", f"reserva de ouro de {_fmt(min_gold)}")

        preview = self._preview_purchase_eta(client, buyer_city_id=buyer_city_id, buyer_branchoffice_pos=bo_pos,
                                             seller_city_id=seller_id, resource_idx=resource_idx, amount=qty)
        fits = self._available_purchase_amount(amount=qty, preview=preview)
        if fits <= 0:      # every merchant ship is out: the next trip waits for them to come back
            wait = _to_int((estimate_next_ship_availability(client, use_freighters=False) or {}).get("wait_seconds"))
            wait = max(self._POLL_MIN_SECONDS, min(wait or SHIPS_RETRY_SECONDS, self._POLL_MAX_SECONDS))
            self.save_game_client(ga_id or aid, client)
            self.log(jid, "info", f"Mercado geral: sem barcos mercantes livres em {buyer_name}; proxima viagem em {wait // 60} min")
            return RunnerResult(success=True, reschedule_seconds=wait, reschedule_inputs=inputs,
                                data={"status": "waiting_ships"})
        if fits < qty:
            preview = self._preview_purchase_eta(client, buyer_city_id=buyer_city_id, buyer_branchoffice_pos=bo_pos,
                                                 seller_city_id=seller_id, resource_idx=resource_idx, amount=fits)
        key = RESOURCE_INPUT_KEYS.get(resource_idx, "wood")
        baseline = int(fetch_city_state(client, buyer_city_id).available_resources.get(key, 0))

        action = BuyAction(client)
        try:
            action.execute(buyer_city_id=buyer_city_id, buyer_branchoffice_pos=bo_pos, seller_city_id=seller_id,
                           seller_branchoffice_pos=0, resource_idx=resource_idx, amount=fits, max_unit_price=price,
                           cap_to_available=True, cap_to_ships=True)
        except LoginCooldownActive:
            raise
        except Exception as exc:
            text = str(exc).lower()
            retries = _to_int(inputs.get("offer_gone_retries"))
            if ("not found" in text or "acima do preco" in text) and retries < OFFER_GONE_RETRIES:
                # the offer was taken or its price went up since it was read: read the market again
                self.save_game_client(ga_id or aid, client)
                self.log(jid, "info", f"Mercado geral: oferta de {offer.get('city_name')} mudou ({exc}); lendo de novo")
                return RunnerResult(success=True, reschedule_seconds=self._POLL_MIN_SECONDS,
                                    reschedule_inputs={**inputs, "offer_gone_retries": retries + 1},
                                    data={"status": "offer_changed"})
            if "transporters" in text:
                self.save_game_client(ga_id or aid, client)
                return RunnerResult(success=True, reschedule_seconds=SHIPS_RETRY_SECONDS, reschedule_inputs=inputs,
                                    data={"status": "waiting_ships"})
            raise
        bought = getattr(action, "last_purchase", None) or {}
        amount = _to_int(bought.get("amount"), fits)
        paid = _to_int(bought.get("unit_price"), price)
        gold_after = live_gold(client)
        self.save_game_client(ga_id or aid, client)
        trip_seconds = _to_int(preview.get("total_seconds")) + _to_int(preview.get("travel_seconds"))
        recorded = self.hub.public_market_purchase(order_id, {
            "seller_city_id": seller_id, "seller_city_name": offer.get("city_name", ""),
            "seller_player": bought.get("seller_player") or offer.get("player_name", ""),
            "amount": amount, "unit_price": paid, "ships": _to_int(bought.get("ships")),
            "gold_before": gold, "gold_after": gold_after, "arrival_seconds": trip_seconds,
        }) or {}
        self.log(jid, "info", (
            f"Mercado geral: comprado {_fmt(amount)} de {label} de {offer.get('player_name') or offer.get('city_name')} "
            f"a {paid} ({_fmt(amount * paid)} de ouro, {bought.get('ships', '?')} barco(s)) para {target_name} | "
            f"ida e volta ~{max(1, trip_seconds // 60)} min | {_fmt(delivered + amount)} de {_fmt(total)}"
            + ("" if recorded.get("charged", True) else " | o jogo ainda nao cobrou: ouro reservado ate a chegada")
        ))
        next_inputs = {
            **inputs,
            "purchase_monitor_mode": "await_arrival", "trip_purchase_id": recorded.get("purchase_id", ""),
            "trip_amount": amount, "trip_seller_city_id": seller_id, "purchase_started_at": int(time.time()),
            "purchase_expected_outbound_seconds": _to_int(preview.get("travel_seconds")),
            "purchase_expected_total_seconds": _to_int(preview.get("total_seconds")),
            "purchase_baseline_amount": baseline, "offer_gone_retries": 0,
        }
        wait = max(self._POLL_MIN_SECONDS, min(trip_seconds or self._POLL_MAX_SECONDS, self._POLL_MAX_SECONDS))
        return RunnerResult(success=True, reschedule_seconds=wait, reschedule_inputs=next_inputs,
                            data={"status": "trip_bought", "amount": amount, "unit_price": paid})

    def _forward(self, jid, client, buyer_city_id, target_city_id, resource_idx, amount, buyer_name, target_name) -> bool:
        """A trip bought by another city's Branch Office goes on to the city that needs it."""
        if target_city_id <= 0 or target_city_id == buyer_city_id or amount <= 0:
            return False
        from services.resource_transport import prepare_transport, submit_transport

        key = RESOURCE_INPUT_KEYS.get(resource_idx, "wood")
        try:
            plan = prepare_transport(client, from_city_id=buyer_city_id, to_city_id=target_city_id, requested={key: amount})
            result = submit_transport(client, plan)
        except Exception as exc:
            self.log(jid, "warn", f"Mercado geral: envio de {buyer_name} para {target_name} nao feito ({exc}); o plano leva depois")
            return False
        sent = _to_int(getattr(plan, "total_dispatched", 0))
        if not (isinstance(result, dict) and result.get("ok", True)) or sent <= 0:
            self.log(jid, "warn", f"Mercado geral: envio de {buyer_name} para {target_name} nao saiu; o plano leva depois")
            return False
        if sent < amount:
            self.log(jid, "info", f"Mercado geral: {_fmt(sent)} de {_fmt(amount)} seguiram para {target_name} (barcos livres)")
        return True

    def _report_trip(self, order_id: str, trip_id: str, data: dict) -> None:
        if not trip_id:
            return
        try:
            self.hub.public_market_purchase_update(order_id, trip_id, data)
        except Exception as exc:
            logger.warning("Public market trip %s not updated: %s", trip_id, exc)

    def _finish(self, order_id: str, status: str, reason: str) -> None:
        try:
            self.hub.public_market_order_finish(order_id, status=status, reason=reason)
        except Exception as exc:
            logger.warning("Public market order %s not finished: %s", order_id, exc)

    def _stop(self, jid, client, session_key, order_id, status, reason) -> RunnerResult:
        self.save_game_client(session_key, client)
        self._finish(order_id, status, reason)
        self.log(jid, "info", f"Mercado geral: compra parada -- {reason}")
        return RunnerResult(success=True, data={"status": status, "reason": reason})
