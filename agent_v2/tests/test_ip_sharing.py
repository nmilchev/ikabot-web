"""N-265: sanitized structures captured from optionsIPSharing, 2026-12-01."""
import unittest
from unittest.mock import MagicMock, patch

from game_client.actions.ip_sharing import IPSharingAction, parse_sharing
from game_client.exceptions import ActionError


def listing(state=None):
    body = '<form><input name="function" value="friendInviteExistingPlayer"></form><table><tr><th class="player center">Nome do jogador</th></tr>'
    if state:
        types = {"active": [114], "incoming": [112, 113], "pending": [111]}[state]
        body += '<tr><td class="player center ">Partner</td><td class="actions center">'
        for code in types:
            body += f'<a href="?view=sendIKMessage&amp;receiverId=42&amp;msgType={code}">Ação</a>'
        body += '</td></tr>'
    return [["updateGlobalData", {"actionRequest": "fresh"}], ["changeView", ["optionsIPSharing", body+"</table>"]]]


def compose(code=110, name="Partner", receiver="42"):
    fields = {"action": "Messages", "function": "send", "receiverId": receiver, "msgType": str(code)}
    body = ''.join(f'<input name="{k}" value="{v}">' for k,v in fields.items())
    body += f'<a href="?view=avatarProfile&avatarId={receiver}">{name}</a>'
    return [["changeView", ["sendIKMessage", body]]]


