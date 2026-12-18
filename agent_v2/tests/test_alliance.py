import json
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

# Other test modules swap the agent's packages for stubs (no __file__). Import the real ones with the stubs set aside;
# patch.dict puts sys.modules back exactly as it was, so the modules that rely on the stubs are not affected.
_OWN = {"core", "game_client", "parsers", "runners", "services", "sessions"}
with patch.dict(sys.modules):
    for _name in [n for n, m in list(sys.modules.items())
                  if n.split(".")[0] in _OWN and getattr(m, "__file__", None) is None]:
        del sys.modules[_name]
    from runners.alliance import (AllianceActionRunner, AllianceRunner, VIEWS, outline, pick_form,  # noqa: E402
                                  read_pages, refresh, stock)
    from sessions.game_session_service import GameSessionService  # noqa: E402


LOCATION = {"cityId": 7, "position": 6}
SNAPSHOT = {"base_snapshot": {}, "cities": [{"id": 7, "buildings": [
    {"building": "embassy", "position": 6, "level": 1}]}]}
SUMMARY = """<table><tr><td>[VIP]</td><td>Demo</td></tr><tr><td>Membros:</td><td>2</td></tr></table>
<a href="?view=embassy&activeTab=tabEmbassyMembers&cityId=7&position=6">Membros</a>
<a href="?view=sendIKMessage&allyId=33&msgType=51">Circular</a>"""
NEXT = '<a href="?view=embassy&activeTab=tabEmbassyMembers&page=2">2</a>'
MEMBER = """<tr><td>Hoje</td><td><a class="avatarName" href="?avatarId={0}">Nick{0}</a>
<span class="user_status online"></span></td><td>Cidade</td><td>Líder</td><td>10</td></tr>"""


def response(html):
    return SimpleNamespace(status_code=200, text=json.dumps([["changeView", ["embassy", html]]]))


