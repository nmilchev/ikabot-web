"""N-339: empty city slots that wait for a research (the Bureaucracy slot) — read by the agent's building sync."""


def locked_positions(city) -> set[int]:
    """Empty slots the game offers nothing on until a research is done; they are not free slots."""
    out = set()
    for pos in (city or {}).get("locked_positions") or []:
        try:
            out.add(int(pos))
        except (TypeError, ValueError):
            continue
    return out
