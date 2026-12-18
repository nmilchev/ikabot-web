"""N-351: the alliance pages are written in the game's BBCode. Shown on the hub as safe HTML: everything is escaped
first, then only the known tags become markup; links accept http/https only; images load only from the game's own
CDN (other hosts become a link, so opening the page does not call third-party servers); the game's icons
([img_gold], [img_wood]...) use the hub's own copies."""
import re
from urllib.parse import urlsplit

from django.templatetags.static import static

from django.utils.html import escape
from django.utils.safestring import mark_safe

SIMPLE = {"b": "strong", "i": "em", "u": "u", "s": "s", "code": "code"}
URL = re.compile(r"^https?://[^\s\"'<>]+$", re.I)
COLOR = re.compile(r"^(#[0-9a-f]{3,6}|[a-z]{3,20})$", re.I)
ALIGN = {"left", "center", "right", "justify"}
QUOTES = re.compile(r"^(?:&#x27;|&#39;|&quot;|['\"])|(?:&#x27;|&#39;|&quot;|['\"])$")   # the game writes [color='#990000']
ICONS = {"gold": "icon_gold", "wood": "icon_wood", "wine": "icon_wine", "marble": "icon_marble", "glass": "icon_glass",
         "sulfur": "icon_sulfur", "ambrosia": "icon_ambrosia", "time": "icon_time", "citizen": "icon_population"}
ICON_LABELS = {"research": "pesquisa", "tradeship": "barco mercante", "enemy": "inimigo", "noob": "novato"}
GAME_CDN = re.compile(r"(^|\.)gfsrv\.net$", re.I)


def _bare(value):
    return QUOTES.sub("", value.strip())


def _link(url, label):
    url = _bare(url)
    if not URL.match(url):
        return label
    return f'<a href="{url}" target="_blank" rel="noopener noreferrer nofollow" class="link-sea">{label}</a>'


def _image(url):
    url = _bare(url)
    if not URL.match(url):
        return url
    host = urlsplit(url).hostname or ""
    if url.lower().startswith("https://") and GAME_CDN.search(host):
        return f'<img src="{url}" alt="" loading="lazy" referrerpolicy="no-referrer" style="max-width:100%">'
    return _link(url, f"imagem ({escape(host)})")


def _icon(name):
    name = name.lower()
    if name in ICONS:
        return f'<img src="{static("game/resources/" + ICONS[name] + ".png")}" alt="{name}" width="18" height="18" style="vertical-align:middle">'
    return f"[{ICON_LABELS.get(name, name)}]"


def render(source):
    text = escape(source or "")
    for _ in range(8):                      # nested tags: inner first, a few levels deep
        before = text
        for tag, html in SIMPLE.items():
            text = re.sub(rf"\[{tag}\](.*?)\[/{tag}\]", rf"<{html}>\1</{html}>", text, flags=re.S | re.I)
        text = re.sub(r"\[url=([^\]]+)\](.*?)\[/url\]", lambda m: _link(m[1], m[2]), text, flags=re.S | re.I)
        text = re.sub(r"\[url\](.*?)\[/url\]", lambda m: _link(m[1], m[1]), text, flags=re.S | re.I)
        text = re.sub(r"\[img\](.*?)\[/img\]", lambda m: _image(m[1]), text, flags=re.S | re.I)
        text = re.sub(r"\[color=([^\]]+)\](.*?)\[/color\]",
                      lambda m: f'<span style="color:{_bare(m[1])}">{m[2]}</span>' if COLOR.match(_bare(m[1])) else m[2],
                      text, flags=re.S | re.I)
        text = re.sub(r"\[align=([^\]]+)\](.*?)\[/align\]",
                      lambda m: (f'<div style="text-align:{_bare(m[1]).lower()}">{m[2]}</div>'
                                 if _bare(m[1]).lower() in ALIGN else m[2]),
                      text, flags=re.S | re.I)
        text = re.sub(r"\[quote\](.*?)\[/quote\]", r'<blockquote class="bb-quote">\1</blockquote>', text, flags=re.S | re.I)
        text = re.sub(r"\[spoiler\](.*?)\[/spoiler\]", r"<details><summary>Spoiler</summary>\1</details>",
                      text, flags=re.S | re.I)
        if text == before:
            break
    text = re.sub(r"\[img_([a-z]+)\]", lambda m: _icon(m[1]), text, flags=re.I)
    return mark_safe(text.replace("\n", "<br>"))
