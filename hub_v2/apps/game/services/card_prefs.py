"""N-274: each user arranges and styles the account cards of the Painel do Jogo.

What is kept per user and account (DashboardCardPref):
- the card's place in the list (dragged by its handle);
- its settings: display name, tag, accent color, which indicators show in the header, the tab it opens on, density
  and whether it starts collapsed;
- its style: a theme (one of the standard images with an animation that suits it), the background (none, gradient,
  color, the theme's image or one of the user's own), an animation with its intensity, and the image's opacity. The
  image sits behind the card's header only; the page measures whether it is light or dark and sets the text to match.

The images are the user's own gallery (CardImage): files in the persistent media folder, reduced and re-encoded by
the hub (no metadata, no other format survives), served only to their owner. The style itself is drawn by the page
(game-card-style.js) from these values, so the preview and the saved look are the same code.
"""
from __future__ import annotations

import io
import json
import re
import uuid
from pathlib import Path

from django.conf import settings as django_settings
from django.urls import reverse

# a short line of the user's own beside the server (a motto, a quick note); these are only suggestions
MOTTO_MAX = 80
MOTTO_SUGGESTIONS = (
    "Si vis pacem, para bellum.",
    "Veni, vidi, vici.",
    "Alea iacta est.",
    "Molon labe.",
    "A sorte favorece os audazes.",
    "Com o escudo ou sobre ele.",
    "Conhece o inimigo e a ti mesmo.",
    "Toda guerra se baseia no engano.",
    "Dividir para conquistar.",
    "Nunca interrompa o inimigo quando ele erra.",
    "Quem domina o mar domina tudo.",
    "A melhor defesa é o ataque.",
)

ACCENTS = ("#c9a227", "#8b5e34", "#5f8f3e", "#4f86b9", "#2f7f78", "#b5523b", "#8a6bb5", "#6b6b6b")
INDICATORS = (("gold", "Ouro"), ("points", "Pontos"), ("income", "Renda/h"), ("wine", "Vinho/h"),
              ("transport", "Transportes"), ("updated", "Última atualização"))
TABS = ("cities", "military", "buildings", "moves")
# the standard themes: Rodrigo's images (static/game/themes), each with an animation and an accent that suit it
THEMES = {
    "classic": {"texture": "none", "label": "Clássico", "image": "", "animation": "none", "accent": ""},
    "nautical": {"texture": "map", "label": "Náutico", "image": "game/themes/nautico.jpg", "animation": "waves", "accent": "#8b5e34"},
    "military": {"texture": "scribbles", "label": "Militar", "image": "game/themes/militar.jpg", "animation": "embers", "accent": "#b5523b"},
    "temple": {"texture": "lines", "label": "Templo", "image": "game/themes/templo.jpg", "animation": "mist", "accent": "#4f86b9"},
    "black_gold": {"texture": "lines", "label": "Ouro negro", "image": "game/themes/ouro_negro.jpg", "animation": "sparkles", "accent": "#c9a227"},
    "white_gold": {"texture": "waves", "label": "Ouro branco", "image": "game/themes/ouro_branco.jpg", "animation": "sparkles", "accent": "#c9a227"},
}
BACKGROUNDS = ("none", "gradient", "color", "image")
ANIMATIONS = ("none", "glow", "shimmer", "embers", "sparkles", "stars", "waves", "mist")
TEXTURES = ("none", "lines", "waves", "map", "scribbles")   # drawn and animated by the page (vector, not a tile)
# N-331: the advisors shown in the game's top corner during manual control — a kit of four portraits drawn for the
# Ikabot (apps/manual_control/advisors/<kit>), or the game's own ("original")
ADVISOR_KITS = {
    "ikabot": "Ikabot", "herois": "Heróis", "classico": "Clássico", "sombrio": "Sombrio",
    "steampunk": "Steampunk", "fantasia": "Fantasia", "scifi": "Sci-fi", "original": "Original do jogo",
}
DEFAULT_ADVISORS = "ikabot"

