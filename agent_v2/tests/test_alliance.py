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
    from runners.alliance import (AllianceActionRunner, AllianceRunner, VIEWS, outline,  # noqa: E402
                                  read_pages, refresh, stock)
    from sessions.game_session_service import GameSessionService  # noqa: E402


LOCATION = {"cityId": 7, "position": 6}
SNAPSHOT = {"base_snapshot": {}, "cities": [{"id": 7, "buildings": [
    {"building": "embassy", "position": 6, "level": 1}]}]}
SUMMARY = """<table><tr><td>[VIP]</td><td>Demo</td></tr><tr><td>Membros:</td><td>2</td></tr></table>
<a href="?view=embassy&activeTab=tabEmbassyMembers&cityId=7&position=6">Membros</a>
<a href="?view=sendIKMessage&allyId=33&msgType=51">Circular</a>"""
NEXT = '<a href="?view=embassy&activeTab=tabEmbassyMembers&page=2">2</a>'
# Same shape as the game's #allyMemberList row (captured from the real embassy).
MEMBER = """<tr class="default"><td class="user_status online">18.12.2026</td>
<td><a href="?view=avatarProfile&avatarId={0}"><span class='flag br'><span class='avatarName'>Nick{0}</span></span></a></td>
<td class="cityInfo"><div class="magnify_icon">1</div><div class="infoTip invisible"><ul>
<li><a href="?view=island&islandId=3853&selectCity=9{0}" class="city">Cidade{0} [83:86]</a></li></ul></div></td>
<td class="smallFont"><a href="?view=embassyAssignRanks&cityId=7&position=6&with={0}">Líder</a></td>
<td>47.468</td><td class="action"><div></div></td></tr>"""


def game_client(client=None):
    """A client whose request path goes to session.get, as GameClient._request does for a GET."""
    client = client or Mock()
    client._action_request = ""
    client._request.side_effect = lambda method, url, **kw: client.session.get(url, **kw)
    return client


def response(html):
    return SimpleNamespace(status_code=200, text=json.dumps([["changeView", ["embassy", html]]]))


class AllianceTests(unittest.TestCase):
    def test_pagination_and_no_foreign_navigation(self):
        client = game_client()
        foreign = '<a href="https://outside.invalid/?view=embassy&activeTab=tabEmbassyMembers&page=3">x</a>'
        client.session.get.side_effect = [response(MEMBER.format(1)+NEXT+foreign), response(MEMBER.format(2)+NEXT)]
        rows = read_pages(client, LOCATION, VIEWS["members"], 2)
        self.assertEqual([r["id"] for r in rows], ["1", "2"])
        self.assertEqual(rows[1]["status"], "online")
        self.assertEqual(client.session.get.call_count, 2)

    def test_incomplete_keeps_last_and_revokes_privileged_data(self):
        client = game_client()
        client.session.get.side_effect = [response(SUMMARY), response(MEMBER.format(1))]
        old = {"tag": "VIP", "id": "33", "sections": {"members": {"at": 1}, "resources": {"at": 2}}}
        snapshot = {**SNAPSHOT, "base_snapshot": {"embassy": old}}
        data, errors = refresh(client, snapshot, {"alliance_tag": "VIP"}, {"members", "resources"})
        self.assertEqual(set(errors), {"members", "resources"})
        self.assertEqual(data["sections"], {"members": {"at": 1}})
        self.assertEqual(client.session.get.call_count, 2)

    def test_change_of_alliance(self):
        client = game_client()
        client.session.get.return_value = response(SUMMARY)
        self.assertEqual(refresh(client, SNAPSHOT, {"alliance_tag": "VIP", "alliance_id": "12"},
                                 {"members"}), ({}, ["changed"]))

    def test_tooltips_and_unknown_stock(self):
        # Same shape as the game's answer (captured): the table is filled by updateTemplateData.
        base = "embassyHomeSecretaryMembers .embassyTable "
        data = [["updateTemplateData", {
            base + ".sum .gold": {"text": "5K", "tooltip": "5.124"},
            base + ".avatar123 .name": {"text": "Nick", "href": "?view=avatarProfile&avatarId=123"},
            base + ".avatar123 .gold": {"text": "5K", "tooltip": "5.124"},
            base + ".avatar123 .resource": {"text": "0", "tooltip": "0"}, "page": 0, "sumPages": 2}]]
        rows, pages = stock(json.dumps(data))
        self.assertEqual((rows[0]["name"], rows[0]["values"], pages), ("Nick", [5124, 0, None, None, None, None], 2))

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
        client = game_client(runner.game_sessions.get_or_login_game_client.return_value)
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
        client = game_client(runner.game_sessions.get_or_login_game_client.return_value)
        client.session.get.side_effect = [response(SUMMARY), response(MEMBER.format(1)+MEMBER.format(2))]
        result = runner.execute({"job_id":"j","account_id":"a","game_account_id":"g",
                                "inputs":{"members":"manual","alliance_tag":"VIP"}})
        self.assertEqual(result.data["read"], ["members"])
        self.assertEqual(runner.hub.patch_snapshot_base.call_args.args[1]["embassy"]["completed"], "t")


    def test_status_bootstraps_once_using_reserved_proxy(self):
        from runners.alliance import bootstrap
        runner, client = Mock(), game_client()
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
        runner, client = Mock(), game_client()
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



