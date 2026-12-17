"""N-347: what the Workshop (Oficina do Inventor) did to each unit, for the unit card in the game panel.

Two readings may exist in the account's base snapshot:
- ``workshop``: the full reading (every branch, its level and effect, the next level with its cost or why it is blocked,
  and when it was read). Written by the weekly Workshop reading and after each improvement.
- ``unit_improvements``: the older one, levels only ({unit_id: {"offensive": N, "defensive": N}}), written by 1203.
The card prefers the full reading and falls back to the levels times the bonus of our unit table.
"""
from __future__ import annotations

import json
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Any

from django.templatetags.static import static
from django.utils.dateparse import parse_datetime
from django.utils import timezone

from core.catalogs import get_unit_info

MERCHANT_ID = 201
FREIGHTER_ID = 204
MERCHANT_BASE = 500
FREIGHTER_BASE = 50000

BRANCH_LABELS = {"offensive": "Ataque", "defensive": "Defesa", "capacity": "Carga"}
BRANCH_STAT = {"offensive": "Dano", "defensive": "Armadura", "capacity": "Carga"}


def _norm(text: str) -> str:
    text = "".join(c for c in unicodedata.normalize("NFKD", str(text or "")) if not unicodedata.combining(c))
    return text.strip().lower()


@lru_cache(maxsize=1)
def unit_table() -> dict[int, dict]:
    path = Path(__file__).resolve().parents[3] / "core" / "data" / "unit_stats.json"
    try:
        return {int(k): v for k, v in json.loads(path.read_text(encoding="utf-8")).items()}
    except Exception:
        return {}


@lru_cache(maxsize=1)
def _ids_by_name() -> dict[str, int]:
    out: dict[str, int] = {}
    for uid in sorted(unit_table()):
        out.setdefault(_norm(unit_table()[uid].get("name")), uid)
    return out


def unit_id_for(name: str) -> int | None:
    return _ids_by_name().get(_norm(name))


def _int(value: Any) -> int:
    try:
        return int(float(str(value).replace(".", "").replace(",", ".")))
    except Exception:
        return 0


def _image(url: Any) -> str:
    """The game's own picture of the upgrade (sword, shield...), only from the game's image host."""
    url = str(url or "").strip()
    if url.startswith("//"):
        url = "https:" + url
    return url if url.startswith("https://") and ".gfsrv.net/" in url else ""


def _branches(base: dict, uid: int) -> tuple[list[dict], str]:
    """The unit's Workshop branches and the date of the reading ("" when only the old levels exist)."""
    reading = base.get("workshop") if isinstance(base.get("workshop"), dict) else {}
    unit = ((reading.get("units") or {}).get(str(uid))) if reading else None
    table = (unit_table().get(uid) or {}).get("improvements") or {}
    if isinstance(unit, dict) and unit.get("branches"):
        out = []
        for b in unit["branches"]:
            if not isinstance(b, dict):
                continue
            key = str(b.get("key") or "")
            nxt = b.get("next") if isinstance(b.get("next"), dict) else None
            out.append({
                "key": key,
                "label": BRANCH_LABELS.get(key) or str(b.get("label") or key),
                "stat": str(b.get("stat") or BRANCH_STAT.get(key) or ""),
                "level": _int(b.get("level")),
                "effect": _int(b.get("effect")),
                "image": _image(b.get("image")),
                "next": {
                    "name": str(nxt.get("name") or ""),
                    "effect": _int(nxt.get("effect")),
                    "gold": _int(nxt.get("gold")),
                    "crystal": _int(nxt.get("crystal")),
                    "duration": str(nxt.get("duration") or ""),
                    "blocked": str(nxt.get("blocked") or ""),
                } if nxt else None,
            })
        read_at = parse_datetime(str(reading.get("read_at") or ""))
        when = timezone.localtime(read_at).strftime("%d/%m/%Y") if read_at else ""
        return out, when

    levels = (base.get("unit_improvements") or {}).get(str(uid)) or {}
    out = []
    for key in ("offensive", "defensive", "capacity"):
        if key not in table:
            continue
        level = _int(levels.get(key)) if isinstance(levels, dict) else 0
        per = _int((table.get(key) or {}).get("bonus_per_level"))
        out.append({"key": key, "label": BRANCH_LABELS[key], "stat": BRANCH_STAT[key], "level": level,
                    "effect": level * per, "image": "", "next": None})
    return (out if levels else []), ""


