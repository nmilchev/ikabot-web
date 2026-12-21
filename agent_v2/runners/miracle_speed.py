"""N-141/N-386: independent Poseidon and Hermes switches for shipments and attacks.

The hub sends the organization's rule with each shipment job (`job["miracle_rules"]`):
speed_on_shipments, ship_share (% of the account's ships) and speed_miracles (names as the game writes them).
A miracle works for every city of the account, so any temple with one of them available will do; it is asked
through the usual Ativar Milagre job (ac=11), at most once every few hours per account from this agent.
"""
from __future__ import annotations

import re
import time
from typing import Any

ASK_AGAIN_SECONDS = 6 * 60 * 60
_asked_at: dict[tuple[str, str], float] = {}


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
    """Apply the selected shipping miracles, keeping legacy fallback until explicitly configured."""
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
    requested = False
    for name in rules.get("speed_miracles") or []:
        key = (ga_id, name) if rules.get("independent_miracles") else (ga_id, "")
        if time.time() - _asked_at.get(key, 0) < ASK_AGAIN_SECONDS:
            continue
        found = speed_miracle_city(snapshot, [name])
        if not found:
            continue
        try:
            runner.hub.spawn_job(jid, action_code=11, inputs={"city": found[0], "reason": f"envio com {ships_used} de {max_ships} navios"})
        except Exception as exc:
            runner.log(jid, "warn", f"{name} não pedido: {exc}")
            continue
        _asked_at[key] = time.time()
        runner.log(jid, "info", f"✨ {name} pedido: o envio usa {ships_used} de {max_ships} navios")
        requested = True
    return requested


# The executor serializes work by character. Briefly coalesce a batch, including
# a lost activation response. The game is authoritative after this short window.
_raid_attempts: dict[tuple[str, str], float] = {}


POSEIDON = "Templo de Poseidon"


def regeneration_left(state):
    """Only the live countdown, never the static regeneration duration."""
    text = str(state.get("cooldown_text") or "").lower()
    _, marker, remaining = text.partition("tempo restante")
    if not marker or "ativado por" in str(state.get("duration_text") or "").lower():
        return 0
    units = {"d": 86400, "h": 3600, "m": 60, "s": 1}
    return sum(int(n) * units[u] for n, u in re.findall(r"(\d+)\s*([dhms])\b", remaining))


def before_attack(runner, client, snapshot, jid, aid, ga_id, names, *, fleet=False, on_regen=None):
    touched = False
    for name in ("Templo de Poseidon", "Templo de Hermes"):
        if name in names:
            touched |= before_sea_raid(runner, client, snapshot, jid, aid, ga_id, name, fleet,
                                       on_regen=on_regen)
    return touched


def before_sea_raid(runner, client, snapshot, jid, aid, ga_id, name=POSEIDON, fleet=False,
                    *, on_regen=None, return_eta=None):
    """Return whether we touched the game and must reopen the plunder form."""
    from .economy import ActivateMiracleRunner

    def log(message):
        runner.log(jid, "info", f"[Raid] {name}: {message}")

    if not ga_id or time.monotonic() < _raid_attempts.get((ga_id, name), 0):
        log("pedido recente, sem repetir nesta viagem.")
        return False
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
                if name == POSEIDON and on_regen and (left := regeneration_left(state)):
                    on_regen(int(time.time()) + left)
                log("indisponível, já ativo ou em regeneração.")
                return True
            if return_eta and (time.time() >= return_eta - 5 or
                               "ativado por" in str(state.get("duration_text") or "").lower()):
                log("janela encerrada ou bônus ativo, sem nova ativação.")
                return True
            _raid_attempts[ga_id, name] = time.monotonic() + 90
            after = client.activate_miracle(int(cid), int(pos))
            if not after or str(after.get("activate_state")).lower() == "enabled":
                log("ativação não confirmada pelo jogo.")
                return True
            ActivateMiracleRunner(runner.hub, runner.sessions)._persist_miracle_state(
                job_id=jid, account_id=aid, game_account_id=ga_id, snapshot=snapshot,
                city_id=cid, state=after, last_status="activated_return" if return_eta else
                ("activated_fleet" if fleet else "activated_raid"))
            log("ativação solicitada para a volta do saque." if return_eta else "ativação solicitada antes do ataque.")
        except Exception as exc:
            log(f"não foi possível confirmar a ativação ({type(exc).__name__}). Seguindo com a missão.")
        return True
    log("nenhum templo correspondente identificado na última leitura.")
    return False