EMBASSY_LINKS = (SUMMARY + '<a href="?view=embassyCommitAlliance&cityId=7&position=6">x</a>'
                 '<a href="?view=embassyEditRanks&cityId=7&position=6">r</a>'
                 '<a href="?view=editAllyPage&type=interior&cityId=7&position=6">i</a>'
                 '<a href="?view=embassyCharges&cityId=7&position=6">c</a>')
# Same shapes as the game's real forms (captured): no token inside the form -- the game adds it when sending.
CIRCULAR_FORM = ('<form action="index.php"><input type="hidden" name="action" value="Messages">'
                 '<input type="hidden" name="function" value="send"><input type="hidden" name="receiverId" value="1">'
                 '<input type="hidden" name="msgType" value="51"><input type="hidden" name="allyId" value="33">'
                 '<textarea name="content"></textarea></form>')
PAGE_FORM = ('<form action="index.php"><input type="hidden" name="action" value="AllyScreen">'
             '<input type="hidden" name="function" value="editText"><input type="hidden" name="type" value="interior">'
             '<input type="hidden" name="isPreview" value="0"><input type="text" name="homepage" value="">'
             '<textarea name="text">{saved}</textarea><input type="submit" name="submit" value="Guardar alterações"></form>')
OFFICES_FORM = ('<form action="index.php"><input type="hidden" name="action" value="AllyScreen">'
                '<input type="hidden" name="function" value="editPosts">' + "".join(
                    f'<select name="{n}"><option value="1" {{s1}}>A</option><option value="2" {{s2}}>B</option></select>'
                    for n in ("diplomat", "general", "homeSecretary")) + '</form>')
ADDRANK_FORM = ('<form method="post" name="addRank"><input type="hidden" name="cityId" value="7"><input type="hidden" name="position" value="6">'
                '<input type="hidden" name="action" value="AllyScreen"><input type="hidden" name="function" value="addRank">'
                '<input type="text" name="rankName"><input type="radio" name="opAutomatic" checked="checked">'
                '<input type="text" name="rautomatic"><input type="radio" name="opSpecialRank">'
                + "".join(f'<input type="checkbox" name="{n}">' for n in ("opUpgrade", "opDegrade", "opKick", "opMail", "opStatus",
                                                                        "opMemberCity", "opTreaty"))
                + '<select name="opForumRights"><option value="0" selected="selected">N</option><option value="2">L/E</option></select>'
                '<input type="submit" class="button" value="Salvar"></form>')
RANK_ROW = '<table><tr class="rowRanks"><td>Especial</td><td>Conselho <span class="smallFont"></span></td></tr></table>'
LEADER_SCREEN = ("<a onclick=\"commitAllianceConfirm('?action=AllyScreen&function=editLeader&cityId=7&position=6"
                 "&leader=2');\" href=\"#\">Deixar a liderança da aliança!</a>")