class IPSharingTests(unittest.TestCase):
    def test_inbox_check_does_not_read_ip_sharing_as_a_side_effect(self):
        from runners.diplomacy import DiplomacyCheckRunner
        runner = DiplomacyCheckRunner(MagicMock(),MagicMock())
        client = MagicMock()
        client.get_diplomacy_inbox.return_value = {"messages":[]}
        with patch.object(runner,"resolve_credentials",return_value={"token":"test"}), \
             patch.object(runner,"get_or_login_game_client",return_value=client), \
             patch.object(runner,"save_game_client"), patch.object(runner,"log"), \
             patch("game_client.actions.ip_sharing.IPSharingAction.read") as sharing_read:
            result = runner.execute({"job_id":"job","account_id":"account","game_account_id":"ga","inputs":{"city_id":"1"}})
        self.assertTrue(result.success)
        sharing_read.assert_not_called()

    def setUp(self):
        self.client = MagicMock()
        self.client._action_request = "old"
        self.action = IPSharingAction(self.client)

    def replies(self, *values):
        self.client._request.side_effect = [MagicMock(json=MagicMock(return_value=v)) for v in values]

    def test_active_incoming_pending_and_empty_are_distinct(self):
        for state in ("active", "incoming", "pending"):
            self.assertEqual(parse_sharing(listing(state))["peers"], [{"name":"Partner", "player_id":"42", "state":state}])
        self.assertEqual(parse_sharing(listing())["peers"], [])

    def test_login_or_changed_page_is_not_an_empty_agreement_list(self):
        for payload in ([], [["changeView",["optionsIPSharing","<div>Login</div>"]]], [["custom",["reload",{"link":"https://lobby.example"}]]]):
            with self.assertRaises(ActionError):
                parse_sharing(payload)

    def test_invitation_resolves_exact_player_then_sends_once_and_reads_back(self):
        self.replies(listing(), compose(), listing("pending"))
        result = self.action.execute("invite", "Partner")
        self.assertEqual(result["peers"][0]["state"], "pending")
        self.client._ajax.assert_called_once()
        params = self.client._ajax.call_args.args[1]
        self.assertEqual((params["receiverId"], params["msgType"], params["actionRequest"]), ("42", "110", "fresh"))

    def test_no_duplicate_invitation_or_accept_of_active_treaty(self):
        for mode in ("invite", "accept"):
            self.replies(listing("active"))
            self.assertTrue(self.action.execute(mode, "Partner")["already_present"])
        self.client._ajax.assert_not_called()

    def test_accept_requires_current_invitation_and_confirms_active_state(self):
        self.replies(listing("incoming"), compose(112), listing("active"))
        self.assertEqual(self.action.execute("accept", "Partner")["peers"][0]["state"], "active")
        self.assertEqual(self.client._ajax.call_args.args[1]["msgType"], "112")

    def test_old_message_or_wrong_recipient_cannot_trigger_accept_or_invite(self):
        self.replies(listing())
        with self.assertRaises(ActionError):
            self.action.execute("accept", "Partner")
        self.replies(listing(), compose(name="Other Partner"))
        with self.assertRaises(ActionError):
            self.action.execute("invite", "Partner")
        self.client._ajax.assert_not_called()

    def test_unconfirmed_write_is_reported_without_resending(self):
        self.replies(listing(), compose(), listing())
        with self.assertRaisesRegex(ActionError, "não foi confirmado"):
            self.action.execute("invite", "Partner")
        self.client._ajax.assert_called_once()

    def test_game_reload_refuses_before_any_write(self):
        self.replies([["custom",["reload",{"link":"https://lobby.example/"}]]])
        with self.assertRaises(ActionError):
            self.action.execute("invite", "Partner")
        self.client._ajax.assert_not_called()

    def test_cancel_requires_current_active_peer_and_confirms_removal(self):
        self.replies(listing("active"), compose(114), listing())
        result = self.action.execute("cancel", "Partner", "42")
        self.assertEqual(result["peers"], [])
        self.assertEqual(self.client._ajax.call_args.args[1]["msgType"], "114")
        self.client._ajax.assert_called_once()

    def test_cancel_never_sends_for_a_different_peer_or_a_pending_invitation(self):
        for payload, identifier in ((listing("active"), "77"),(listing("incoming"), "42")):
            self.replies(payload)
            with self.assertRaises(ActionError):
                self.action.execute("cancel","Partner",identifier)
        self.client._ajax.assert_not_called()

    def test_cancel_is_not_successful_until_the_game_removes_the_peer(self):
        self.replies(listing("active"), compose(114), listing("active"))
        with self.assertRaisesRegex(ActionError,"não foi confirmada"):
            self.action.execute("cancel","Partner","42")
        self.client._ajax.assert_called_once()

    def test_decline_current_invitation_and_already_absent_cancel(self):
        self.replies(listing("incoming"),compose(113),listing())
        self.assertEqual(self.action.execute("decline","Partner","42")["peers"],[])
        self.assertEqual(self.client._ajax.call_args.args[1]["msgType"],"113")
        self.client._ajax.reset_mock()
        self.replies(listing())
        self.assertTrue(self.action.execute("cancel","Partner","42")["already_absent"])
        self.client._ajax.assert_not_called()

    @patch("core.heartbeat._fetch_external_ip", return_value="<html>proxy unavailable</html>")
    def test_failed_ip_measurement_does_not_discard_game_evidence(self, lookup):
        from runners.diplomacy import save_ip_sharing
        from datetime import datetime
        hub = MagicMock()
        self.client.session._proxy_url = ""
        save_ip_sharing(hub,"ga",self.client,{"peers":[]})
        payload = hub._post.call_args.args[1]
        self.assertIsNone(payload["exit_ip"])
        self.assertEqual(payload["peers"],[])
        self.assertIsNotNone(datetime.fromisoformat(payload["observed_at"]).tzinfo)

    @patch("core.heartbeat._fetch_external_ip", return_value="192.0.2.20")
    def test_report_uses_session_proxy_without_transmitting_its_credentials(self, lookup):
        from runners.diplomacy import save_ip_sharing
        hub = MagicMock()
        self.client.session._proxy_url = "http://private-user:private-password@192.0.2.10:8080"
        save_ip_sharing(hub,"ga",self.client,{"peers":[]})
        payload = hub._post.call_args.args[1]
        self.assertEqual(payload["exit_ip"],"192.0.2.20")
        self.assertEqual(len(payload["proxy_fingerprint"]),64)
        self.assertNotIn("private-user",str(payload))
        self.assertNotIn("private-password",str(payload))