class AllianceTests(unittest.TestCase):
    def test_pagination_and_no_foreign_navigation(self):
        client = Mock()
        foreign = '<a href="https://outside.invalid/?view=embassy&activeTab=tabEmbassyMembers&page=3">x</a>'
        client.session.get.side_effect = [response(MEMBER.format(1)+NEXT+foreign), response(MEMBER.format(2)+NEXT)]
        rows = read_pages(client, LOCATION, VIEWS["members"], 2)
        self.assertEqual([r["id"] for r in rows], ["1", "2"])
        self.assertEqual(rows[1]["status"], "online")
        self.assertEqual(client.session.get.call_count, 2)

    def test_incomplete_keeps_last_and_revokes_privileged_data(self):
        client = Mock()
        client.session.get.side_effect = [response(SUMMARY), response(MEMBER.format(1))]
        old = {"tag": "VIP", "id": "33", "sections": {"members": {"at": 1}, "resources": {"at": 2}}}
        snapshot = {**SNAPSHOT, "base_snapshot": {"embassy": old}}
        data, errors = refresh(client, snapshot, {"alliance_tag": "VIP"}, {"members", "resources"})
        self.assertEqual(set(errors), {"members", "resources"})
        self.assertEqual(data["sections"], {"members": {"at": 1}})
        self.assertEqual(client.session.get.call_count, 2)

    def test_change_of_alliance(self):
        client = Mock()
        client.session.get.return_value = response(SUMMARY)
        self.assertEqual(refresh(client, SNAPSHOT, {"alliance_tag": "VIP", "alliance_id": "12"},
                                 {"members"}), ({}, ["changed"]))

    def test_tooltips_and_unknown_stock(self):
        data = {"embassyTable": {"123": {"gold": {"tooltip": "5.124", "value": "5K"}, "resource": 0},
                                 "sum": {"gold": 5124}}}
        self.assertEqual(stock(json.dumps(data))[0]["values"], [5124, 0, None, None, None, None])

    def test_no_proxy_no_login(self):
        service = GameSessionService(Mock(), Mock(), "default-proxy")
        service._check_login_cooldown = Mock()
        service._lobby_proxy_urls = Mock(return_value=[])
        with self.assertRaisesRegex(RuntimeError, "proxy reservado"):
            service.get_or_login_game_client(account_id="a", game_account_id="b", creds={}, lobby_only=True)

    def test_job_reschedules_without_querying_manual_sections(self):
        runner = AllianceRunner(Mock(), Mock())
        runner.resolve_credentials = Mock(return_value={"a": "b"})
        runner.game_sessions = Mock()
        runner.save_game_client = Mock()
        runner.hub.get_snapshot.return_value = SNAPSHOT
        client = runner.game_sessions.get_or_login_game_client.return_value
        client.session.get.return_value = response(SUMMARY)
        job = {"job_id":"j","account_id":"a","game_account_id":"g",
               "inputs":{"summary":"24","members":"manual","alliance_tag":"VIP"}}
        result = runner.execute(job)
        self.assertEqual(result.reschedule_seconds, 86400)
        self.assertEqual(client.session.get.call_count, 1)
        self.assertTrue(runner.game_sessions.get_or_login_game_client.call_args.kwargs["lobby_only"])

    def test_manual_wakes_only_the_requested_section(self):
        runner = AllianceRunner(Mock(), Mock())
        runner.resolve_credentials = Mock(return_value={"a": "b"})
        runner.game_sessions = Mock()
        runner.save_game_client = Mock()
        runner.hub.get_snapshot.return_value = {**SNAPSHOT, "base_snapshot": {
            "embassy": {"tag": "VIP", "request":{"section":"members","token":"t"}}}}
        client = runner.game_sessions.get_or_login_game_client.return_value
        client.session.get.side_effect = [response(SUMMARY), response(MEMBER.format(1)+MEMBER.format(2))]
        result = runner.execute({"job_id":"j","account_id":"a","game_account_id":"g",
                                "inputs":{"members":"manual","alliance_tag":"VIP"}})
        self.assertEqual(result.data["read"], ["members"])
        self.assertEqual(runner.hub.patch_snapshot_base.call_args.args[1]["embassy"]["completed"], "t")


    def test_status_bootstraps_once_using_reserved_proxy(self):
        from runners.alliance import bootstrap
        runner, client = Mock(), Mock()
        client.session._proxy_url = "reserved"
        runner.game_sessions._lobby_proxy_urls.return_value = ["reserved"]
        client.session.get.return_value = response(SUMMARY)
        own = {"tag": "VIP", "id": "33"}
        bootstrap(runner, client, "a", "g", own, {}, SNAPSHOT)
        data = runner.hub.patch_snapshot_base.call_args.args[1]
        bootstrap(runner, client, "a", "g", own, data, SNAPSHOT)
        self.assertEqual(client.session.get.call_count, 1)
        self.assertIn(VIEWS["members"], data["embassy"]["links"])

    def test_general_uses_only_approved_views(self):
        from runners.alliance import follow_attacks
        runner, client = Mock(), Mock()
        client.session._proxy_url = "reserved"
        runner.game_sessions._lobby_proxy_urls.return_value = ["reserved"]
        current = {"tag": "VIP", "id": "33", "links": [VIEWS["attacks"]]}
        snapshot = {**SNAPSHOT, "base_snapshot": {"embassy": current}}
        follow_attacks(runner, client, "a", "g", snapshot, "j")
        client.session.get.assert_not_called()
        current["follow_701"] = True
        military = response("<div>Não há ataques</div>")
        military.text = military.text.replace('"embassy"', '"embassyGeneralAttacksToAlly"')
        client.session.get.side_effect = [
            response(SUMMARY + '<a href="?view=embassyGeneralAttacksToAlly">Ataques</a>'), military]
        follow_attacks(runner, client, "a", "g", snapshot, "j")
        self.assertEqual(client.session.get.call_count, 2)
        data = runner.hub.patch_snapshot_base.call_args.args[1]
        self.assertEqual(data["embassy"]["sections"]["attacks"]["rows"], [])



EMBASSY_LINKS = (SUMMARY + '<a href="?view=embassyDissolve&cityId=7&position=6">x</a>'
                 '<a href="?view=editAllyPage&type=interior&cityId=7&position=6">i</a>')
