"""N-351: the alliance page -- reads by the 703 job, actions by the 704 job after confirmation, never by manual control."""
import json
from types import SimpleNamespace

from django.urls import reverse

from apps.game.models import AccountSnapshot
from apps.jobs.models import Job
from apps.manual_control.models import ManualControlSession
from apps.manual_control.tests import _Base
from apps.proxy.models import AccountProxyReservation, ProxyProfile

URL = "/game/alianca/"
LINKS = ["embassy", "tabEmbassyMembers", "embassyHomeSecretaryMembers", "sendIKMessage", "interior", "embassyCharges",
         "embassyCommitAlliance", "embassyEditRanks"]
MEMBERS = [{"id": "1", "name": "Eu", "rank": "Líder", "status": "online", "own": True, "can_assign": False, "cities": []},
           {"id": "2", "name": "Outro", "rank": "Membro", "status": "", "can_assign": True, "cities": []}]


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

    def _post(self, **data):
        return self.client.post(URL, {"account": str(self.ga.pk), **data})

    def _no_manual_control(self):
        self.assertFalse(ManualControlSession.objects.exists())
        self.assertFalse(self.agent.sent)

class AllianceTests(_AllianceBase):
    def _post(self, **data):
        return self.client.post(URL, {"account": str(self.ga.pk), **data}, follow=True)

    def _jobs(self, code=704):
        return Job.objects.filter(action_code=code, game_account=self.ga)

    def test_page_shows_the_characters_and_only_the_tabs_the_embassy_grants(self):
        self._embassy(links=["embassy", "tabEmbassyMembers"], sections={"members": {"at": 1, "rows": MEMBERS}})
        page = self.client.get(URL).content.decode()
        self.assertIn("Alianças", page)
        self.assertIn("[ABC] Demo", page)
        self.assertIn('role="tab" @click="go(\'members\')"', page)
        self.assertNotIn("go('manage')", page)
        self.assertNotIn("Mensagem circular</button>", page)
        self.assertNotIn("controle manual", page)

    def test_read_now_creates_the_sync_job_on_demand_and_asks_it_to_read(self):
        self.assertContains(self._post(op="read_now"), "Leitura pedida ao agente")
        inputs = json.loads(self._jobs(703).get().inputs_json)
        self.assertEqual((inputs["alliance_tag"], inputs["members"], inputs["summary"]), ("ABC", "manual", "manual"))
        request = AccountSnapshot.objects.get(pk=self.snapshot.pk).base_snapshot["embassy"]["request"]
        self.assertIn("summary", request["sections"])
        self.assertContains(self._post(op="read_now"), "Já existe uma leitura")
        self._no_manual_control()

    def test_the_circular_is_one_704_job_after_the_confirmation(self):
        self._embassy(sections={"members": {"at": 1, "rows": MEMBERS}})
        self.assertContains(self._post(op="act", key="circular", content="Oi"), "Confirme antes de enviar")
        self.assertFalse(self._jobs().exists())
        self._post(op="act", key="circular", content="Olá, aliança", confirm="yes")
        inputs = json.loads(self._jobs().get().inputs_json)
        self.assertEqual((inputs["key"], inputs["content"], inputs["alliance_tag"]), ("circular", "Olá, aliança", "ABC"))
        self.assertNotIn("stage", inputs)
        self.assertContains(self._post(op="act", key="interior", text="x", confirm="yes"), "Já existe uma ação")
        self.assertEqual(self._jobs().count(), 1)
        self._no_manual_control()

    def test_results_from_the_agent_show_with_or_without_an_error(self):
        self._embassy(sections={"members": {"at": 1, "rows": MEMBERS}})
        base = dict(AccountSnapshot.objects.get(pk=self.snapshot.pk).base_snapshot)
        base["alliance_forms"] = {"circular": {"tag": "ABC", "stage": "sent", "ok": True, "result": "Circular enviada à aliança.", "at": 1},
                                  "interior": {"tag": "ABC", "stage": "error", "ok": False, "error": "Nada foi enviado.", "at": 1}}
        AccountSnapshot.objects.filter(pk=self.snapshot.pk).update(base_snapshot=base)
        page = self.client.get(URL, {"account": str(self.ga.pk)})
        self.assertContains(page, "Circular enviada à aliança.")
        self.assertContains(page, "Nada foi enviado.")

    def test_alliance_data_follows_the_games_rules(self):
        self._embassy(links=LINKS + ["embassyEditAlly"], sections={"members": {"at": 1, "rows": MEMBERS}})
        base = {"op": "act", "key": "ally", "confirm": "yes", "tag": "ABC"}
        self.assertContains(self._post(**base, name="Nome Muito Comprido Demais"), "Nome de 3 a 15")
        self.assertContains(self._post(**base, name="Demo", shortdesc="Aliança de testes!"), "letras sem acento")
        self.assertFalse(self._jobs().exists())
        self._post(**base, name="Demo", shortdesc="Alianca de testes")
        self.assertEqual(json.loads(self._jobs().get().inputs_json)["shortdesc"], "Alianca de testes")

    def test_the_editor_placeholder_is_not_a_page(self):
        self._embassy(sections={"pages": {"at": 1, "rows": [{"type": "interior", "source": "...", "homepage": "..."}]}})
        page = self.client.get(URL, {"account": str(self.ga.pk), "tab": "pages"}).content.decode()
        data = json.loads(page.split('id="ally-pages" type="application/json">')[1].split("</script>")[0])
        self.assertEqual(data["interior"], {"source": "", "homepage": ""})

    def test_a_new_rank_is_a_704_job_with_the_games_options(self):
        self._embassy(sections={"members": {"at": 1, "rows": MEMBERS},
                                "ranks": {"at": 1, "rows": [{"id": "0", "name": "Membro", "permissions": ["opMail"]}]}})
        page = self.client.get(URL, {"account": str(self.ga.pk), "tab": "offices"})
        self.assertContains(page, "Criar estatuto")
        self.assertContains(page, "Mensagem para a aliança")
        base = {"op": "act", "key": "addrank", "confirm": "yes"}
        self.assertContains(self._post(**base, rank_name="membro"), "nome novo")
        self.assertContains(self._post(**base, rank_name="X", permissions="opDissolve"), "Permissão desconhecida")
        self.assertFalse(self._jobs().exists())
        self._post(**base, rank_name="Conselho", mode="special", permissions=["opMail", "opStatus"], forum="2")
        inputs = json.loads(self._jobs().get().inputs_json)
        self.assertEqual({k: inputs[k] for k in ("rank_name", "special", "permissions", "forum")},
                         {"rank_name": "Conselho", "special": True, "permissions": ["opMail", "opStatus"], "forum": "2"})

    def test_actions_need_the_permission_the_game_gives(self):
        self._embassy(links=["embassy", "tabEmbassyMembers"], sections={"members": {"at": 1, "rows": MEMBERS}})
        for key in ("circular", "interior", "offices", "ally", "leader"):
            self.assertContains(self._post(op="act", key=key, confirm="yes"), "não tem esta permissão")
        self.assertFalse(self._jobs().exists())

    def test_offices_rank_and_leader_only_with_members_of_the_alliance(self):
        self._embassy(sections={"members": {"at": 1, "rows": MEMBERS}})
        bad = {"op": "act", "key": "offices", "confirm": "yes", "diplomat": "9", "general": "2", "homeSecretary": "1"}
        self.assertContains(self._post(**bad), "Escolha um membro")
        self.assertContains(self._post(op="act", key="leader", leader="2", confirm_tag="XYZ", confirm="yes"),
                            "Digite a tag [ABC]")
        self.assertContains(self._post(op="act", key="leader", leader="1", confirm_tag="ABC", confirm="yes"),
                            "novo líder")
        self.assertFalse(self._jobs().exists())
        self._post(op="act", key="leader", leader="2", confirm_tag="[ABC]", confirm="yes")
        inputs = json.loads(self._jobs().get().inputs_json)
        self.assertEqual((inputs["leader"], inputs["confirm_tag"]), ("2", "ABC"))

    def test_pages_are_shown_from_bbcode_without_running_anything(self):
        self._embassy(sections={"pages": {"at": 1, "rows": [
            {"type": "view", "text": ""},
            {"type": "interior", "source": "[b]Oi[/b] <script>x</script> [url=javascript:alert(1)]a[/url]", "homepage": ""}]}})
        page = self.client.get(URL, {"account": str(self.ga.pk), "tab": "pages"}).content.decode()
        self.assertIn("<strong>Oi</strong>", page)
        self.assertIn("&lt;script&gt;x&lt;/script&gt;", page)
        self.assertNotIn('href="javascript', page)

    def test_page_bbcode_as_the_game_writes_it(self):
        from apps.game.bbcode import render
        html = render("[color='#990000']Regras[/color] [align='center']x[/align] [img_gold] [img_research] "
                      "[img]https://gf2.geo.gfsrv.net/a.png[/img] [img]https://outro.example/b.png[/img] [url='https://a.b']l[/url]")
        self.assertIn('<span style="color:#990000">Regras</span>', html)
        self.assertIn('<div style="text-align:center">x</div>', html)
        self.assertIn("icon_gold.png", html)
        self.assertIn("[pesquisa]", html)
        self.assertNotIn("<img src=\"https://", html)          # the game shows [img] as its address
        self.assertIn("https://gf2.geo.gfsrv.net/a.png", html)
        self.assertIn('href="https://a.b"', html)

    def test_a_member_page_in_html_is_shown_clean(self):
        self._embassy(links=["embassy", "tabEmbassyAllyPage"], sections={"pages": {"at": 1, "rows": [
            {"type": "view", "text": "x", "html": '<div style="background-color:#14110A;background:url(javascript:x)" onclick="x">'
             '<table border="1"><tr><td><span style="color:#D4AF37;"><b>DIRETORIA</b></span></td></tr></table>'
             '<script>alert(1)</script><img src="//gf1.geo.gfsrv.net/a.png" onerror="x"><a href="javascript:y">l</a></div>'}]}})
        page = self.client.get(URL, {"account": str(self.ga.pk), "tab": "pages"}).content.decode()
        self.assertIn('<div style="background-color:#14110A">', page)
        self.assertIn('<span style="color:#D4AF37"><b>DIRETORIA</b></span>', page)
        self.assertIn('src="https://gf1.geo.gfsrv.net/a.png"', page)
        start = page.index('<div style="background-color:#14110A">')
        shown = page[start:page.index("</div>", page.index(">l</a>", start))]
        for bad in ("alert(1)", "onclick", "onerror", "javascript:", "<script"):
            self.assertNotIn(bad, shown)

    def test_a_plain_member_sees_the_public_external_page(self):
        self._embassy(links=["embassy", "tabEmbassyAllyPage"], sections={"pages": {"at": 1, "rows": [
            {"type": "view", "text": "interna", "html": "<b>INTERNA</b>"},
            {"type": "public", "text": "externa", "html": '<b>EXTERNA</b><img src="https://counter.example/x.php">'}]}})
        page = self.client.get(URL, {"account": str(self.ga.pk), "tab": "pages"}).content.decode()
        self.assertIn("<b>EXTERNA</b>", page)
        self.assertIn("Página externa</button>", page)
        self.assertNotIn('src="https://counter.example', page)          # third-party images do not load

    def test_hidden_cities_come_from_the_world_map_and_the_own_row_by_name(self):
        from django.utils import timezone
        from apps.worldintel.models import WorldDump, WorldDumpCity, WorldDumpIsland
        rows = [{"id": "1", "name": self.ga.name, "rank": "Membro", "cities": []},
                {"id": "2", "name": "Outro", "rank": "Líder", "cities": []}]
        self._embassy(links=["embassy", "tabEmbassyMembers"], sections={"members": {"at": 1, "rows": rows}})
        dump = WorldDump.objects.create(account=self.account, game_account=self.ga, captured_at=timezone.now())
        island = WorldDumpIsland.objects.create(dump=dump, island_id="55", name="Ilha", x=12, y=34)
        WorldDumpCity.objects.create(dump=dump, island=island, position=3, game_city_id="900", name="Polis", owner_id="2")
        page = self.client.get(URL, {"account": str(self.ga.pk), "tab": "members"}).content.decode()
        self.assertIn("Cidades do mapa de", page)
        data = json.loads(page.split('id="ally-members" type="application/json">')[1].split("</script>")[0])
        other = next(m for m in data if m["id"] == "2")
        self.assertEqual((other["city_count"], other["cities"][0]["coords"], other["cities"][0]["name"]), (1, "12:34", "Polis"))
        self.assertTrue(next(m for m in data if m["id"] == "1")["own"])

    def test_the_agent_keeps_each_result_and_only_its_own_node_sees_them(self):
        from apps.game.api.agent import CurrentSnapshotView, PatchSnapshotBaseView

        def patch(node, forms):
            req = SimpleNamespace(_request=SimpleNamespace(agent_node_id=node), query_params={},
                                  data={"game_account_id": str(self.ga.pk), "patch": {"alliance_forms": forms}})
            return PatchSnapshotBaseView().patch(req).status_code

        self.assertEqual(patch("other", {"interior": {"stage": "sent"}}), 403)
        self.assertEqual(patch(str(self.node.pk), {"interior": {"stage": "sent"}}), 200)
        self.assertEqual(patch(str(self.node.pk), {"circular": {"stage": "sent"}}), 200)
        forms = AccountSnapshot.objects.get(pk=self.snapshot.pk).base_snapshot["alliance_forms"]
        self.assertEqual(sorted(forms), ["circular", "interior"])
        req = SimpleNamespace(_request=SimpleNamespace(agent_node_id="other"), query_params={"game_account_id": str(self.ga.pk)})
        self.assertNotIn("alliance_forms", CurrentSnapshotView().get(req).data["base_snapshot"])

    def test_sync_job_form(self):
        url, submit = reverse("jobs:job-form"), reverse("jobs:job-submit")
        args = {"ga": str(self.ga.pk), "action": "703"}
        first = self.client.get(url, args)
        self.assertContains(first, "Embaixada ainda não lida")
        self.assertContains(first, 'data-section="applications"')  # not read yet: everything is offered
        self._embassy()
        response = self.client.get(url, args)
        self.assertContains(response, 'data-section="members"')
        self.assertContains(response, 'data-section="offices"')
        self.assertNotContains(response, 'data-section="applications"')
        body = {"game_account": str(self.ga.pk), "action_code": 703, "summary": "24",
                "members": "custom", "members_minutes": "55", "resources": "4"}
        self.client.post(submit, {**body, "applications": "4"})
        self.assertFalse(self._jobs(703).exists())
        self.client.post(submit, body)
        self.assertEqual(self._jobs(703).count(), 1)
        self.assertEqual(json.loads(self._jobs(703).get().inputs_json)["members_minutes"], 55)
        self._no_manual_control()

    def test_members_and_their_resources_go_to_the_page(self):
        self._embassy(sections={
            "resources": {"at": 1, "rows": [{"id": str(i), "values": [i] * 6} for i in range(1, 31)]},
            "members": {"at": 1, "rows": [{"id": str(i), "name": "Nick" + str(i), "status": "online" if i == 1 else "",
                                           "cities": []} for i in range(1, 31)]}})
        page = self.client.get(URL, {"account": str(self.ga.pk), "tab": "members"}).content.decode()
        data = json.loads(page.split('id="ally-members" type="application/json">')[1].split("</script>")[0])
        self.assertEqual(len(data), 30)
        self.assertEqual(next(m for m in data if m["name"] == "Nick30")["values"], [30] * 6)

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
        self.assertContains(self.client.post(URL, {"account": str(self.ga.pk), "op": "read_now"}, follow=True),
                            "Leitura pedida ao agente")
        request = AccountSnapshot.objects.get(pk=self.snapshot.pk).base_snapshot["embassy"]["request"]
        self.assertIn("members", request["sections"])

    def test_sections_newer_than_the_job_are_read_on_demand(self):
        self._post(op="read_now")
        job = Job.objects.get(action_code=703)
        inputs = json.loads(job.inputs_json)
        del inputs["pages"], inputs["offices"]
        Job.objects.filter(pk=job.pk).update(inputs_json=json.dumps(inputs))
        base = dict(AccountSnapshot.objects.get(pk=self.snapshot.pk).base_snapshot)
        base["embassy"].pop("request")
        AccountSnapshot.objects.filter(pk=self.snapshot.pk).update(base_snapshot=base)
        self._post(op="read_now")
        job.refresh_from_db()
        self.assertEqual((json.loads(job.inputs_json)["pages"], json.loads(job.inputs_json)["offices"]), ("manual", "manual"))
        request = AccountSnapshot.objects.get(pk=self.snapshot.pk).base_snapshot["embassy"]["request"]
        self.assertTrue({"pages", "offices"} <= set(request["sections"]))

    def test_creating_the_sync_after_a_reading_updates_the_same_job(self):
        self._post(op="read_now")
        job = Job.objects.get(action_code=703)
        body = {"game_account": str(self.ga.pk), "action_code": 703, "summary": "24", "members": "4"}
        self.client.post(reverse("jobs:job-submit"), body)
        self.assertEqual(Job.objects.filter(action_code=703).count(), 1)
        job.refresh_from_db()
        self.assertEqual(json.loads(job.inputs_json)["members"], "4")
