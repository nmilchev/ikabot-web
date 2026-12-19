"""Pictures players put in their pages (an alliance's external page, a profile) live on other sites.

The browser must never fetch them itself: that would reach the other site from the operator's own address,
next to a session that lives on the proxy's (and a visit counter would log exactly that). Instead each such
<img> points at this session's /__ikabot/img, and the hub fetches the picture through the same proxy the
session leaves through. Only pictures, signed per session (no open fetcher), never from a private address,
never an SVG (it could carry script on this session's host).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import logging
import re
from urllib.parse import urlsplit

from django.conf import settings
from django.http import HttpResponse

logger = logging.getLogger(__name__)

PATH = "/__ikabot/img"
MAX_BYTES = 3 * 1024 * 1024
TIMEOUT_SECONDS = 15
ALLOWED_TYPES = ("image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp", "image/x-icon", "image/vnd.microsoft.icon")
GAME_HOSTS = re.compile(r"(^|\.)(gfsrv\.net|gameforge\.com)$", re.IGNORECASE)

# <img ... src="https://host/..."> as a page has it, and as the game's ajax answers have it (inside JSON)
PLAIN = re.compile(rb"""(<img\b[^>]*?\bsrc=)(["'])((?:https?:)?//[^"'\s>]+)\2""", re.IGNORECASE)
ESCAPED = re.compile(rb"""(<img\b[^>]*?\bsrc=)(\\["'])((?:https?:)?\\/\\/[^"'\s>\\]+(?:\\/[^"'\s>\\]*)*)\2""", re.IGNORECASE)


def _sign(session, url: str) -> str:
    key = f"{settings.SECRET_KEY}|outside-img|{session.pk}".encode()
    return hmac.new(key, url.encode(), hashlib.sha256).hexdigest()[:32]


def _token(url: str) -> str:
    return base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")


def _url(token: str) -> str:
    return base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)).decode()


def _outside(url: str, keep_hosts: set) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return bool(host) and host not in keep_hosts and not GAME_HOSTS.search(host)


def rewrite(body: bytes, *, session, keep_hosts: set) -> bytes:
    """Outside pictures of a page (or of an ajax answer) go through this session."""

    def plain(match):
        url = match.group(3).decode("utf-8", "ignore")
        url = "https:" + url if url.startswith("//") else url
        if not _outside(url, keep_hosts):
            return match.group(0)
        q = match.group(2)
        return match.group(1) + q + f"{PATH}?u={_token(url)}&amp;s={_sign(session, url)}".encode() + q

    def escaped(match):
        url = match.group(3).decode("utf-8", "ignore").replace("\\/", "/")
        url = "https:" + url if url.startswith("//") else url
        if not _outside(url, keep_hosts):
            return match.group(0)
        q = match.group(2)
        ours = f"{PATH}?u={_token(url)}&amp;s={_sign(session, url)}".replace("/", "\\/").encode()
        return match.group(1) + q + ours + q

    return ESCAPED.sub(escaped, PLAIN.sub(plain, body))


def _public_host(host: str) -> bool:
    host = (host or "").strip().lower().rstrip(".")
    if not host or host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        return False
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return True                              # a name: the proxy resolves it, on its own network
    return ip.is_global


def _proxy_of(session) -> str:
    """The proxy this session leaves through (what the agent reported), or "" when it goes direct."""
    from apps.proxy.models import ProxyProfile

    label = str(session.proxy_label or "")
    if label.startswith("P") and label[1:].isdigit():
        proxy = ProxyProfile._base_manager.filter(pk=int(label[1:]), active=True).first()
        if proxy is not None:
            return proxy.proxy_url
    if session.proxy_scope == "node":
        return str(getattr(session.node, "proxy", "") or "").strip()
    return ""


def _blank(status: int = 404) -> HttpResponse:
    response = HttpResponse(status=status)
    response["Cache-Control"] = "no-store"
    return response


def serve(request, session) -> HttpResponse:
    token, signature = request.GET.get("u", ""), request.GET.get("s", "")
    try:
        url = _url(token)
    except Exception:  # noqa: BLE001
        return _blank(400)
    if not hmac.compare_digest(signature, _sign(session, url)):
        return _blank(403)
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not _public_host(parts.hostname or ""):
        return _blank(403)
    proxy = _proxy_of(session)
    if not proxy:
        return _blank(404)                       # no proxy: the picture is not fetched at all
    import requests

    agent = str(getattr(session.game_account, "user_agent", "") or "") or "Mozilla/5.0"
    try:
        with requests.get(url, proxies={"http": proxy, "https": proxy}, timeout=TIMEOUT_SECONDS, stream=True,
                          allow_redirects=True, headers={"User-Agent": agent, "Accept": "image/*"}) as answer:
            final = urlsplit(answer.url)
            kind = answer.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if answer.status_code != 200 or kind not in ALLOWED_TYPES or not _public_host(final.hostname or ""):
                return _blank(404)
            data = b""
            for chunk in answer.iter_content(64 * 1024):
                data += chunk
                if len(data) > MAX_BYTES:
                    return _blank(413)
    except Exception as exc:  # noqa: BLE001 - a picture that does not come is just missing
        logger.info("Outside picture not fetched for session %s: %s", session.pk, type(exc).__name__)
        return _blank(404)
    response = HttpResponse(data, content_type=kind)
    response["Cache-Control"] = "private, max-age=3600"
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return response