def ship_capacity(base: dict) -> dict[str, int]:
    """Cargo per ship for this account: the base plus what the Workshop added (Mercante +20, Cargueiro +500 a level)."""
    def bonus(uid: int) -> int:
        branches, _ = _branches(base, uid)
        return next((b["effect"] for b in branches if b["key"] == "capacity"), 0)
    return {"merchant": MERCHANT_BASE + bonus(MERCHANT_ID), "freighter": FREIGHTER_BASE + bonus(FREIGHTER_ID)}


def unit_card(base: dict, name: str) -> dict | None:
    uid = unit_id_for(name)
    if uid is None:
        return None
    meta = unit_table().get(uid) or {}
    branches, read_at = _branches(base, uid)
    by_key = {b["key"]: b for b in branches}

    def up(key: str) -> int:
        return _int((by_key.get(key) or {}).get("effect"))

    # laid out like the game's unit page: the value the game shows, and beside it (+N) what the Workshop adds
    armor = _int(meta.get("armor"))
    stats = [
        {"k": "Pontos de vida", "v": _int(meta.get("hp")), "up": 0},
        {"k": "Armadura", "v": armor if armor else "-", "up": up("defensive")},
        {"k": "Velocidade", "v": _int(meta.get("speed")), "up": 0},
        {"k": "Tamanho", "v": _int(meta.get("size")) or "-", "up": 0},
    ]
    if meta.get("capacity"):
        stats.append({"k": "Carga", "v": _int(meta.get("capacity")), "up": up("capacity")})
    weapons = []
    if uid not in (MERCHANT_ID, FREIGHTER_ID):
        img = (by_key.get("offensive") or {}).get("image") or ""
        for w in meta.get("weapons") or []:
            weapons.append({"name": str(w.get("name") or ""), "damage": _int(w.get("damage")), "up": up("offensive"),
                            "precision": round(float(w.get("precision") or 0)), "ammo": _int(w.get("ammo")), "img": img})
    info = get_unit_info(name)
    return {
        "id": uid,
        "name": meta.get("name") or name,
        "type": meta.get("type") or "",
        "icon": static(info.get("icon")) if info.get("icon") else "",
        "stats": stats,
        "weapons": weapons,
        "branches": branches,
        # the Workshop level beside the name: "(+4)", or "(+4 / +3)" with attack and defence
        "levels": " / ".join(f"+{b['level']}" for b in branches) if any(b["level"] for b in branches) else "",
        "read_at": read_at,
        "has_reading": bool(branches),
    }


def unit_cards(base: dict, names: list[str]) -> dict[str, dict]:
    """Card per unit name shown in the panel, plus the merchant ship and the freighter (their cargo grows too)."""
    out: dict[str, dict] = {}
    for name in list(names) + [unit_table().get(MERCHANT_ID, {}).get("name", ""), unit_table().get(FREIGHTER_ID, {}).get("name", "")]:
        if name and name not in out:
            card = unit_card(base, name)
            if card:
                out[name] = card
    return out


def workshop_reservations(game_account_ids) -> dict[str, dict[str, dict]]:
    """N-347: crystal held by the active Melhorar Unidades (1203) jobs -- {ga_id: {city_id: {crystal, label}}}.
    The job writes, each cycle, the crystal of the improvement each Workshop city waits on; the newest job wins."""
    from apps.jobs.models import Job

    out: dict[str, dict[str, dict]] = {}
    if not game_account_ids:
        return out
    rows = (Job.objects.filter(game_account_id__in=list(game_account_ids), action_code=1203,
                               status__in=["queued", "scheduled", "running"])
            .order_by("-created_at").values_list("game_account_id", "inputs_json"))
    for ga_id, raw in rows:
        try:
            inputs = raw if isinstance(raw, dict) else json.loads(raw or "{}")
        except (TypeError, ValueError):
            continue
        held = inputs.get("workshop_reservations") if isinstance(inputs, dict) else None
        if not isinstance(held, dict):
            continue
        bucket = out.setdefault(str(ga_id), {})
        for city_id, entry in held.items():
            crystal = _int((entry or {}).get("crystal")) if isinstance(entry, dict) else 0
            if crystal > 0 and str(city_id) not in bucket:
                bucket[str(city_id)] = {"crystal": crystal, "label": str(entry.get("label") or "")}
    return out
