"""File-backed UI translations for the authenticated hub."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from django.utils.translation import get_language


TRANSLATIONS_DIR = Path(__file__).with_name("translations")


def language_key(language: str | None = None) -> str:
    """Normalize Django's language code to one of the hub UI catalogs."""
    return "en" if (language or get_language() or "pt").lower().startswith("en") else "pt"


@lru_cache(maxsize=2)
def get_ui(language: str) -> dict:
    return json.loads((TRANSLATIONS_DIR / f"{language_key(language)}.json").read_text(encoding="utf-8"))


def current_ui() -> tuple[str, dict]:
    code = language_key()
    return code, get_ui(code)