class _Game:
    """Answers the embassy and one action screen; records every request that changes the game."""

    def __init__(self, screen, after=None, after_embassy=None, feedback=10):
        self.screen, self.after, self.after_embassy, self.feedback = screen, after, after_embassy, feedback
        self.sent, self.once = [], []
        self.session = Mock()
        self.session.get.side_effect = lambda url, params=None, **kw: self._request("GET", url, params=params)
        self.session.post.side_effect = lambda url, data=None, **kw: self.sent.append(dict(data or {}))
        self._server_url = "https://s1-br.ikariam.gameforge.com/index.php"
        self._action_request = "T1"
        self.ajax_parser = __import__("game_client.parsers.json_parser", fromlist=["x"]).AjaxResponseParser()

    def _request(self, method, url, params=None, data=None, once=False, **kwargs):
        query = params or {}
        if method == "POST" or "action" in query:
            self.sent.append(dict(data or query))
            self.once.append(once)
            answer = [["updateGlobalData", {"actionRequest": "T2"}], ["provideFeedback", [{"type": self.feedback, "text": "ok"}]]]
            return SimpleNamespace(status_code=200, text=json.dumps(answer), json=lambda: answer)
        view = query["view"]
        if view == "embassy":
            html = self.after_embassy if (self.sent and self.after_embassy is not None) else EMBASSY_LINKS
        else:
            html = self.after if (self.sent and self.after is not None) else self.screen
        return SimpleNamespace(status_code=200, text=json.dumps([["changeView", [view, html]]]))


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
               "inputs": {"alliance_tag": "VIP", "alliance_id": "33", **inputs}}
        return runner.execute(job)

    def _stored(self, runner):
        calls = [c.args[1]["alliance_forms"] for c in runner.hub.patch_snapshot_base.call_args_list
                 if "alliance_forms" in c.args[1]]
        return calls[-1]

    def test_circular_is_sent_once_with_the_token_and_no_reading_stage(self):
        game = _Game(CIRCULAR_FORM)
        runner = self._runner(game)
        result = self._run(runner, key="circular", content="Reunião às 20h")
        self.assertEqual(len(game.sent), 1)
        self.assertEqual(game.once, [True])
        sent = game.sent[0]
        self.assertEqual({k: sent[k] for k in ("action", "function", "msgType", "allyId", "content", "actionRequest", "ajax")},
                         {"action": "Messages", "function": "send", "msgType": "51", "allyId": "33",
                          "content": "Reunião às 20h", "actionRequest": "T1", "ajax": "1"})
        self.assertTrue(result.data["ok"])
        self.assertTrue(runner.game_sessions.get_or_login_game_client.call_args.kwargs["lobby_only"])

    def test_page_is_saved_and_checked_on_the_editor(self):
        game = _Game(PAGE_FORM.format(saved="velho"), after=PAGE_FORM.format(saved="[b]novo[/b]"))
        runner = self._runner(game)
        result = self._run(runner, key="interior", text="[b]novo[/b]", homepage="")
        self.assertEqual((game.sent[0]["text"], game.sent[0]["isPreview"], game.sent[0]["submit"]),
                         ("[b]novo[/b]", "0", "Guardar alterações"))
        self.assertTrue(result.data["ok"])
        game = _Game(PAGE_FORM.format(saved="velho"))          # the game kept the old text: not confirmed
        self.assertFalse(self._run(self._runner(game), key="interior", text="novo").data["ok"])

    def test_page_is_checked_where_members_see_it_when_the_editor_hides_the_text(self):
        class Game(_Game):
            def _request(self, method, url, params=None, data=None, once=False, **kwargs):
                if (params or {}).get("activeTab") == "tabEmbassyAllyPage":
                    shown = '<div class="content allypage"><b>REGRAS [VIP]</b> Sem ofensas</div><div class="footer">' if self.sent else ""
                    return SimpleNamespace(status_code=200, text=json.dumps([["changeView", ["embassy", shown]]]))
                return super()._request(method, url, params=params, data=data, once=once, **kwargs)

        game = Game(PAGE_FORM.format(saved="..."))
        runner = self._runner(game)
        runner.hub.get_snapshot.return_value = {**SNAPSHOT, "base_snapshot": {"embassy": {"tag": "VIP", "sections": {}}}}
        result = self._run(runner, key="interior", text="[b]REGRAS [VIP][/b]\nSem ofensas [img_gold]")
        self.assertTrue(result.data["ok"])
        pages = [c.args[1]["embassy"]["sections"]["pages"]["rows"] for c in runner.hub.patch_snapshot_base.call_args_list
                 if "embassy" in c.args[1]][-1]
        self.assertEqual(next(r for r in pages if r["type"] == "interior")["source"], "[b]REGRAS [VIP][/b]\nSem ofensas [img_gold]")
        game = Game(PAGE_FORM.format(saved="..."))
        game.sent.append({})                  # the page shown does not have the text sent
        self.assertFalse(self._run(self._runner(game), key="interior", text="Outra coisa").data["ok"])

    def test_the_external_page_is_read_where_any_player_sees_it(self):
        from runners.alliance import read_texts
        seen = []

        class Client:
            _server_url = "u"

            def _request(self, method, url, params=None, **kw):
                seen.append({k: v for k, v in params.items() if k != "ajax"})
                box = "EXTERNA" if params.get("view") == "allyPage" else "INTERNA"
                html = f'<div class="content allypage"><b>{box}</b></div><div class="footer">'
                return SimpleNamespace(status_code=200, text=json.dumps([["changeView", [params["view"], html]]]))

        rows = read_texts(Client(), {"cityId": "1"}, [], "6")           # plain member: no editor link
        self.assertEqual([(r["type"], r["text"]) for r in rows], [("view", "INTERNA"), ("public", "EXTERNA")])
        self.assertIn({"cityId": "1", "view": "allyPage", "allyId": "6"}, seen)

    def test_pages_in_html_are_looked_for_by_their_text(self):
        from runners.alliance import plain
        self.assertEqual(plain('<div style="color:#E0B44C"><b>[VIP] VERY</b><br>&#9876; Honra</div>'), "[VIP] VERY ⚔ Honra")
        self.assertEqual(plain("[b]REGRAS [VIP][/b] [img_gold]\nSem ofensas"), "REGRAS [VIP] Sem ofensas")

    def test_offices_only_with_members_the_game_offers(self):
        game = _Game(OFFICES_FORM.format(s1="selected", s2=""), after=OFFICES_FORM.format(s1="", s2="selected"))
        runner = self._runner(game)
        result = self._run(runner, key="offices", diplomat="2", general="2", homeSecretary="2")
        self.assertEqual({k: game.sent[0][k] for k in ("diplomat", "general", "homeSecretary")},
                         {"diplomat": "2", "general": "2", "homeSecretary": "2"})
        self.assertTrue(result.data["ok"])
        game = _Game(OFFICES_FORM.format(s1="selected", s2=""))
        self.assertFalse(self._run(self._runner(game), key="offices", diplomat="9", general="2", homeSecretary="2").success)
        self.assertFalse(game.sent)

    def test_leader_uses_the_games_own_request_and_the_typed_tag(self):
        game = _Game(LEADER_SCREEN, after_embassy=SUMMARY)
        runner = self._runner(game)
        self.assertFalse(self._run(runner, key="leader", leader="2", confirm_tag="ABC").success)
        self.assertFalse(game.sent)
        self.assertFalse(self._run(runner, key="leader", leader="5", confirm_tag="VIP").success)
        self.assertFalse(game.sent)
        result = self._run(runner, key="leader", leader="2", confirm_tag="[VIP]")
        self.assertEqual({k: game.sent[0][k] for k in ("action", "function", "leader")},
                         {"action": "AllyScreen", "function": "editLeader", "leader": "2"})
        self.assertTrue(result.data["ok"])

    def test_a_new_rank_is_created_and_found_on_the_ranks(self):
        game = _Game(ADDRANK_FORM, after=RANK_ROW + ADDRANK_FORM)
        runner = self._runner(game)
        result = self._run(runner, key="addrank", rank_name="Conselho", special=True, forum="2",
                           permissions=["opMail", "opStatus"])
        sent = game.sent[0]
        self.assertEqual({k: sent.get(k) for k in ("function", "rankName", "opSpecialRank", "opAutomatic", "opMail",
                                                  "opStatus", "opKick", "opForumRights")},
                         {"function": "addRank", "rankName": "Conselho", "opSpecialRank": "on", "opAutomatic": None,
                          "opMail": "on", "opStatus": "on", "opKick": None, "opForumRights": "2"})
        self.assertTrue(result.data["ok"])
        game = _Game(ADDRANK_FORM)
        self._run(self._runner(game), key="addrank", rank_name="Guerreiro", points="50000")
        self.assertEqual((game.sent[0]["opAutomatic"], game.sent[0]["rautomatic"]), ("on", "50000"))
        game = _Game(ADDRANK_FORM)
        self.assertFalse(self._run(self._runner(game), key="addrank", rank_name="X", permissions=["opDissolve"]).success)
        self.assertFalse(game.sent)

    def test_wrong_screen_or_password_sends_nothing(self):
        for screen in (CIRCULAR_FORM.replace('value="33"', 'value="99"'),
                       CIRCULAR_FORM.replace("</form>", '<input type="password" name="pw"></form>')):
            game = _Game(screen)
            runner = self._runner(game)
            self.assertFalse(self._run(runner, key="circular", content="x").success)
            self.assertFalse(game.sent)

    def test_a_refusal_from_the_game_is_reported(self):
        game = _Game(CIRCULAR_FORM, feedback=11)
        runner = self._runner(game)
        result = self._run(runner, key="circular", content="x")
        self.assertFalse(result.data["ok"])
        self.assertIn("recusou", self._stored(runner)["circular"]["result"])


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
        game = _Game(CIRCULAR_FORM.replace("</form>", '<input type="hidden" name="actionRequest" value="T5"></form>'))
        runner.game_sessions.get_or_login_game_client.return_value = game
        with unittest.mock.patch("runners.alliance.time.sleep"):
            result = runner.execute({"job_id": "j", "account_id": "a", "game_account_id": "g", "inputs": {}})
        self.assertGreaterEqual(result.data["screens"], 4)
        self.assertFalse(game.sent)
        logged = [c.args[2] for c in runner.log.call_args_list if c.args[2].startswith("CAPTURE ")]
        body = zlib.decompress(base64.b64decode(logged[0].split(" ")[3])).decode()
        self.assertNotRegex(body, r"actionRequest\\?\" value=\\?\"T\d")


