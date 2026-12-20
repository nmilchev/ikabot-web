import unicodedata

from django.utils.translation import get_language

from .admin import ACTIONS as ADMIN_ACTIONS
from .automation import ACTIONS as AUTOMATION_ACTIONS
from .constants import (
    CATEGORY_META,
    CATEGORY_ORDER,
    CAT_ACCOUNT,
    CAT_CONSTRUCTION,
    CAT_DIPLOMACY,
    CAT_MARKET,
    CAT_MILITARY,
    CAT_MONITORING,
    CAT_RESEARCH,
    CAT_RESOURCES,
    CAT_TEMPLE,
)
from .construction import ACTIONS as CONSTRUCTION_ACTIONS
from .economy import ACTIONS as ECONOMY_ACTIONS
from .market import ACTIONS as MARKET_ACTIONS
from .military import ACTIONS as MILITARY_ACTIONS
from .monitoring import ACTIONS as MONITORING_ACTIONS


ACTION_CATALOG: dict[int, dict] = {}
for action_group in (
    ADMIN_ACTIONS,
    ECONOMY_ACTIONS,
    CONSTRUCTION_ACTIONS,
    MILITARY_ACTIONS,
    MARKET_ACTIONS,
    MONITORING_ACTIONS,
    AUTOMATION_ACTIONS,
):
    ACTION_CATALOG.update(action_group)


ACTIONS_BY_CATEGORY: dict[str, list[int]] = {}
for code, meta in sorted(ACTION_CATALOG.items()):
    category = meta.get("category", CAT_ACCOUNT)
    ACTIONS_BY_CATEGORY.setdefault(category, []).append(code)


# The action catalog was originally written in Portuguese.  Keep the original
# descriptions for Portuguese users, but provide real English copy for the
# English catalog instead of leaking the source text into the cards.
_EN_ACTION_DESCRIPTIONS = {
    1: "Upgrades an existing building in a city.",
    2: "Sends resources from one city to another.",
    3: "Plans and distributes resources between cities, consolidating shipments by route.",
    14: "Builds a new building in an empty slot.",
    23: "Adjusts the worker ratio in the sawmill and luxury-resource production.",
    28: "Uses a premium item from the inventory or trades resources with the premium merchant.",
    29: "Buys merchant ships or cargo ships in a city, respecting available gold and harbor capacity.",
    1001: "Synchronizes building data with the account snapshot.",
    1002: "Runs a multi-step construction plan with a queue for each city and reserved resources.",
    1006: "Donates resources periodically in a loop.",
    1301: "Chooses a model city and one or more target cities, then creates a construction plan for each target.",
    1303: "Reduces levels or completely demolishes buildings in several cities, with confirmation before each step.",
    820: "Opens the colonization screen, validates the slot, and submits the colony foundation.",
    821: "Opens the colony-abandonment screen, solves the captcha through the Hub, and confirms removal.",
    901: "Donates resources to the forest, a luxury resource, or both.",
    1003: "Distributes resources between cities periodically in a loop.",
}


def get_action_info(code: int) -> dict | None:
    return ACTION_CATALOG.get(code)


def get_action_contract(code: int) -> dict:
    meta = ACTION_CATALOG.get(code, {"name": f"Ação #{code}", "name_en": f"Action #{code}"})
    return {
        "code": code,
        "name": meta["name"],
        "name_en": meta.get("name_en", meta["name"]),
        "runner_engine": meta.get("runner", "generic"),
        "input_schema": meta.get("inputs", []),
        "long_running": meta.get("long_running", False),
        "recurring": meta.get("recurring", False),
    }


def _plain(text: str) -> str:
    """Lowercase, without accents: what the search in Ações do Jogo compares (N-128)."""
    decomposed = unicodedata.normalize("NFD", str(text or ""))
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()


def _field_labels(meta: dict) -> list[str]:
    labels = []
    for field in meta.get("inputs") or []:
        label = str(field.get("label") or "").strip() if isinstance(field, dict) else ""
        if label and label not in labels:
            labels.append(label)
    return labels


def _search_text(*parts: str) -> str:
    return " ".join(_plain(part) for part in parts if part)


def get_actions_for_ui() -> list[dict]:
    groups = []
    ordered_categories = CATEGORY_ORDER
    for category_key in ordered_categories:
        codes = ACTIONS_BY_CATEGORY.get(category_key, [])
        if not codes:
            continue
        category_meta = CATEGORY_META[category_key]
        english = (get_language() or "pt").lower().startswith("en")
        actions = []
        for code in codes:
            meta = ACTION_CATALOG[code]
            if meta.get("ui_hidden"):
                continue
            fields = _field_labels(meta)
            action_name = meta.get("name_en") or meta["name"] if english else meta["name"]
            if english:
                description = _EN_ACTION_DESCRIPTIONS.get(code) or (
                    f"Configure and run {meta.get('name_en') or meta['name'].lower()}."
                )
            else:
                description = meta.get("description", "")
            actions.append(
                {
                    "code": code,
                    "name": action_name,
                    "name_en": meta.get("name_en", ""),
                    "search": _search_text(meta["name"], meta.get("name_en", ""), meta.get("description", ""), str(code),
                                           category_meta["label"], *fields,
                                           "loop" if meta.get("recurring") else "", "longa" if meta.get("long_running") else ""),
                    "fields": "|".join(fields),
                    "icon": meta.get("icon", "bi-play"),
                    "description": description,
                    "recurring": meta.get("recurring", False),
                    "long_running": meta.get("long_running", False),
                    "has_inputs": bool(meta.get("inputs")),
                    "ready": meta.get("ready", False),
                }
            )
        groups.append(
            {
                "key": category_key,
                    "label": category_meta.get("label_en", category_meta["label"]) if english else category_meta["label"],
                "icon": category_meta["icon"],
                "color": category_meta["color"],
                "actions": actions,
            }
        )
    return groups
