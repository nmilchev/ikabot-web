"""N-317: how long a shipment takes, known before sending it.

The game only shows a transport's ETA on its form, so the plan estimates it beforehand:
- the last travel time the game reported for that route (every dispatch records it), which already
  includes miracles and corrects stale island coordinates;
- otherwise the map: 20 min per unit of distance between islands, 10 min inside the same island;
- a freighter takes 20x a merchant ship on the same route;
- loading at the origin port: the rate last measured there, else about 30 units per second.

The transport runner still reads the real ETA on the game form before confirming; this is only for planning.
"""
from __future__ import annotations

import math
import threading
from typing import Any

MERCHANT_SECONDS_PER_DISTANCE = 20 * 60
SAME_ISLAND_SECONDS = 10 * 60
FREIGHTER_FACTOR = 20
LOADING_UNITS_PER_SECOND = 30

_lock = threading.Lock()
_merchant_travel: dict[tuple[str, str], int] = {}    # (from_city, to_city) -> merchant travel seconds measured
_loading_rate: dict[str, float] = {}                 # from_city -> units loaded per second measured


def _num(value: Any) -> int:
    try:
        return int(float(value or 0))
    except (TypeError, ValueError):
        return 0


def remember_route(from_city: str, to_city: str, *, travel_seconds: int, freighters: bool,
                   loaded: int = 0, loading_seconds: int = 0) -> None:
    """Keep what the game reported for a real dispatch."""
    from_city, to_city = str(from_city or ""), str(to_city or "")
    if not from_city or not to_city:
        return
    with _lock:
        if travel_seconds > 0:
            merchant = travel_seconds / FREIGHTER_FACTOR if freighters else travel_seconds
            _merchant_travel[(from_city, to_city)] = max(1, int(round(merchant)))
        if loaded > 0 and loading_seconds > 0:
            _loading_rate[from_city] = loaded / loading_seconds


def forget_all() -> None:
    with _lock:
        _merchant_travel.clear()
        _loading_rate.clear()


def travel_seconds(origin: dict[str, Any], destination: dict[str, Any], *, freighters: bool = False) -> int | None:
    """Travel time from origin to destination (snapshot city dicts), or None when nothing is known."""
    key = (str(origin.get("id") or ""), str(destination.get("id") or ""))
    with _lock:
        merchant = _merchant_travel.get(key)
    if merchant is None:
        island_a, island_b = _num(origin.get("island_id")), _num(destination.get("island_id"))
        xa, ya, xb, yb = (_num(origin.get("x")), _num(origin.get("y")), _num(destination.get("x")), _num(destination.get("y")))
        if island_a and island_a == island_b:
            merchant = SAME_ISLAND_SECONDS
        elif xa and ya and xb and yb:
            distance = math.hypot(xa - xb, ya - yb)
            merchant = SAME_ISLAND_SECONDS if distance == 0 else int(round(MERCHANT_SECONDS_PER_DISTANCE * distance))
        else:
            return None
    return merchant * FREIGHTER_FACTOR if freighters else merchant


def loading_seconds(origin: dict[str, Any], amount: int) -> int:
    with _lock:
        rate = _loading_rate.get(str(origin.get("id") or "")) or LOADING_UNITS_PER_SECOND
    return int(max(0, amount) / max(rate, 1e-6))


def shipment_seconds(origin: dict[str, Any], destination: dict[str, Any], amount: int, *, freighters: bool = False) -> int | None:
    """Loading plus travel, or None when the route is unknown."""
    travel = travel_seconds(origin, destination, freighters=freighters)
    if travel is None:
        return None
    return travel + loading_seconds(origin, amount)
