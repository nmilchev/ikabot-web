import sys
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

import requests


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sessions.game_session_service import GameSessionService, LoginCooldownActive
from sessions.session_manager import SessionManager
from game_client.exceptions import LoginError


class _FakeLobbyAuth:
    def validate_token(self, _token):
        return False

    def authenticate(self, _email, _password, _hint):
        return "fresh-lobby-token"


class _FakeAuth:
    def __init__(self):
        self.lobby = _FakeLobbyAuth()


class _FakeSession:
    def __init__(self, proxy_url):
        self._proxy_url = proxy_url


class _FakeClient:
    behavior_by_proxy = {}

    def __init__(self, account_id, hub, proxy_url="", user_agent=""):
        self.account_id = account_id
        self.hub = hub
        self.proxy_url = proxy_url
        self.auth = _FakeAuth()
        self.session = _FakeSession(proxy_url)
        self.lobby_token = ""

    def is_session_valid(self, _server_id, _cookies=None, *, raise_on_error=False):
        return False

    def connect(self, _server_id, cookies=None):
        return None

    def login(self, _email, _password, _server_id, existing_token="", lobby_account_id=None):
        action = self.behavior_by_proxy.get(self.proxy_url, "ok")
        if action != "ok":
            raise action
        self.lobby_token = f"token:{self.proxy_url or 'direct'}"
        return True

    def export_cookies(self):
        return {"session": f"cookie:{self.proxy_url or 'direct'}"}


class _HubStub:
    def __init__(self, proxies):
        self._proxies = proxies
        self.clear_calls = []
        self.proxy_cooldown_calls = []
        self.login_400_calls = []
        self.failed_reports = []

    def reserve_lobby_proxies(self, *, account_id, limit=3, failed=None):
        self.failed_reports.append(list(failed or []))
        return {
            "ok": True,
            "account_id": account_id,
            "proxies": [{"proxy_url": proxy} for proxy in self._proxies[:limit]],
        }

    def get_login_cooldown(self, *, game_account_id):
        return {"ok": True, "game_account_id": game_account_id, "blocked_until": "", "backoff_hours": 0, "reason": ""}

    def clear_login_cooldown(self, *, game_account_id):
        self.clear_calls.append(game_account_id)
        return {"ok": True}

    def record_login_proxy_failure(self, *, game_account_id, reason=""):
        self.proxy_cooldown_calls.append((game_account_id, reason))
        return {"blocked_until": "", "backoff_hours": 1, "reason": reason}

    def record_login_400(self, *, game_account_id, reason=""):
        self.login_400_calls.append((game_account_id, reason))
        return {"blocked_until": "", "backoff_hours": 1, "reason": reason}


class _OnDemandHubStub(_HubStub):
    """N-327: one proxy at first; the next one only after the one in use is reported."""

    def reserve_lobby_proxies(self, *, account_id, limit=3, failed=None):
        self.failed_reports.append(list(failed or []))
        self.attached = getattr(self, "attached", 1)
        if failed and failed[-1] == self._proxies[self.attached - 1] and self.attached < 3:
            self.attached += 1
        usable = [p for p in self._proxies[:self.attached] if p not in sum(self.failed_reports, [])]
        return {"ok": True, "account_id": account_id, "proxies": [{"proxy_url": p} for p in usable]}


