"""N-351: the alliance page -- reads by the 703 job, actions by the 704 job in two stages, never by manual control."""
import json
import time
from types import SimpleNamespace

from django.urls import reverse

from apps.game.models import AccountSnapshot
from apps.jobs.models import Job
from apps.manual_control.models import ManualControlSession
from apps.manual_control.tests import _Base
from apps.proxy.models import AccountProxyReservation, ProxyProfile

URL = "/game/alianca/"
LINKS = ["embassy", "tabEmbassyMembers", "embassyHomeSecretaryMembers", "sendIKMessage", "interior", "embassyDissolve"]
CIRCULAR = {"hidden": {"action": "Messages", "function": "send", "msgType": "51", "allyId": "557"},
            "textareas": [{"name": "content", "value": ""}], "texts": [], "selects": [], "checks": [],
            "submits": [], "password": False}
DISSOLVE = {"hidden": {"action": "Alliance", "function": "dissolve"}, "textareas": [], "texts": [],
            "selects": [{"name": "reason", "options": [{"value": "1", "label": "Fim", "selected": False}]}],
            "checks": [], "submits": [{"name": "ok", "value": "Dispersar"}], "password": False}


class _AllianceBase(_Base):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)
        self.snapshot = AccountSnapshot.objects.create(account=self.account, game_account=self.ga, cities=[
            {"id": 7, "buildings": [{"building": "embassy", "position": 6, "level": 2}]}],
            base_snapshot={"alliance": {"tag": "[ABC]"}})
        proxy = ProxyProfile.objects.create(address="10.9.0.1", port=8001, active=True)
        AccountProxyReservation.objects.create(account=self.account, proxy_profile=proxy)

    def _embassy(self, links=LINKS, **extra):
        base = dict(AccountSnapshot.objects.get(pk=self.snapshot.pk).base_snapshot)
        base["embassy"] = {"tag": "ABC", "name": "Demo", "id": "557", "links": links, "facts": [["Membros", "2"]],
                           "checked": "2026-12-17T10:00:00+00:00", **extra}
        AccountSnapshot.objects.filter(pk=self.snapshot.pk).update(base_snapshot=base)

    def _form(self, key, form, *, at=None, stage="read"):
        base = dict(AccountSnapshot.objects.get(pk=self.snapshot.pk).base_snapshot)
        base.setdefault("alliance_forms", {})[key] = {"tag": "ABC", "stage": stage, "version": "v1", "form": form,
                                                      "at": int(at if at is not None else time.time())}
        AccountSnapshot.objects.filter(pk=self.snapshot.pk).update(base_snapshot=base)

    def _post(self, **data):
        return self.client.post(URL, {"account": str(self.ga.pk), **data})

    def _no_manual_control(self):
        self.assertFalse(ManualControlSession.objects.exists())
        self.assertFalse(self.agent.sent)