class ScreenReaderTests(unittest.TestCase):
    """Each embassy screen, in the same shape the game sends (structure captured from the real screens)."""

    def test_treaties(self):
        from runners.alliance import treaties
        html = ('<table><tr><th>Aliança</th><th>Tratado cultural</th><th>Total</th></tr>'
                '<tr><td>Outra Ally - [<a href="?view=allyPage&allyId=547">-OA-</a>] </td><td>4</td><td>4</td></tr>'
                '<tr><td colspan="3"> </td></tr></table>')
        self.assertEqual(treaties(html), [{"ally_id": "547", "tag": "-OA-", "name": "Outra Ally",
                                           "counts": {"Tratado cultural": 4, "Total": 4}}])

    def test_troops(self):
        from runners.alliance import troops
        html = ('<table><tr><th title="Jogador"><a href="?orderBy=playerDesc">Jogador</a></th>'
                '<th title="Hoplita"><a href="?view=embassyGeneralTroops&orderBy=303Asc"></a></th></tr>'
                '<tr><td><a href="?view=avatarProfile&avatarId=9">Nick</a>'
                '<a href="?view=sendIKMessage&receiverId=9" title="Escrever mensagem"></a></td><td>1.200 </td></tr>'
                '<tr class="bold"><td>Total</td><td> 1.200 </td></tr></table>')
        self.assertEqual(troops(html), [{"id": "9", "name": "Nick", "units": {"303": 1200},
                                         "unit_names": {"303": "Hoplita"}}])

    def test_offices(self):
        from runners.alliance import offices
        html = ('<form action="index.php?action=AllyScreen&function=editPosts"><select name="general">'
                '<option value="1">A</option><option value="2" selected class="own">B</option></select></form>')
        self.assertEqual(offices(html)[0]["office"], "general")
        self.assertEqual((offices(html)[0]["id"], offices(html)[0]["name"]), ("2", "B"))

    def test_ranks(self):
        from runners.alliance import ranks
        html = ('<tr class="rowRanks alt"><td>Estatuto inicial</td><td class="left"> Membro<br/>'
                '<span class="smallFont">novatos</span></td><td><input type="checkbox" id="opMail[0]" name="opMail" '
                'checked="checked" disabled="disabled"/></td></tr>')
        self.assertEqual(ranks(html), [{"id": "0", "kind": "Estatuto inicial", "name": "Membro",
                                        "description": "novatos", "permissions": ["opMail"]}])

    def test_listing_leaves_filters_and_messages_out(self):
        from runners.alliance import EMPTY, listing, text
        html = ('<form><table class="search"><tr><td><input type="radio" name="filter" value="0"></td><td>Todos</td>'
                '</tr></table></form><table><tr><th>Período</th><th>Ação</th></tr>'
                '<tr><td colspan="2">Nenhum membro de sua aliança está sendo atacado no momento.</td></tr></table>')
        self.assertEqual(listing(html), [])
        self.assertTrue(EMPTY.search(text(html)))

    def test_page_editor(self):
        from runners.alliance import page_source
        html = ('<form action="index.php"><input type="hidden" name="action" value="AllyScreen">'
                '<input type="hidden" name="function" value="editText"><input type="hidden" name="type" value="interior">'
                '<input type="text" name="homepage" value="site"><textarea name="text">[b]Oi[/b] &amp; tchau</textarea>'
                '<input type="submit" name="submit" value="Guardar"></form>')
        self.assertEqual(page_source(html), {"source": "[b]Oi[/b] & tchau", "homepage": "site"})
