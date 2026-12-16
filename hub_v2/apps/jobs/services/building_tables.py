"""N-346: the buildings' costs and times kept in the hub (data/edificios.json, contributed), used before ika-tools.

The hub reads this copy instead of reading ika-tools' site, which it only does when the copy is missing or incomplete,
or when the option in Configurações is switched off. The copy changes only through
`python manage.py update_building_tables --write`, which shows the differences and writes the file for a commit.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

TABLE_PATH = Path(__file__).resolve().parents[3] / "data" / "edificios.json"
SETTING_KEY = "building_tables_local"        # "1" (default): the kept table first; "0": always ika-tools

_cache: dict = {"mtime": None, "tables": None}


def local_tables_enabled() -> bool:
    from apps.settings_app.utils import get_setting

    try:
        return str(get_setting(SETTING_KEY, "1") or "1").strip() != "0"
    except Exception:  # noqa: BLE001 - no settings table (e.g. before migrations): keep the default
        return True


def table_problems(tables: dict, required=(), levels=None) -> list[str]:
    """What keeps a table from being used: a building missing, a level skipped or fewer levels than declared."""
    levels = levels or {}
    problems = [f"{name}: ausente" for name in sorted(set(required) | set(levels)) if not tables.get(name)]
    for name, rows in tables.items():
        numbers = [row.get("level") for row in rows]
        if numbers != list(range(1, len(numbers) + 1)):
            problems.append(f"{name}: níveis fora de sequência")
        elif len(numbers) < levels.get(name, 0):
            problems.append(f"{name}: {len(numbers)} níveis de {levels[name]}")
    return problems


def load_building_tables(required=()) -> dict | None:
    """The kept copy, read again only when the file changes; None when there is no complete copy.

    A missing file is the normal case for who never got one: silent. A file that is there and broken is logged once
    per change and refused (the last good copy read stays in use).
    """
    try:
        mtime = TABLE_PATH.stat().st_mtime_ns
    except OSError:
        return None
    if mtime != _cache["mtime"]:
        _cache["mtime"] = mtime
        try:
            data = json.loads(TABLE_PATH.read_text(encoding="utf-8"))
            problems = table_problems(data["tables"], required, data.get("levels"))
            if problems:
                raise ValueError("; ".join(problems[:5]))
            _cache["tables"] = data["tables"]
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            logger.warning("building_tables: cópia guardada recusada (%s)", exc)
    return _cache["tables"]


def copy_info() -> dict:
    """For the settings card: whether the copy is there, when it was saved and how many buildings it has."""
    try:
        data = json.loads(TABLE_PATH.read_text(encoding="utf-8"))
        return {"present": True, "saved_at": str(data.get("saved_at") or ""), "buildings": len(data.get("tables") or {})}
    except (OSError, ValueError, TypeError, AttributeError):
        return {"present": False, "saved_at": "", "buildings": 0}