class AllianceTests(_AllianceBase):
    def test_read_now_creates_the_sync_job_on_demand_and_asks_it_to_read(self):
        page = self.client.get(URL)
        self.assertContains(page, "Ler agora")
        self.assertNotContains(page, "controle manual")
        self._post(op="read_now")
        job = Job.objects.get(action_code=703, game_account=self.ga)
        inputs = json.loads(job.inputs_json)
        self.assertEqual((inputs["alliance_tag"], inputs["members"], inputs["summary"]), ("ABC", "manual", "manual"))
        request = AccountSnapshot.objects.get(pk=self.snapshot.pk).base_snapshot["embassy"]["request"]
        self.assertIn("summary", request["sections"])
        self.assertContains(self._post(op="read_now"), "Já existe uma leitura")
        self._no_manual_control()

    def test_the_job_form_check_button_asks_a_read_too(self):
        response = self._post(op="read_now", reply="short")
        self.assertContains(response, "Leitura pedida ao agente")
        self.assertTrue(Job.objects.filter(action_code=703, game_account=self.ga).exists())
        self._no_manual_control()

    def test_actions_tab_lists_only_what_the_embassy_grants(self):
        self._embassy(links=["embassy", "sendIKMessage"])
        page = self.client.get(URL, {"account": str(self.ga.pk), "tab": "manage"}).content.decode()
        self.assertIn("Mensagem circular", page)
        self.assertNotIn("Dispersar aliança", page)
        self.assertNotIn("Página interna", page)

    def test_reading_a_screen_is_a_704_job_one_at_a_time(self):
        self._embassy()
        self._post(op="form_read", key="sendIKMessage")
        job = Job.objects.get(action_code=704, game_account=self.ga)
        self.assertEqual({k: json.loads(job.inputs_json)[k] for k in ("key", "stage", "alliance_tag")},
                         {"key": "sendIKMessage", "stage": "read", "alliance_tag": "ABC"})
        self.assertContains(self._post(op="form_read", key="interior"), "Já existe uma ação na aliança")
        self.assertContains(self._post(op="form_read", key="embassyCommitAlliance"), "não tem esta permissão")
        self.assertEqual(Job.objects.filter(action_code=704).count(), 1)
        self._no_manual_control()

    def test_the_circular_is_sent_by_job_with_the_version_read(self):
        self._embassy()
        self._form("sendIKMessage", CIRCULAR)
        page = self.client.get(URL, {"account": str(self.ga.pk), "tab": "manage", "form": "sendIKMessage"})
        self.assertContains(page, "Enviar circular")
        self.assertContains(self._post(op="form_send", key="sendIKMessage", version="v1", content="Oi"), "Confirme")
        self.assertContains(self._post(op="form_send", key="sendIKMessage", version="old", content="Oi", confirm="yes"),
                            "Confirme")
        self._post(op="form_send", key="sendIKMessage", version="v1", content="Olá, aliança", confirm="yes")
        inputs = json.loads(Job.objects.get(action_code=704).inputs_json)
        self.assertEqual((inputs["stage"], inputs["version"], inputs["content"]), ("send", "v1", "Olá, aliança"))
        self._no_manual_control()

    def test_an_old_reading_must_be_read_again(self):
        self._embassy()
        self._form("sendIKMessage", CIRCULAR, at=time.time() - 3600)
        self.assertContains(self._post(op="form_send", key="sendIKMessage", version="v1", content="x", confirm="yes"),
                            "Leia a tela de novo")
        self.assertFalse(Job.objects.filter(action_code=704).exists())

    def test_dispersing_needs_the_tag_typed_and_a_game_choice(self):
        self._embassy()
        self._form("embassyDissolve", DISSOLVE)
        page = self.client.get(URL, {"account": str(self.ga.pk), "tab": "manage", "form": "embassyDissolve"})
        self.assertContains(page, "Digite <b>[ABC]</b>")
        self.assertContains(page, "Sem volta")
        base = {"op": "form_send", "key": "embassyDissolve", "version": "v1", "confirm": "yes", "choice_reason": "1"}
        self.assertContains(self._post(**{**base, "confirm_tag": "XYZ"}), "Digite a tag [ABC]")
        self.assertContains(self._post(**{**base, "confirm_tag": "[ABC]", "choice_reason": "9"}), "Escolha uma das opções")
        self.assertFalse(Job.objects.filter(action_code=704).exists())
        self._post(**{**base, "confirm_tag": "[ABC]"})
        inputs = json.loads(Job.objects.get(action_code=704).inputs_json)
        self.assertEqual((inputs["confirm_tag"], inputs["choices"]), ("ABC", {"reason": "1"}))
        self._no_manual_control()

    def test_the_agent_keeps_each_screen_and_only_its_own_node_sees_them(self):
        from apps.game.api.agent import CurrentSnapshotView, PatchSnapshotBaseView

        def patch(node, forms):
            req = SimpleNamespace(_request=SimpleNamespace(agent_node_id=node), query_params={},
                                  data={"game_account_id": str(self.ga.pk), "patch": {"alliance_forms": forms}})
            return PatchSnapshotBaseView().patch(req).status_code

        self.assertEqual(patch("other", {"interior": {"stage": "read"}}), 403)
        self.assertEqual(patch(str(self.node.pk), {"interior": {"stage": "read"}}), 200)
        self.assertEqual(patch(str(self.node.pk), {"sendIKMessage": {"stage": "sent"}}), 200)
        forms = AccountSnapshot.objects.get(pk=self.snapshot.pk).base_snapshot["alliance_forms"]
        self.assertEqual(sorted(forms), ["interior", "sendIKMessage"])
        req = SimpleNamespace(_request=SimpleNamespace(agent_node_id="other"), query_params={"game_account_id": str(self.ga.pk)})
        self.assertNotIn("alliance_forms", CurrentSnapshotView().get(req).data["base_snapshot"])

    def test_sync_job_form_and_section_update(self):
        url, submit = reverse("jobs:job-form"), reverse("jobs:job-submit")
        args = {"ga": str(self.ga.pk), "action": "703"}
        first = self.client.get(url, args)
        self.assertContains(first, "Embaixada ainda não lida")
        self.assertContains(first, 'data-section="applications"')  # not read yet: everything is offered
        self.assertNotContains(first, "pausa a automação")
        self._embassy()
        response = self.client.get(url, args)
        self.assertContains(response, 'data-section="members"')
        self.assertNotContains(response, 'data-section="applications"')
        body = {"game_account": str(self.ga.pk), "action_code": 703, "summary": "24",
                "members": "custom", "members_minutes": "55", "resources": "4"}
        self.client.post(submit, {**body, "applications": "4"})
        self.assertFalse(Job.objects.filter(action_code=703).exists())
        self.client.post(submit, body)
        jobs = Job.objects.filter(action_code=703, game_account=self.ga)
        self.assertEqual(jobs.count(), 1)
        self.client.post(submit, {**body, "dup_decision": "all"})
        self.assertEqual(jobs.count(), 1)
        self.assertEqual(json.loads(jobs.get().inputs_json)["members_minutes"], 55)
        self.assertContains(self.client.post(URL + "?tab=members", {"account": self.ga.pk, "section": "members"}),
                            "Atualização solicitada")
        self._no_manual_control()

    def test_stock_filter_and_isolation(self):
        self._embassy(sections={
            "resources": {"at": 12345678, "rows": [{"id": str(i), "values": [i] * 6} for i in range(1, 31)]},
            "members": {"at": 12345678, "rows": [{"id": str(i), "name": "Nick" + str(i),
                                                  "status": "online" if i == 1 else ""} for i in range(1, 31)]}})
        args = {"account": self.ga.pk, "tab": "resources", "sort": "0"}
        response = self.client.get(URL, args)
        self.assertContains(response, "Nick30")
        self.assertContains(response, "Total (30)")
        self.assertContains(response, "465")
        self.assertContains(self.client.get(URL, {**args, "online": "1"}), "Total (1)")

    def test_new_alliance_drops_old_permissions(self):
        from apps.game.alliance_sync import current
        old = {"tag": "ABC", "checked": "2026-12-16", "links": ["embassyGeneralTroops"]}
        self.assertFalse(current({"embassy": old, "alliance": {"tag": "XYZ", "updated_at": "2026-12-17"}}))


