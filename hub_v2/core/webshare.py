"""
Webshare.io API client for proxy management.
https://proxy.webshare.io/docs/
"""

import requests
from django.conf import settings


class WebshareError(Exception):
    """An answer of Webshare's that says no (its code, never the key)."""


class WebshareClient:
    BASE_URL = "https://proxy.webshare.io/api/v2"

    def __init__(self, api_key: str | None = None):
        self.api_key = api_key or settings.WEBSHARE_API_KEY
        self.session = requests.Session()
        self.session.headers["Authorization"] = f"Token {self.api_key}"

    def _get(self, path: str, params: dict | None = None) -> dict:
        resp = self.session.get(f"{self.BASE_URL}{path}", params=params, timeout=15)
        resp.raise_for_status()
        return resp.json()

    def _post(self, path: str, data: dict | None = None) -> dict:
        resp = self.session.post(f"{self.BASE_URL}{path}", json=data, timeout=15)
        resp.raise_for_status()
        return resp.json()

    def list_proxies(self, page: int = 1, page_size: int = 25) -> dict:
        """List all proxies from the account."""
        return self._get("/proxy/list/", {"mode": "direct", "page": page, "page_size": page_size})

    def get_proxy(self, proxy_id: int) -> dict:
        """Get details of a specific proxy."""
        return self._get(f"/proxy/list/{proxy_id}/")

    # N-328: proxy replacement (API v3) and the month's allowance (plan of the subscription)
    V3_URL = "https://proxy.webshare.io/api/v3"

    def subscription_plan(self) -> dict:
        """The plan behind the subscription, with proxy_replacements_total/_used/_available and the period."""
        subscription = self._get("/subscription/")
        plan = self._get(f"/subscription/plan/{subscription['plan']}/")
        plan["period_start"], plan["period_end"] = subscription.get("start_date"), subscription.get("end_date")
        return plan

    def replace_proxies(self, addresses: list[str], *, country: str, plan_id=None, dry_run: bool = False) -> dict:
        """Ask for these addresses to be replaced by as many of the same country. Asynchronous: see replacement()."""
        body = {"to_replace": {"type": "ip_address", "ip_addresses": list(addresses)},
                "replace_with": [{"type": "country", "country_code": country, "count": len(addresses)}], "dry_run": dry_run}
        resp = self.session.post(f"{self.V3_URL}/proxy/replace/", params={"plan_id": plan_id} if plan_id else None,
                                 json=body, timeout=30)
        if resp.status_code >= 400:
            try:
                detail = resp.json()
            except ValueError:
                detail = {}
            code = detail.get("code") or detail.get("error_code") or ""
            raise WebshareError(f"HTTP {resp.status_code} {code}".strip())
        return resp.json()

    def replacement(self, replacement_id: int) -> dict:
        return self._get_v3(f"/proxy/replace/{replacement_id}/")

    def _get_v3(self, path: str) -> dict:
        resp = self.session.get(f"{self.V3_URL}{path}", timeout=15)
        resp.raise_for_status()
        return resp.json()

    def get_proxy_config(self) -> dict:
        """Get proxy configuration (username, password)."""
        return self._get("/proxy/config/")

    def format_proxy_url(self, proxy: dict, config: dict) -> str:
        """
        Format a proxy as URL: http://user:pass@host:port
        Used to configure agent proxy settings.
        """
        username = config.get("username", "")
        password = config.get("password", "")
        host = proxy.get("proxy_address", "")
        port = proxy.get("port", "")
        return f"http://{username}:{password}@{host}:{port}"

    def is_configured(self) -> bool:
        """Check if API key is set."""
        return bool(self.api_key)