class GameSessionServiceProxyFailoverTests(unittest.TestCase):
    def setUp(self):
        self.sessions = SessionManager()

    def _service(self, proxies):
        return GameSessionService(self.sessions, _HubStub(proxies), proxy_url="http://default-proxy")

    def _creds(self):
        return {
            "server": "s61-br",
            "email": "user@example.com",
            "password": "secret",
            "gf_token": "",
            "lobby_account_id": 123,
        }

    def test_login_retries_with_next_reserved_proxy(self):
        service = self._service(["http://p1", "http://p2", "http://p3"])
        _FakeClient.behavior_by_proxy = {
            "http://p1": LoginError(
                "Falha ao buscar configuração do lobby: HTTPSConnectionPool(host='lobby.ikariam.gameforge.com', port=443): Max retries exceeded with url: /config/configuration.js (Caused by ProxyError('Unable to connect to proxy', OSError('Tunnel connection failed: 502 Bad Gateway')))"
            ),
            "http://p2": "ok",
        }

        with patch("sessions.game_session_service.GameClient", _FakeClient):
            client = service.get_or_login_game_client(
                account_id="acc-1",
                game_account_id="ga-1",
                creds=self._creds(),
                log=None,
            )

        self.assertEqual(client.proxy_url, "http://p2")
        self.assertEqual(service.hub.proxy_cooldown_calls, [])
        self.assertEqual(service.hub.clear_calls, ["ga-1"])

    def test_raw_timeout_tries_next_proxy_and_persists_sanitized_trace(self):
        service = self._service(["http://p1", "http://p2", "http://p3"])
        _FakeClient.behavior_by_proxy = {"http://p1": requests.ReadTimeout(
            "https://s61-br.ikariam.gameforge.com/index.php?token=private-token password=secret")}
        log = Mock()
        with patch("sessions.game_session_service.GameClient", _FakeClient):
            client = service.get_or_login_game_client(account_id="acc-1", game_account_id="ga-1", creds=self._creds(), log=log)
        self.assertEqual(client.proxy_url, "http://p2")
        diagnostic = next(call.args[1] for call in log.call_args_list if 'Diagnostico de login' in call.args[1])
        self.assertIn('ReadTimeout', diagnostic)
        self.assertIn('test_game_session_service.py', diagnostic)
        self.assertIn('"line":', diagnostic)
        self.assertNotIn('private-token', diagnostic)
        self.assertNotIn('password=secret', diagnostic)

    def test_raw_timeouts_on_all_proxies_record_cooldown_once(self):
        service = self._service(["http://p1", "http://p2", "http://p3"])
        _FakeClient.behavior_by_proxy = {p: requests.ReadTimeout("Read timed out") for p in service.hub._proxies}
        log = Mock()
        with patch("sessions.game_session_service.GameClient", _FakeClient):
            with self.assertRaises(LoginCooldownActive):
                service.get_or_login_game_client(account_id="acc-1", game_account_id="ga-1", creds=self._creds(), log=log)
        self.assertEqual(len(service.hub.proxy_cooldown_calls), 1)
        self.assertEqual(sum('Diagnostico de login' in c.args[1] for c in log.call_args_list), 3)

    def test_non_network_login_error_does_not_try_another_proxy(self):
        service = self._service(["http://p1", "http://p2"])
        _FakeClient.behavior_by_proxy = {"http://p1": LoginError("No account found for server s61-br")}
        with patch("sessions.game_session_service.GameClient", _FakeClient):
            with self.assertRaisesRegex(LoginError, 'No account found'):
                service.get_or_login_game_client(account_id="acc-1", game_account_id="ga-1", creds=self._creds())
        self.assertEqual(service.hub.clear_calls, [])
        self.assertEqual(service.hub.proxy_cooldown_calls, [])

    def test_login_enters_cooldown_after_third_proxy_failure(self):
        service = self._service(["http://p1", "http://p2", "http://p3"])
        failure = LoginError(
            "Falha ao conectar ao lobby: HTTPSConnectionPool(host='lobby.ikariam.gameforge.com', port=443): Max retries exceeded with url: /api/users/me (Caused by ProxyError('Unable to connect to proxy', OSError('Tunnel connection failed: 502 Bad Gateway')))"
        )
        _FakeClient.behavior_by_proxy = {
            "http://p1": failure,
            "http://p2": failure,
            "http://p3": failure,
        }

        with patch("sessions.game_session_service.GameClient", _FakeClient):
            with self.assertRaises(LoginCooldownActive):
                service.get_or_login_game_client(
                    account_id="acc-1",
                    game_account_id="ga-1",
                    creds=self._creds(),
                    log=None,
                )

        self.assertEqual(len(service.hub.proxy_cooldown_calls), 1)
        self.assertEqual(service.hub.login_400_calls, [])

    def test_a_hub_502_during_login_retries_soon_without_blocking_the_login(self):
        # N-337: the blackbox token comes from the hub; a 502 from the hub is not the proxy's fault
        service = self._service(["http://p1", "http://p2", "http://p3"])
        service.hub.base_url = "https://hub.example.com"
        _FakeClient.behavior_by_proxy = {"http://p1": requests.HTTPError(
            "502 Server Error: Bad Gateway for url: https://hub.example.com/api/agent/blackbox-token/")}
        with patch("sessions.game_session_service.GameClient", _FakeClient):
            with self.assertRaises(LoginCooldownActive) as raised:
                service.get_or_login_game_client(account_id="acc-1", game_account_id="ga-1", creds=self._creds())
        self.assertLessEqual(raised.exception.delay_seconds, 150)
        self.assertEqual(raised.exception.blocked_until, "")
        self.assertEqual(service.hub.proxy_cooldown_calls, [])
        self.assertEqual(service.hub.failed_reports, [[]])     # no proxy reported as failed


class OnDemandProxyTests(unittest.TestCase):
    """N-327: the agent reports the lobby proxy it could not log in through and tries the one the hub attaches."""

    def _creds(self):
        return {"server": "s61-br", "email": "user@example.com", "password": "secret", "gf_token": "", "lobby_account_id": 123}

    def test_a_failed_proxy_is_reported_and_the_new_one_is_tried_before_the_default(self):
        hub = _OnDemandHubStub(["http://p1", "http://p2", "http://p3"])
        service = GameSessionService(SessionManager(), hub, proxy_url="http://default-proxy")
        _FakeClient.behavior_by_proxy = {
            "http://p1": LoginError("Falha ao conectar ao lobby: Max retries exceeded (Caused by ProxyError('Tunnel connection failed: 502 Bad Gateway'))"),
            "http://p2": "ok",
        }
        with patch("sessions.game_session_service.GameClient", _FakeClient):
            client = service.get_or_login_game_client(account_id="acc-1", game_account_id="ga-1", creds=self._creds())
        self.assertEqual(client.proxy_url, "http://p2")
        self.assertEqual(hub.failed_reports, [[], ["http://p1"]])

    def test_the_default_proxy_failing_is_not_reported_to_the_hub(self):
        hub = _OnDemandHubStub([])
        service = GameSessionService(SessionManager(), hub, proxy_url="http://default-proxy")
        _FakeClient.behavior_by_proxy = {"http://default-proxy": requests.ConnectTimeout("timed out")}
        with patch("sessions.game_session_service.GameClient", _FakeClient):
            with self.assertRaises(LoginCooldownActive):
                service.get_or_login_game_client(account_id="acc-1", game_account_id="ga-1", creds=self._creds())
        self.assertEqual(hub.failed_reports, [[]])


if __name__ == "__main__":
    unittest.main()
