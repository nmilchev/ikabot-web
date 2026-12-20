"""Runner Venda da Sobra no Mercado Geral (ac=813, N-356).

Criado pelo hub quando falta ouro para uma compra no mercado geral: vende o recurso que passa do limite do armazem
para quem esta comprando (pedidos de compra ao alcance do mercado da cidade), do que paga mais para o que paga menos,
so ate juntar o ouro que falta. Nunca vende abaixo do limite (relido do jogo na hora), nunca para cidade ou jogador
cadastrado no hub, nunca abaixo do preco minimo da conta. Nao cria oferta propria.

Inputs (preenchidos pelo hub):
    surplus_sale_id   a venda no hub
    city_id, branchoffice_pos, city_name
    resource_idx      o que vende
    amount_max        a sobra quando o hub olhou (teto)
    keep_pct          o limite do armazem que fica na cidade
    gold_target       o ouro que falta
    min_unit_price    menor preco aceito (0 = o que o melhor pedido paga)
"""

from __future__ import annotations

import logging
import math
from typing import Any

from core.runner_registry import register_runner
from runners.base import BaseRunner, RunnerResult

logger = logging.getLogger(__name__)

RESOURCE_LABELS = {0: "madeira", 1: "vinho", 2: "marmore", 3: "cristal", 4: "enxofre"}
RESOURCE_KEYS = {0: "wood", 1: "wine", 2: "marble", 3: "crystal", 4: "sulfur"}
MAX_BUYERS_PER_RUN = 5
MAX_PAGES = 2
MIN_SALE = 100


def _to_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _fmt(value: int) -> str:
    return f"{int(value):,}".replace(",", ".")


def rank_requests(requests: list[dict], allowed: set[int], min_price: int) -> list[dict]:
    """Buy requests of cities the account may sell to, paying at least min_price: the best paying first, then the
    nearest."""
    fits = [r for r in requests
            if _to_int(r.get("city_id")) in allowed and _to_int(r.get("unit_price")) > 0 and _to_int(r.get("amount")) > 0
            and _to_int(r.get("unit_price")) >= min_price]
    return sorted(fits, key=lambda r: (-_to_int(r.get("unit_price")), _to_int(r.get("distance"))))


def units_for(gold_left: int, units_left: int, price: int, wanted: int) -> int:
    """What to sell to one buyer: only what the gold still asks for, never more than the surplus or the request."""
    if gold_left <= 0 or units_left <= 0 or price <= 0:
        return 0
    return max(0, min(units_left, int(math.ceil(gold_left / price)), wanted if wanted > 0 else units_left))


