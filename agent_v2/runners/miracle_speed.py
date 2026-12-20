"""N-141: Templo de Poseidon or Templo de Hermes when a shipment takes most of the account's ships.

The hub sends the organization's rule with each shipment job (`job["miracle_rules"]`):
speed_on_shipments, ship_share (% of the account's ships) and speed_miracles (names as the game writes them).
A miracle works for every city of the account, so any temple with one of them available will do; it is asked
through the usual Ativar Milagre job (ac=11), at most once every few hours per account from this agent.
"""
from __future__ import annotations

import time
from typing import Any

ASK_AGAIN_SECONDS = 6 * 60 * 60
_asked_at: dict[str, float] = {}


def speed_miracle_city(snapshot: dict[str, Any] | None, names: list[str]) -> tuple[str, str] | None:
    """(city_id, miracle name) of a temple whose speed miracle can be activated now, from the snapshot."""
    cities = (snapshot or {}).get("cities") if isinstance(snapshot, dict) else None
    for wanted in names:
        for city in cities if isinstance(cities, list) else []:
            if not isinstance(city, dict):
                continue
            state = city.get("miracle_state") or {}
            name = str(state.get("wonder_name") or "").split(" (")[0].strip()
            if name == wanted and str(state.get("activate_state") or "").lower() == "enabled":
                return str(city.get("id")), name
    return None


def ship_share_reached(rules: dict[str, Any], ships_used: int, max_ships: int, *, freighters: bool = False) -> bool:
    """N-312: freighters have their own rule (an account has only a few of them, so the merchant ships' minimum
    never let a freighter shipment ask for a miracle)."""
    if not rules.get("speed_on_shipments") or ships_used <= 0 or max_ships <= 0:
        return False
    min_key, share_key, min_default = ("min_freighters", "freighter_share", 1) if freighters else ("min_ships", "ship_share", 10)
    try:
        if ships_used < max(1, int(rules.get(min_key) or min_default)):     # N-148: a miracle is not spent on a few ships
            return False
    except (TypeError, ValueError):
        return False
    try:
        share = max(1, min(100, int(rules.get(share_key) or 50)))
    except (TypeError, ValueError):
        share = 50
    return ships_used * 100 >= share * max_ships


def maybe_ask_speed_miracle(runner, job: dict[str, Any], snapshot: dict[str, Any] | None, ships_used: int,
                            *, freighters: bool = False) -> bool:
    """Spawn Ativar Milagre for Poseidon/Hermes when the shipment uses at least the rule's share of the ships."""
    rules = job.get("miracle_rules") or {}
    jid = job["job_id"]
    ga_id = str(job.get("game_account_id") or "")
    if not rules or not ga_id:
        return False
    base = (snapshot.get("base_snapshot") or {}) if isinstance(snapshot, dict) else {}
    try:
        max_ships = int(base.get("max_freighters" if freighters else "max_transporters") or 0)
    except (TypeError, ValueError):
        max_ships = 0
    if not ship_share_reached(rules, ships_used, max_ships, freighters=freighters):
        return False
    if time.time() - _asked_at.get(ga_id, 0) < ASK_AGAIN_SECONDS:
        return False
    found = speed_miracle_city(snapshot, list(rules.get("speed_miracles") or []))
    if found is None:
        return False
    city_id, name = found
    try:
        runner.hub.spawn_job(jid, action_code=11, inputs={"city": city_id, "reason": f"envio com {ships_used} de {max_ships} navios"})
    except Exception as exc:  # noqa: BLE001 - the shipment is done; the miracle is a bonus
        runner.log(jid, "warn", f"Milagre de velocidade não pedido: {exc}")
        return False
    _asked_at[ga_id] = time.time()
    runner.log(jid, "info", f"✨ {name} pedido: o envio usa {ships_used} de {max_ships} navios")
    return True


# The executor serializes work by character. Briefly coalesce a batch, including
# a lost activation response. The game is authoritative after this short window.
_raid_attempts: dict[str, float] = {}


def before_sea_raid(runner, client, snapshot, jid, aid, ga_id):
    """Return whether we touched the game and must reopen the plunder form."""
    from .economy import ActivateMiracleRunner

    def log(message):
        runner.log(jid, "info", f"[Raid] Poseidon: {message}")

    if not ga_id or time.monotonic() < _raid_attempts.get(ga_id, 0):
        log("pedido recente, sem repetir nesta viagem.")
        return False
    name = "Templo de Poseidon"
    for city in (snapshot or {}).get("cities") or []:
        known = city.get("miracle_state") or {}
        if str(known.get("wonder_name", "")).split(" (")[0].strip() != name:
            continue
        temple = next((b for b in city.get("buildings", []) if b.get("building") == "temple"), {})
        pos = temple.get("position") or known.get("temple_position")
        cid = str(city.get("id") or "")
        if not cid.isdigit() or not str(pos).isdigit():
            continue
        try:
            state = client.get_temple_miracle_state(int(cid), int(pos))
            if (str(state.get("wonder_name", "")).split(" (")[0].strip() != name
                    or str(state.get("city_id") or cid) != cid):
                log("templo não confirmado, seguindo sem ativar.")
                return True
            if str(state.get("activate_state")).lower() != "enabled":
                log("indisponível, já ativo ou em regeneração.")
                return True
            _raid_attempts[ga_id] = time.monotonic() + 90
            after = client.activate_miracle(int(cid), int(pos))
            if not after or str(after.get("activate_state")).lower() == "enabled":
                log("ativação não confirmada pelo jogo.")
                return True
            ActivateMiracleRunner(runner.hub, runner.sessions)._persist_miracle_state(
                job_id=jid, account_id=aid, game_account_id=ga_id, snapshot=snapshot,
                city_id=cid, state=after, last_status="activated_raid")
            log("ativação solicitada antes do saque por mar.")
        except Exception as exc:
            log(f"não foi possível confirmar a ativação ({type(exc).__name__}). Seguindo com o saque.")
        return True
    log("nenhum templo de Poseidon identificado na última leitura.")
    return False