if __name__ == "__main__":
    unittest.main()


class CloseAllTests(unittest.TestCase):
    """N-334: one job closes every missing pair, reading each side before acting."""

    def setUp(self):
        self.names = {"a": "Alfa", "b": "Beta", "c": "Gama"}
        self.view = {}          # (who, other) -> state as "who" sees it in the game
        self.calls = []
        self.stuck = set()      # invitations that never show on the other side
        test = self

        class FakeAction:
            def __init__(self, client):
                self.ga = client

            def read(self):
                peers = [{"name": test.names[o], "player_id": o, "state": s}
                         for (w, o), s in test.view.items() if w == self.ga]
                return {"peers": peers}

            def execute(self, mode="read", target_name="", target_player_id=""):
                other = next(k for k, v in test.names.items() if v == target_name)
                test.calls.append((self.ga, mode, other))
                if mode == "invite":
                    test.view[(self.ga, other)] = "pending"
                    if (self.ga, other) not in test.stuck:
                        test.view[(other, self.ga)] = "incoming"
                elif mode == "accept":
                    test.view[(self.ga, other)] = test.view[(other, self.ga)] = "active"
                return self.read()

        from runners.diplomacy import IPSharingRunner
        self.runner = IPSharingRunner(MagicMock(), MagicMock())
        self.saved = []
        self.patches = [
            patch("game_client.actions.ip_sharing.IPSharingAction", FakeAction),
            patch.object(self.runner, "resolve_credentials", return_value={"email": "x"}),
            patch.object(self.runner, "get_or_login_game_client", side_effect=lambda j, acc, ga, c: ga),
            patch.object(self.runner, "save_game_client"),
            patch.object(self.runner, "log"),
            patch("runners.diplomacy.save_ip_sharing", side_effect=lambda hub, ga, client, result, outcomes=None: self.saved.append((ga, outcomes))),
            patch("time.sleep"),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def run_close(self, pairs):
        accounts = [{"id": k, "name": v, "account_id": "gf"} for k, v in self.names.items()]
        return self.runner.execute({"job_id": "j", "account_id": "gf", "game_account_id": "a",
                                    "inputs": {"mode": "close", "accounts": accounts, "pairs": pairs}})

    def test_missing_pair_is_invited_and_accepted_on_the_other_side(self):
        result = self.run_close([["a", "b"]])
        self.assertTrue(result.success)
        self.assertEqual([c for c in self.calls], [("a", "invite", "b"), ("b", "accept", "a")])
        self.assertEqual(self.view[("a", "b")], "active")
        self.assertIn(("a", [{"peer_game_account_id": "b", "ok": True, "message": ""}]), self.saved)

    def test_invitation_already_sent_is_only_accepted(self):
        self.view.update({("a", "b"): "pending", ("b", "a"): "incoming", ("c", "a"): "pending", ("a", "c"): "incoming"})
        result = self.run_close([["a", "b"], ["a", "c"]])
        self.assertTrue(result.success)
        self.assertEqual(self.calls, [("b", "accept", "a"), ("a", "accept", "c")])

    def test_one_failed_pair_does_not_stop_the_others_and_keeps_its_reason(self):
        self.stuck.add(("a", "b"))
        result = self.run_close([["a", "b"], ["a", "c"]])
        self.assertFalse(result.success)
        self.assertEqual(result.data, {"closed": 1, "total": 2})
        self.assertEqual(self.view[("a", "c")], "active")
        outcomes = dict(self.saved)["a"]
        failed = next(o for o in outcomes if o["peer_game_account_id"] == "b")
        self.assertFalse(failed["ok"])
        self.assertIn("não apareceu", failed["message"])

    def test_active_pair_sends_nothing(self):
        self.view.update({("a", "b"): "active", ("b", "a"): "active"})
        self.assertTrue(self.run_close([["a", "b"]]).success)
        self.assertEqual(self.calls, [])
