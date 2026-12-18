"""N-351: the alliance pages are written in the game's BBCode. Shown on the hub as safe HTML: everything is escaped
first, then only the known tags become markup; links accept http/https only and images are never loaded (link)."""
import re

from django.utils.html import escape
from django.utils.safestring import mark_safe

SIMPLE = {"b": "strong", "i": "em", "u": "u", "s": "s", "code": "code"}
URL = re.compile(r"^https?://[^\s\"'<>]+$", re.I)
COLOR = re.compile(r"^(#[0-9a-f]{3,6}|[a-z]{3,20})$", re.I)
ALIGN = {"left", "center", "right", "justify"}


def _link(url, label):
    url = url.strip()
    if not URL.match(url):
        return label
    return f'<a href="{url}" target="_blank" rel="noopener noreferrer nofollow" class="link-sea">{label}</a>'


def render(source):
    text = escape(source or "")
    for _ in range(8):                      # nested tags: inner first, a few levels deep
        before = text
        for tag, html in SIMPLE.items():
            text = re.sub(rf"\[{tag}\](.*?)\[/{tag}\]", rf"<{html}>\1</{html}>", text, flags=re.S | re.I)
        text = re.sub(r"\[url=([^\]]+)\](.*?)\[/url\]", lambda m: _link(m[1], m[2]), text, flags=re.S | re.I)
        text = re.sub(r"\[url\](.*?)\[/url\]", lambda m: _link(m[1], m[1]), text, flags=re.S | re.I)
        text = re.sub(r"\[img\](.*?)\[/img\]", lambda m: _link(m[1], "imagem"), text, flags=re.S | re.I)
        text = re.sub(r"\[color=([^\]]+)\](.*?)\[/color\]",
                      lambda m: f'<span style="color:{m[1]}">{m[2]}</span>' if COLOR.match(m[1]) else m[2],
                      text, flags=re.S | re.I)
        text = re.sub(r"\[align=([^\]]+)\](.*?)\[/align\]",
                      lambda m: f'<div style="text-align:{m[1].lower()}">{m[2]}</div>' if m[1].lower() in ALIGN else m[2],
                      text, flags=re.S | re.I)
        text = re.sub(r"\[quote\](.*?)\[/quote\]", r'<blockquote class="bb-quote">\1</blockquote>', text, flags=re.S | re.I)
        text = re.sub(r"\[spoiler\](.*?)\[/spoiler\]", r"<details><summary>Spoiler</summary>\1</details>",
                      text, flags=re.S | re.I)
        if text == before:
            break
    return mark_safe(text.replace("\n", "<br>"))