DEFAULTS = {
    "display_name": "", "tag": "", "motto": "", "accent": "", "indicators": [key for key, _label in INDICATORS],
    "default_tab": "cities", "density": "normal", "collapsed": False,
    "theme": "classic", "background": "none", "color1": "#fbe9c9", "color2": "#e9d3a8", "texture": "none",
    "animation": "none", "hover_only": False, "intensity": 60, "image_opacity": 85, "advisors": DEFAULT_ADVISORS,
}

MAX_UPLOAD_BYTES = 8 * 1024 * 1024     # what the browser may send
MAX_SIDE = 1920                        # the image kept is at most this wide or tall
MAX_IMAGES_PER_USER = 40
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _text(value, limit) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def _int(value, low, high, default) -> int:
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError):
        return default


def clean_settings(data) -> dict:
    """The settings to keep, every value checked (unknown keys and values fall back to the defaults)."""
    data = data if isinstance(data, dict) else {}
    out = dict(DEFAULTS)
    out["display_name"] = _text(data.get("display_name"), 40)
    out["tag"] = _text(data.get("tag"), 20)
    out["motto"] = _text(data.get("motto"), MOTTO_MAX)
    accent = str(data.get("accent") or "")
    out["accent"] = accent if _HEX.match(accent) else ""
    if isinstance(data.get("indicators"), list):
        chosen = set(map(str, data["indicators"]))
        out["indicators"] = [key for key, _label in INDICATORS if key in chosen]
    out["default_tab"] = data.get("default_tab") if data.get("default_tab") in TABS else "cities"
    out["density"] = "compact" if data.get("density") == "compact" else "normal"
    out["collapsed"] = bool(data.get("collapsed"))
    out["theme"] = data.get("theme") if data.get("theme") in THEMES else "classic"
    out["background"] = data.get("background") if data.get("background") in BACKGROUNDS else "none"
    for key in ("color1", "color2"):
        value = str(data.get(key) or "")
        out[key] = value if _HEX.match(value) else DEFAULTS[key]
    out["texture"] = data.get("texture") if data.get("texture") in TEXTURES else "none"
    out["animation"] = data.get("animation") if data.get("animation") in ANIMATIONS else "none"
    out["hover_only"] = bool(data.get("hover_only", False))
    out["intensity"] = _int(data.get("intensity"), 0, 100, DEFAULTS["intensity"])
    out["image_opacity"] = _int(data.get("image_opacity"), 0, 100, DEFAULTS["image_opacity"])
    out["advisors"] = data.get("advisors") if data.get("advisors") in ADVISOR_KITS else DEFAULT_ADVISORS
    return out


def advisors_for_ui() -> list[dict]:
    """The advisor kits for the customizer: [{"key", "label", "preview_url"}] (no preview for the game's own)."""
    from django.templatetags.static import static

    return [{"key": key, "label": label, "preview_url": "" if key == "original" else static(f"game/advisor_kits/{key}.png")}
            for key, label in ADVISOR_KITS.items()]


def advisor_kit(user, game_account) -> str:
    """The kit this user chose for this account's manual control ("original" = leave the game's advisors alone)."""
    from apps.game.models import DashboardCardPref

    if user is None or game_account is None:
        return DEFAULT_ADVISORS
    pref = DashboardCardPref.objects.filter(user=user, game_account=game_account).only("settings").first()
    chosen = (pref.settings or {}).get("advisors") if pref else None
    return chosen if chosen in ADVISOR_KITS else DEFAULT_ADVISORS


def themes_for_ui() -> dict:
    from django.templatetags.static import static

    return {key: {**theme, "image_url": static(theme["image"]) if theme["image"] else ""} for key, theme in THEMES.items()}


# ── the user's images ──────────────────────────────────────────────────────────────────────────────────────────

def media_root() -> Path:
    return Path(django_settings.MEDIA_ROOT)


def image_url(image) -> str:
    if image is None:
        return ""
    return f"{reverse('game:card-image', args=[image.pk])}?v={int(image.updated_at.timestamp())}"


