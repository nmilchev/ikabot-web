"""N-362: the internal alliance page as the game renders it to members (the leaders may write HTML there).
Shown on the hub through a closed list: only these tags, attributes and CSS properties pass; everything else is
dropped (script/style/iframe with their content). Text is escaped; links accept http/https only; images load only
from the game's own CDN, other hosts become a link, so opening the page never calls third-party servers."""
import re
from html import escape
from html.parser import HTMLParser
from urllib.parse import urlsplit

from django.utils.safestring import mark_safe

TAGS = {"a", "b", "strong", "i", "em", "u", "s", "strike", "br", "p", "div", "span", "center", "font", "hr", "ul", "ol",
        "li", "table", "thead", "tbody", "tfoot", "tr", "td", "th", "caption", "h1", "h2", "h3", "h4", "h5", "h6",
        "blockquote", "pre", "code", "small", "big", "sub", "sup", "img", "details", "summary"}
VOID = {"br", "hr", "img"}
DROP = {"script", "style", "iframe", "object", "embed", "noscript", "template", "svg", "math", "form", "textarea",
        "select", "button", "input", "head", "title", "link", "meta"}
ATTRS = {"align", "valign", "width", "height", "colspan", "rowspan", "cellpadding", "cellspacing", "border", "bgcolor",
         "color", "size", "face", "title", "alt"}
CSS = {"color", "background-color", "background", "border", "border-top", "border-bottom", "border-left", "border-right",
       "border-color", "border-width", "border-style", "border-collapse", "border-radius", "padding", "padding-top",
       "padding-bottom", "padding-left", "padding-right", "margin", "margin-top", "margin-bottom", "margin-left",
       "margin-right", "width", "max-width", "min-width", "height", "font-size", "font-weight", "font-style",
       "font-family", "text-align", "text-decoration", "vertical-align", "line-height", "letter-spacing", "white-space"}
CSS_VALUE = re.compile(r"^[#a-z0-9 .,%()'\"-]{1,120}$", re.I)
CSS_BAD = re.compile(r"url\s*\(|expression|javascript|behaviou?r|@import|\\", re.I)
ATTR_VALUE = re.compile(r"^[#a-z0-9 .,%:_-]{0,80}$", re.I)
URL = re.compile(r"^https?://[^\s\"'<>]+$", re.I)
GAME_CDN = re.compile(r"(^|\.)gfsrv\.net$", re.I)


def _style(value):
    kept = []
    for part in (value or "").split(";"):
        name, _, val = part.partition(":")
        name, val = name.strip().lower(), val.strip()
        if name in CSS and val and CSS_VALUE.match(val) and not CSS_BAD.search(val):
            kept.append(f"{name}:{val}")
    return ";".join(kept)


class _Cleaner(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.open, self.skip = [], [], 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in DROP:
            if tag not in VOID:
                self.skip += 1
            return
        if self.skip or tag not in TAGS:
            return
        attrs = dict((k.lower(), v or "") for k, v in attrs)
        if tag == "img":
            src = attrs.get("src", "").strip()
            if src.startswith("//"):
                src = "https:" + src
            host = (urlsplit(src).hostname or "") if URL.match(src) else ""
            if src.lower().startswith("https://") and GAME_CDN.search(host):
                self.out.append(f'<img src="{escape(src)}" alt="" loading="lazy" referrerpolicy="no-referrer" style="max-width:100%">')
            elif host:
                self.out.append(f'<a href="{escape(src)}" target="_blank" rel="noopener noreferrer nofollow" class="link-sea">'
                                f"imagem ({escape(host)})</a>")
            return
        kept = []
        for name, value in attrs.items():
            if name in ATTRS and ATTR_VALUE.match(value):
                kept.append(f'{name}="{escape(value)}"')
            elif name == "style" and _style(value):
                kept.append(f'style="{escape(_style(value))}"')
        if tag == "a":
            href = attrs.get("href", "").strip()
            if URL.match(href):
                kept.append(f'href="{escape(href)}" target="_blank" rel="noopener noreferrer nofollow"')
        self.out.append(f"<{tag}{''.join(' ' + k for k in kept)}>")
        if tag not in VOID:
            self.open.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag.lower() not in VOID and tag.lower() in TAGS and not self.skip and self.open and self.open[-1] == tag.lower():
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in DROP:
            self.skip = max(0, self.skip - 1)
            return
        if self.skip or tag not in self.open:
            return
        while self.open:                      # close whatever was left open inside it
            last = self.open.pop()
            self.out.append(f"</{last}>")
            if last == tag:
                break

    def handle_data(self, data):
        if not self.skip:
            self.out.append(escape(data))


def clean(html):
    """Safe HTML of the alliance page; mark_safe only after the closed list above."""
    parser = _Cleaner()
    parser.feed(html or "")
    parser.close()
    parser.out.extend(f"</{tag}>" for tag in reversed(parser.open))
    return mark_safe("".join(parser.out))