class AllianceFirstReadingTests(_AllianceBase):
    def test_the_first_sync_can_be_created_before_the_embassy_is_read(self):
        AccountSnapshot.objects.filter(pk=self.snapshot.pk).update(base_snapshot={})
        body = {"game_account": str(self.ga.pk), "action_code": 703, "summary": "24", "applications": "4"}
        self.client.post(reverse("jobs:job-submit"), body)
        inputs = json.loads(Job.objects.get(action_code=703).inputs_json)
        self.assertEqual((inputs.get("alliance_tag", ""), inputs["applications"]), ("", "4"))

    def test_read_now_without_the_alliance_known_still_asks_the_agent(self):
        AccountSnapshot.objects.filter(pk=self.snapshot.pk).update(base_snapshot={})
        self.assertContains(self._post(op="read_now"), "Leitura pedida ao agente")
        request = AccountSnapshot.objects.get(pk=self.snapshot.pk).base_snapshot["embassy"]["request"]
        self.assertIn("members", request["sections"])

    def test_creating_the_sync_after_a_reading_updates_the_same_job(self):
        self._post(op="read_now")
        job = Job.objects.get(action_code=703)
        body = {"game_account": str(self.ga.pk), "action_code": 703, "summary": "24", "members": "4"}
        self.client.post(reverse("jobs:job-submit"), body)
        self.assertEqual(Job.objects.filter(action_code=703).count(), 1)
        job.refresh_from_db()
        self.assertEqual(json.loads(job.inputs_json)["members"], "4")