CIRCULAR_FORM = ('<form action="index.php"><input type="hidden" name="action" value="Messages">'
                 '<input type="hidden" name="function" value="send"><input type="hidden" name="msgType" value="51">'
                 '<input type="hidden" name="allyId" value="33"><input type="hidden" name="actionRequest" value="{token}">'
                 '<textarea name="content"></textarea><input type="submit" name="send" value="Enviar"></form>')
DISSOLVE_FORM = ('<form action="index.php"><input type="hidden" name="action" value="Alliance">'
                 '<input type="hidden" name="function" value="dissolve"><input type="hidden" name="actionRequest" value="{token}">'
                 '<select name="reason"><option value="1">Fim</option><option value="2">Outro</option></select>'
                 '<input type="submit" name="ok" value="Dispersar"></form>')


class _Game:
    """Answers the embassy and one action screen; counts what is posted."""

    def __init__(self, screen, after_embassy=None):
        self.screen, self.after_embassy, self.posts, self.token = screen, after_embassy, [], 0
        self.session = Mock()
        self.session.get.side_effect = self.get
        self.session.post.side_effect = self.post
        self._server_url = "https://s1-br.ikariam.gameforge.com/index.php"

    def get(self, url, params=None, **kwargs):
        view = params["view"]
        if view == "embassy":
            html = self.after_embassy if (self.posts and self.after_embassy is not None) else EMBASSY_LINKS
        else:
            self.token += 1
            html = self.screen.format(token=f"T{self.token}")
        return SimpleNamespace(status_code=200, text=json.dumps([["changeView", [view, html]]]))

    def post(self, url, data=None, **kwargs):
        self.posts.append(dict(data))
        return SimpleNamespace(status_code=200, text="")


class AllianceActionTests(unittest.TestCase):
    def _runner(self, game):
        runner = AllianceActionRunner(Mock(), Mock())
        runner.resolve_credentials = Mock(return_value={"a": "b"})
        runner.game_sessions = Mock()
        runner.game_sessions.get_or_login_game_client.return_value = game
        runner.save_game_client = Mock()
        runner.log = Mock()
        runner.hub.get_snapshot.return_value = SNAPSHOT
        return runner

    def _run(self, runner, **inputs):
        job = {"job_id": "j", "account_id": "a", "game_account_id": "g",
               "inputs": {"alliance_tag": "VIP", **inputs}}
        return runner.execute(job)

    def _stored(self, runner):
        return runner.hub.patch_snapshot_base.call_args_list[-1].args[1]["alliance_forms"]

    def test_forms_are_picked_only_when_they_are_the_expected_ones(self):
        self.assertIsNotNone(pick_form("sendIKMessage", outline(CIRCULAR_FORM.format(token="x")), "33"))
        self.assertIsNone(pick_form("sendIKMessage", outline(CIRCULAR_FORM.format(token="x")), "99"))
        two = outline(DISSOLVE_FORM.format(token="a") + DISSOLVE_FORM.format(token="b"))
        self.assertIsNone(pick_form("embassyDissolve", two))
        outside = outline('<form action="https://outside.invalid/index.php"><input type="hidden" name="actionRequest" value="x">'
                          '<input type="hidden" name="action" value="Alliance"></form>')
        self.assertIsNone(pick_form("embassyDissolve", outside))

    def test_reading_stores_the_screen_and_sends_nothing(self):
        game = _Game(CIRCULAR_FORM)
        runner = self._runner(game)
        self.assertTrue(self._run(runner, key="sendIKMessage", stage="read").success)
        state = self._stored(runner)["sendIKMessage"]
        self.assertEqual(state["stage"], "read")
        self.assertNotIn("actionRequest", state["form"]["hidden"])
        self.assertFalse(game.posts)
        self.assertTrue(runner.game_sessions.get_or_login_game_client.call_args.kwargs["lobby_only"])

    def test_sending_refuses_a_changed_screen_or_a_wrong_tag(self):
        runner = self._runner(_Game(DISSOLVE_FORM))
        self._run(runner, key="embassyDissolve", stage="read")
        version = self._stored(runner)["embassyDissolve"]["version"]
        game = _Game(DISSOLVE_FORM.replace("Outro", "Mudou"))
        runner = self._runner(game)
        self._run(runner, key="embassyDissolve", stage="send", version=version, confirm_tag="VIP", choices={"reason": "1"})
        self.assertFalse(game.posts)
        self.assertIn("mudou", self._stored(runner)["embassyDissolve"]["error"])
        game = _Game(DISSOLVE_FORM)
        runner = self._runner(game)
        self._run(runner, key="embassyDissolve", stage="send", version=version, confirm_tag="ABC", choices={"reason": "1"})
        self.assertFalse(game.posts)

    def test_dispersing_posts_once_with_a_fresh_token_and_checks_the_embassy(self):
        runner = self._runner(_Game(DISSOLVE_FORM))
        self._run(runner, key="embassyDissolve", stage="read")
        version = self._stored(runner)["embassyDissolve"]["version"]
        game = _Game(DISSOLVE_FORM, after_embassy="<p>Sem aliança</p>")
        runner = self._runner(game)
        result = self._run(runner, key="embassyDissolve", stage="send", version=version, confirm_tag="[VIP]",
                           choices={"reason": "2"})
        self.assertEqual(len(game.posts), 1)
        self.assertEqual({k: game.posts[0][k] for k in ("action", "function", "reason", "ok", "actionRequest")},
                         {"action": "Alliance", "function": "dissolve", "reason": "2", "ok": "Dispersar",
                          "actionRequest": "T1"})
        self.assertTrue(result.data["ok"])
        self.assertEqual(self._stored(runner)["embassyDissolve"]["result"], "Aliança dispersada.")

    def test_a_password_screen_is_never_filled(self):
        game = _Game(DISSOLVE_FORM.replace("</select>", '</select><input type="password" name="pw">'))
        runner = self._runner(game)
        self.assertFalse(self._run(runner, key="embassyDissolve", stage="read").success)
        self.assertIn("senha", self._stored(runner)["embassyDissolve"]["error"])
        self.assertFalse(game.posts)