def save_image(user, upload):
    """Keep an uploaded image in the user's gallery: read by Pillow (only real images pass), turned upright, reduced
    to MAX_SIDE and written again as JPEG — nothing of the original file (metadata, other formats) is kept.
    Returns the CardImage, or ValueError saying what is wrong."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    from apps.game.models import CardImage

    if upload is None:
        raise ValueError("Escolha uma imagem.")
    if getattr(upload, "size", 0) > MAX_UPLOAD_BYTES:
        raise ValueError("Imagem grande demais (máximo 8 MB).")
    if CardImage.objects.filter(user=user).count() >= MAX_IMAGES_PER_USER:
        raise ValueError(f"A galeria já tem {MAX_IMAGES_PER_USER} imagens. Apague alguma antes de enviar outra.")
    try:
        raw = upload.read(MAX_UPLOAD_BYTES + 1)
        with Image.open(io.BytesIO(raw)) as probe:
            probe.verify()
        image = Image.open(io.BytesIO(raw))
        if image.format not in ("JPEG", "PNG", "WEBP", "GIF"):
            raise ValueError("Formato não aceito. Use JPG, PNG ou WEBP.")
        image = ImageOps.exif_transpose(image)
        image.thumbnail((MAX_SIDE, MAX_SIDE))
        if image.mode not in ("RGB",):
            background = Image.new("RGB", image.size, (255, 253, 248))
            rgba = image.convert("RGBA")
            background.paste(rgba, mask=rgba.split()[-1])
            image = background
    except ValueError:
        raise
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError("O arquivo enviado não é uma imagem válida.") from exc
    relative = Path("card_images") / str(user.pk) / f"{uuid.uuid4().hex}.jpg"
    target = media_root() / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    image.save(target, "JPEG", quality=84, optimize=True, progressive=True)
    return CardImage.objects.create(user=user, path=str(relative).replace("\\", "/"), width=image.width, height=image.height)


def image_file(image) -> Path | None:
    """The file of an image, only inside the media folder (never a path that leaves it)."""
    if image is None:
        return None
    root = media_root().resolve()
    path = (root / image.path).resolve()
    if root not in path.parents or not path.is_file():
        return None
    return path


def delete_image(image) -> None:
    path = image_file(image)
    if path is not None:
        path.unlink(missing_ok=True)
    image.delete()


def gallery(user) -> list[dict]:
    from apps.game.models import CardImage

    return [{"id": str(i.pk), "url": image_url(i)} for i in CardImage.objects.filter(user=user)]


# ── the panel ──────────────────────────────────────────────────────────────────────────────────────────────────

def apply(cards: list, user) -> list:
    """The cards in this user's order, each with its settings ("pref") and image ("pref_image", "pref_image_id");
    cards it never placed keep the panel's order after the placed ones."""
    from apps.game.models import DashboardCardPref

    if not cards or user is None or not getattr(user, "is_authenticated", False):
        return cards
    prefs = {str(p.game_account_id): p for p in DashboardCardPref.objects.filter(
        user=user, game_account_id__in=[c["game_account_id"] for c in cards]).select_related("image")}
    out = []
    for index, card in enumerate(cards):
        pref = prefs.get(str(card["game_account_id"]))
        settings = clean_settings(pref.settings if pref else {})
        out.append({**card, "pref": settings, "pref_json": json.dumps(settings),
                    "pref_image": image_url(pref.image if pref else None),
                    "pref_image_id": str(pref.image_id) if pref and pref.image_id else "",
                    "_order": (pref.position if pref and pref.position is not None else 10_000 + index)})
    out.sort(key=lambda c: c["_order"])
    return out


def save_order(user, game_account_ids: list) -> int:
    """The user's order of the cards (the ids as they stand on the page)."""
    from apps.accounts.models import GameAccount
    from apps.game.models import DashboardCardPref

    allowed = {str(pk) for pk in GameAccount.objects.filter(pk__in=game_account_ids).values_list("pk", flat=True)}
    saved = 0
    for position, pk in enumerate(game_account_ids):
        if str(pk) not in allowed:
            continue
        DashboardCardPref.objects.update_or_create(user=user, game_account_id=pk, defaults={"position": position})
        saved += 1
    return saved