@register_runner(813)
class MarketSellSurplusRunner(BaseRunner):
    def execute(self, job: dict[str, Any]) -> RunnerResult:
        jid = job["job_id"]
        aid = job["account_id"]
        ga_id = str(job.get("game_account_id") or "")
        inputs = dict(job.get("inputs") or {})
        sale_id = str(inputs.get("surplus_sale_id") or "")
        city_id = _to_int(inputs.get("city_id"))
        bo_pos = _to_int(inputs.get("branchoffice_pos"), -1)
        resource_idx = _to_int(inputs.get("resource_idx"), -1)
        city_name = str(inputs.get("city_name") or city_id)
        label = RESOURCE_LABELS.get(resource_idx, f"res={resource_idx}")
        if not sale_id or not city_id or bo_pos < 0 or resource_idx not in RESOURCE_LABELS:
            self.log(jid, "error", "Venda da sobra sem os dados do hub (venda, cidade, mercado, recurso).")
            return RunnerResult(success=False, data={"error": "missing inputs"})

        try:
            state = self.hub.surplus_sale_state(sale_id) or {}
        except Exception as exc:
            self.log(jid, "error", f"Venda da sobra nao lida no hub: {exc}")
            return RunnerResult(success=False, data={"error": str(exc)})
        if state.get("status") != "open":
            self.log(jid, "info", f"Venda da sobra ja encerrada no hub ({state.get('status') or '?'}); nada a fazer.")
            return RunnerResult(success=True, data={"status": "skipped"})
        gold_target = _to_int(state.get("gold_target"), _to_int(inputs.get("gold_target")))
        gold_left = max(0, gold_target - _to_int(state.get("gold_received")))
        units_cap = max(0, _to_int(state.get("amount_max"), _to_int(inputs.get("amount_max"))) - _to_int(state.get("amount_sold")))
        min_price = max(0, _to_int(state.get("min_unit_price"), _to_int(inputs.get("min_unit_price"))))
        keep_pct = min(100, max(1, _to_int(inputs.get("keep_pct"), 80)))

        creds = self.resolve_credentials(aid, inputs, game_account_id=ga_id or None)
        if not creds:
            self.log(jid, "error", "Credenciais nao encontradas")
            return RunnerResult(success=False, data={"error": "missing_credentials"})

        sold = gold = 0
        try:
            from game_client.actions.market_scan import OFFER_TYPE_BUY, MarketScanAction
            from game_client.actions.market_sell import SellToRequestAction
            from services.resource_transport import fetch_city_state

            client = self.get_or_login_game_client(jid, aid, ga_id or None, creds)
            city = fetch_city_state(client, city_id)
            key = RESOURCE_KEYS[resource_idx]
            stock = _to_int(city.available_resources.get(key))
            capacity = stock + _to_int(city.free_space.get(key))
            keep = capacity * keep_pct // 100
            units_left = min(units_cap, max(0, stock - keep))
            self.log(jid, "info", f"Venda da sobra em {city_name}: {_fmt(stock)} de {label}, limite {keep_pct}% do armazem "
                     f"({_fmt(keep)}); pode vender {_fmt(units_left)} para juntar {_fmt(gold_left)} de ouro"
                     + (f", no minimo {min_price} por unidade" if min_price else ""))
            if units_left < MIN_SALE:
                self._finish(sale_id, "stopped", f"{label} de {city_name} ja nao passa de {keep_pct}% do armazem")
                self.save_game_client(ga_id or aid, client)
                return RunnerResult(success=True, data={"status": "no_surplus"})

            listing = MarketScanAction(client).search(city_id, bo_pos, resource_idx, offer_type=OFFER_TYPE_BUY,
                                                      max_pages=MAX_PAGES)
            requests = list(listing.get("offers") or [])
            allowed = set(self.hub.allowed_public_offers(game_account_id=ga_id, offers=requests)) if requests else set()
            ranked = rank_requests(requests, allowed, min_price)
            if not ranked:
                reason = (f"nenhum pedido de compra de {label} ao alcance de {city_name}"
                          + (f" pagando {min_price} ou mais" if min_price and requests else ""))
                self.log(jid, "info", f"Venda da sobra: {reason}.")
                self._finish(sale_id, "stopped", reason)
                self.save_game_client(ga_id or aid, client)
                return RunnerResult(success=True, data={"status": "no_request"})

            stop = ""
            for request in ranked[:MAX_BUYERS_PER_RUN]:
                price = _to_int(request.get("unit_price"))
                qty = units_for(gold_left, units_left, price, _to_int(request.get("amount")))
                if qty < MIN_SALE:
                    break
                try:
                    result = SellToRequestAction(client).execute(
                        city_id=city_id, branchoffice_pos=bo_pos, buyer_city_id=_to_int(request.get("city_id")),
                        resource_idx=resource_idx, amount=qty, min_unit_price=max(min_price, 1),
                        ships_held=self.ships_held(jid, ga_id),
                    )
                except Exception as exc:
                    text = str(exc)
                    self.log(jid, "warn", f"Venda para {request.get('player_name') or request.get('city_name')} nao feita: {text}")
                    if "barcos livres" in text:
                        stop = "sem barcos mercantes livres"
                        break
                    continue
                amount, paid = _to_int(result.get("amount")), _to_int(result.get("unit_price"))
                sold += amount
                gold += amount * paid
                units_left -= amount
                gold_left -= amount * paid
                try:
                    self.hub.surplus_sale_record(sale_id, {
                        "buyer_city_id": _to_int(request.get("city_id")), "buyer_city": result.get("buyer_city") or request.get("city_name"),
                        "buyer_player": result.get("buyer_player") or request.get("player_name"), "amount": amount,
                        "unit_price": paid, "ships": _to_int(result.get("ships")),
                    })
                except Exception as exc:
                    logger.warning("Surplus sale %s not recorded: %s", sale_id, exc)
                self.log(jid, "info", f"Vendido {_fmt(amount)} de {label} para {result.get('buyer_player') or '?'} "
                         f"({result.get('buyer_city') or '?'}) a {paid} por unidade: {_fmt(amount * paid)} de ouro, "
                         f"{result.get('ships')} barco(s); o ouro entra quando os barcos chegarem")
                if gold_left <= 0 or units_left < MIN_SALE:
                    break
            self.save_game_client(ga_id or aid, client)
        except Exception as exc:
            logger.exception("MarketSellSurplusRunner failed for job %s", jid)
            self.log(jid, "error", f"Venda da sobra falhou: {exc}")
            self._finish(sale_id, "failed" if not sold else "done", str(exc)[:200])
            return RunnerResult(success=False, data={"error": str(exc)})

        if sold <= 0:
            reason = stop or f"nenhum pedido de compra de {label} aceitou a venda"
            self._finish(sale_id, "stopped", reason)
            return RunnerResult(success=True, data={"status": "nothing_sold", "reason": reason})
        if gold_left <= 0:
            reason = f"vendeu {_fmt(sold)} de {label} por {_fmt(gold)} de ouro"
        else:
            reason = (f"vendeu {_fmt(sold)} de {label} por {_fmt(gold)} de ouro; faltaram {_fmt(gold_left)}"
                      + (f" ({stop})" if stop else ""))
        self._finish(sale_id, "done", reason)
        self.log(jid, "info", f"Venda da sobra: {reason}.")
        return RunnerResult(success=True, data={"status": "sold", "sold": sold, "gold": gold})

    def _finish(self, sale_id: str, status: str, reason: str) -> None:
        try:
            self.hub.surplus_sale_finish(sale_id, status=status, reason=reason)
        except Exception as exc:
            logger.warning("Surplus sale %s not finished: %s", sale_id, exc)