class FirstReadingTests(unittest.TestCase):
    def test_a_sync_created_before_the_tag_was_known_adopts_the_alliance(self):
        runner = AllianceRunner(Mock(), Mock())
        runner.resolve_credentials = Mock(return_value={"a": "b"})
        runner.game_sessions = Mock()
        runner.save_game_client = Mock()
        runner.log = Mock()
        runner.hub.get_snapshot.return_value = SNAPSHOT
        game = _Game("<p>x</p>")
        runner.game_sessions.get_or_login_game_client.return_value = game
        job = {"job_id": "j", "account_id": "a", "game_account_id": "g",
               "inputs": {"alliance_tag": "", "summary": "manual", "applications": "manual"}}
        result = runner.execute(job)
        stored = runner.hub.patch_snapshot_base.call_args.args[1]["embassy"]
        self.assertEqual(stored["tag"], "VIP")
        self.assertEqual(result.reschedule_inputs["alliance_tag"], "VIP")
        self.assertIn("summary", result.data["read"])


class CaptureTests(unittest.TestCase):
    def test_capture_only_reads_and_scrubs_the_game_tokens(self):
        import base64
        import zlib
        from runners.alliance import AllianceCaptureRunner, scrub
        self.assertNotIn("T9", scrub('<input type="hidden" name="actionRequest" value="T9">'))
        self.assertNotIn("T9", scrub('{"actionRequest":"T9"}'))
        runner = AllianceCaptureRunner(Mock(), Mock())
        runner.resolve_credentials = Mock(return_value={"a": "b"})
        runner.game_sessions = Mock()
        runner.save_game_client = Mock()
        runner.log = Mock()
        runner.hub.get_snapshot.return_value = SNAPSHOT
        game = _Game(DISSOLVE_FORM)
        runner.game_sessions.get_or_login_game_client.return_value = game
        with unittest.mock.patch("runners.alliance.time.sleep"):
            result = runner.execute({"job_id": "j", "account_id": "a", "game_account_id": "g", "inputs": {}})
        self.assertGreaterEqual(result.data["screens"], 4)
        self.assertFalse(game.posts)
        logged = [c.args[2] for c in runner.log.call_args_list if c.args[2].startswith("CAPTURE ")]
        body = zlib.decompress(base64.b64decode(logged[0].split(" ")[3])).decode()
        self.assertNotRegex(body, r"actionRequest\\?\" value=\\?\"T\d")
