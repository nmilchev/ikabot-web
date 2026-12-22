"""N-294 (issue #7): the Movimentos tab of the panel's account cards — every movement of the account, the city
markers, the attacker's link, and "Ler agora" without doubling a reading."""
import os
import time
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import Account, GameAccount, Node
from apps.game.models import AccountSnapshot
from apps.game.services import card_prefs
from apps.game.services.movements import account_movements
from apps.jobs.models import Job
from core.actions import ACTION_CATALOG

CITIES = [{"id": 1, "name": "Atenas", "x": 50, "y": 41, "tradegood": 1, "buildings": []},
          {"id": 2, "name": "Corinto", "x": 61, "y": 37, "tradegood": 4, "buildings": []},
          {"id": 3, "name": "Delfos", "x": 63, "y": 35, "tradegood": 2, "buildings": []}]


def _details(now):
    me, other = {"avatarName": "Jogador"}, {"avatarName": "Aliado"}
    return [
        {"event_id": "1", "mission": "transport", "mission_text": "Transportar (em curso)", "is_own": True, "event_time": now + 2280,
         "origin": {"name": "Atenas", "cityId": 1, **me}, "target": {"name": "Esparta", "cityId": 9, **other},
         "cargo": {"wood": 120000, "marble": 40000}, "fleet": {"transport": 32}, "troops": {}},
        {"event_id": "2", "mission": "transport", "mission_text": "Transportar (A carregar)", "is_own": True, "event_time": now + 540,
         "origin": {"name": "Atenas", "cityId": 1, **me}, "target": {"name": "Corinto", "cityId": 2, **me},
         "cargo": {"sulfur": 45000}, "fleet": {"transport": 3}, "troops": {}},
        {"event_id": "3", "mission": "transport", "mission_text": "Transportar (em curso)", "is_own": True, "is_returning": True,
         "event_time": now + 3900, "origin": {"name": "Delfos", "cityId": 3, **me}, "target": {"name": "Esparta", "cityId": 9, **other},
         "cargo": {}, "fleet": {"transport": 12}, "troops": {}},
        {"event_id": "4", "mission": "deployarmy", "mission_text": "Posicionar tropas (em curso)", "is_own": True, "event_time": now + 200,
         "origin": {"name": "Corinto", "cityId": 2, **me}, "target": {"name": "Delfos", "cityId": 3, **me},
         "cargo": {}, "fleet": {"transport": 2}, "troops": {"phalanx": 300, "swordsman": 150}},
        {"event_id": "5", "mission": "plunder", "mission_text": "Saquear", "is_hostile": True, "event_time": now + 1260,
         "origin": {"name": "Esparta Negra", "avatarName": "Kratos_BR", "cityId": 77}, "target": {"name": "Atenas", "cityId": 1, **me},
         "army_amount": 240, "fleet_amount": 40, "cargo": {}, "fleet": {}, "troops": {}},
        {"event_id": "6", "mission": "piracyRaid", "mission_text": "Assalto", "is_hostile": True, "event_time": now + 2900,
         "origin": {"name": "Fortaleza", "avatarName": ""}, "target": {"name": "Corinto", "cityId": 2, **me},
         "cargo": {}, "fleet": {}, "troops": {}},
        {"event_id": "7", "mission": "transport", "mission_text": "Transportar (em curso)", "is_own": True, "event_time": now - 60,
         "origin": {"name": "Atenas", "cityId": 1}, "target": {"name": "Delfos", "cityId": 3}, "cargo": {"wine": 5}, "fleet": {"transport": 1}},
    ]


class MovementsServiceTests(TestCase):
    def test_loading_raid_is_not_yet_sailing_home(self):
        from django.template.loader import render_to_string
        now = int(time.time())
        move = dict(event_id=7050829, mission="plunder", mission_key=7, is_own=True,
                    mission_text="Roubar (A carregar)", is_returning=True, event_time=now+1700,
                    origin={"cityId":98022}, target={"cityId":23966}, troops={"mortar":24})
        def row():
            return account_movements({"movement_details":[move]}, [98022])["military"][0]
        self.assertEqual(row()["state"], "Carregando")
        html = render_to_string("game/partials/movement_row.html", {"row": row()})
        self.assertIn("fim do carregamento", html)
        self.assertNotIn("Voltando", html)
        move.update(troops={}, army_amount=64, cargo={"wood":44837}, is_returning=False)
        self.assertEqual(row()["state"], "Carregando")
        move.update(is_returning=True)
        move.update(event_time=now-1)
        self.assertEqual(row()["state"], "Aguardando leitura")
        move.update(mission_text="Roubar (Voltar)", event_time=now+7900)
        self.assertEqual(row()["state"], "Voltando")

    def test_three_groups_and_what_each_city_sends_and_receives(self):
        now = int(time.time())
        moves = account_movements({"captured_at": now, "time_now": now, "movement_details": _details(now)}, [1, 2, 3])
        self.assertEqual([r["id"] for r in moves["hostile"]], ["5", "6"])
        self.assertEqual([r["id"] for r in moves["transports"]], ["2", "1", "3"])  # by arrival; the landed one is gone
        self.assertEqual([r["id"] for r in moves["military"]], ["4"])
        self.assertEqual((moves["attacks"], moves["pirates"]), (1, 1))
        self.assertEqual(moves["cargo_total"], 205000)
        self.assertEqual(moves["merchant_moving"], 32 + 3 + 12 + 2)
        self.assertEqual((moves["by_city"]["1"]["hostile"], moves["by_city"]["1"]["out"]), (1, 2))
        self.assertEqual(moves["by_city"]["2"]["in"], 1)                          # the sulfur on its way to Corinto
        self.assertEqual(moves["by_city"]["3"]["in"], 2)                          # the troops, and the ships coming back
        loading = moves["transports"][0]
        self.assertEqual((loading["state"], loading["tone"]), ("A carregar", "load"))
        self.assertEqual(moves["transports"][2]["state"], "Voltando")

    def test_the_games_clock_is_brought_to_ours(self):
        now = int(time.time())
        data = {"captured_at": now, "time_now": now + 30, "movement_details": [
            {"event_id": "1", "mission": "transport", "event_time": now + 630, "cargo": {"wood": 1}, "fleet": {"transport": 1}}]}
        self.assertEqual(account_movements(data)["transports"][0]["arrives_at"], now + 600)

    def test_no_reading_yet(self):
        moves = account_movements({})
        self.assertFalse(moves["has_reading"])
        self.assertEqual(moves["count"], 0)


class MovementsTabTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user("rodrigo", password="x", is_staff=True)
        self.client.force_login(self.user)
        self.node = Node.objects.create(name="agente", transport="https")
        self.account = Account.objects.create(node=self.node, label="Conta", email="c@example.com", password_enc="x")
        self.ga = GameAccount.objects.create(account=self.account, lobby_account_id=1, server_id="s78-br", server_language="br",
                                             server_number=78, name="Pantera")
        now = int(time.time())
        AccountSnapshot.objects.create(
            account=self.account, game_account=self.ga, cities=CITIES, military={},
            base_snapshot={"free_transporters": 122, "max_transporters": 171, "free_freighters": 7, "max_freighters": 10},
            movements={"captured_at": now - 240, "time_now": now - 240, "read_by": "alert", "movement_details": _details(now)})
        import json
        # the chain of a distribution: Distribuir Recursos (root) -> the send -> the follow-up that waits for the arrival
        self.root = Job.objects.create(account=self.account, game_account=self.ga, node=self.node, action_code=3, status="finished")
        Job.objects.create(account=self.account, game_account=self.ga, node=self.node, action_code=2, status="scheduled",
                           root_job_id=self.root.pk,
                           scheduled_for=timezone.now() + timezone.timedelta(hours=1), inputs_json=json.dumps({
                               "sent_resources": {"crystal": 21418}, "sent_at_ts": now - 600, "eta_total_seconds": 4200,
                               "to_city": "1", "to_city_name": "Atenas", "from_city": "3", "from_city_name": "Delfos"}))

    def test_city_arrow_for_raid_return_and_military_entry(self):
        now = int(time.time())
        trip = dict(event_id=7078967, mission_key=7, mission="plunder", mission_text="Roubar (Voltar)",
                    origin={"name":"Corinto","cityId":2}, target={"name":"Vilhena Up","cityId":95562},
                    is_own=True, is_returning=True, event_time=now+1200,
                    fleet={"transport": 173}, troops={"hoplite":30},
                    cargo={"wood":21566,"marble":644,"glass":61485,"sulfur":2527})
        AccountSnapshot.objects.filter(game_account=self.ga).update(movements={
            "time_now":now,"captured_at":now,"movement_details":[trip]})
        html = self.client.get("/game/").content.decode()
        for amount in ("21.566","644","61.485","2.527"):
            self.assertEqual(html.count("↑ "+amount+"<"),1)
        self.assertIn("Vilhena Up (saque)",html)
        self.assertIn("Voltando",html)

    def test_the_tab_shows_every_group_and_the_city_markers(self):
        html = self.client.get("/game/").content.decode()
        if os.environ.get("N294_PREVIEW"):          # a look at the real page with the real CSS (hub_v2/.tmp_n294/real.html)
            out = Path(__file__).resolve().parents[2] / ".tmp_n294" / "real.html"
            out.parent.mkdir(exist_ok=True)
            out.write_text(html.replace("x-data=\"{ tab: 'cities'", "x-data=\"{ tab: 'moves'"), encoding="utf-8")
        self.assertIn("Movimentos<span class=\"gm-tabn bad\">7</span>", html)      # 6 read + 1 sent by a job after the reading
        for text in ("Hostis", "Transportes", "Tropas e frotas", "Fortaleza pirata", "Kratos_BR", "A carregar", "Voltando",
                     "game/units/barco_mercante.png", "game/units/hoplita.png", "game/resources/icon_wood.png"):
            self.assertIn(text, html)
        self.assertIn("↑ 45.000", html)                                          # Corinto's sulfur cell: the cargo on its way
        self.assertIn("'from_name': 'Atenas (carregando)', 'amount': 45000", html)
        self.assertIn("SOB ATAQUE", html)                                        # the reading alone is enough
        self.assertIn(f"/game/movements/{self.ga.pk}/read-now/", html)
        self.assertIn("Enviado pelo job", html)                                   # sent after the reading: the job knows it
        # Rodrigo: the link opens the job the transport came from, not the follow-up waiting for the arrival
        self.assertIn(f'<a href="/jobs/{self.root.pk}/" class="gm-mv-tag job" title="Distribuir Recursos"><i class="bi bi-robot"></i>&nbsp;Enviado pelo job</a>', html)
        self.assertIn("[50:41]", html)                                            # Atenas' coordinates
        self.assertIn("Aliado", html)                                             # Esparta belongs to another player
        self.assertIn("5.000</b>/barco", html)                                    # 160.000 on 32 ships

    def test_the_attacker_opens_his_page_when_the_dump_has_him(self):
        from apps.worldintel.models import WorldDump, WorldDumpCity, WorldDumpIsland

        dump = WorldDump.objects.create(account=self.account, game_account=self.ga, captured_at=timezone.now())
        island = WorldDumpIsland.objects.create(dump=dump, island_id="5", x=1, y=1)
        WorldDumpCity.objects.create(dump=dump, island=island, game_city_id="77", owner_id="900", owner_name="Kratos_BR",
                                     name="Esparta Negra", type="city")
        html = self.client.get("/game/").content.decode()
        self.assertIn("/intel/players/detail/?dump=", html)
        self.assertIn("owner_id=900", html)
        self.assertIn("/intel/players/city/?city_id=77", html)

    def _read_now(self):
        return self.client.post(f"/game/movements/{self.ga.pk}/read-now/")

    def test_read_now_brings_the_alert_forward(self):
        alert = Job.objects.create(account=self.account, game_account=self.ga, node=self.node, action_code=701, status="scheduled",
                                   scheduled_for=timezone.now() + timezone.timedelta(minutes=15), inputs_json='{"interval_minutes": 20}')
        self.assertEqual(self._read_now().status_code, 204)
        alert.refresh_from_db()
        self.assertEqual((alert.status, alert.exit_code), ("cancelled", 97))
        now_job = Job.objects.get(game_account=self.ga, action_code=701, status="queued")
        self.assertEqual(now_job.source_job_id, alert.pk)

    def test_read_now_never_doubles_a_reading(self):
        Job.objects.create(account=self.account, game_account=self.ga, node=self.node, action_code=38, status="running")
        response = self._read_now()
        self.assertIn("em andamento", response["HX-Trigger"])
        self.assertEqual(Job.objects.filter(game_account=self.ga, action_code__in=(701, 38, 13)).count(), 1)

    def test_read_now_without_a_reader_makes_a_one_off_reading(self):
        self._read_now()
        self.assertTrue(Job.objects.filter(game_account=self.ga, action_code=13, status="queued").exists())


class ResourceCellTests(TestCase):
    def test_inbound_loot_stays_military_and_counts_once_for_home(self):
        from apps.game.services.movements import merge_routes, movement_routes
        now = int(time.time())
        raid = dict(event_id=7078967, mission="plunder", mission_text="Roubar (Voltar)",
                    origin={"name":"Acinonyx","cityId":98002},target={"name":"Vilhena Up","cityId":95562},
                    is_own=True,is_returning=True,event_time=now+1200,cargo={"wood":21566,"glass":61485})
        items = [raid,raid,dict(raid,event_id=2,is_own=False),dict(raid,event_id=3,is_returning=False),
                 dict(raid,event_id=4,mission_text="Roubar (A carregar)"),dict(raid,event_id=5,event_time=now-1),
                 dict(raid,event_id=6,is_hostile=True),dict(raid,event_id=7,origin={"cityId":777})]
        moves = account_movements({"movement_details":items},[98002])
        self.assertTrue(moves["military"])
        self.assertFalse(moves["transports"])
        routes = movement_routes(moves)
        self.assertEqual(set(routes),{"98002"})
        self.assertEqual([r["amount"] for r in routes["98002"]["wood"]],[21566])
        self.assertEqual(merge_routes(routes["98002"]["crystal"],[]),
                         [{"amount":61485,"arrival_ts":now+1200,"from_name":"Vilhena Up (saque)"}])

    def test_the_cell_gets_the_cargo_on_its_way_with_safe_names(self):
        from apps.game.services.movements import merge_routes, movement_routes

        now = int(time.time())
        moves = account_movements({"captured_at": now, "time_now": now, "movement_details": _details(now) + [
            {"event_id": "8", "mission": "transport", "mission_text": "Transportar (em curso)", "event_time": now + 99,
             "origin": {"name": 'Ro"ma<b>'}, "target": {"name": "Delfos", "cityId": 3}, "cargo": {"glass": 7}, "fleet": {"transport": 1}}]},
            [1, 2, 3])
        routes = movement_routes(moves)
        self.assertEqual(routes["2"]["sulfur"][0]["from_name"], "Atenas (carregando)")
        self.assertEqual(merge_routes(routes["3"]["crystal"], []),
                         [{"from_name": "Romab", "amount": 7, "arrival_ts": now + 99}])     # no quotes, no tags, only text and numbers

    def test_a_purchase_coming_back_counts_in_its_own_city(self):
        """Rodrigo: Ituiutaba <- Zen Fone1, Trocar(Comprar), 19.600 coming back, and no ↑ in Ituiutaba."""
        from apps.game.services.movements import movement_routes

        now = int(time.time())
        moves = account_movements({"captured_at": now, "time_now": now, "movement_details": [
            {"event_id": "9", "mission": "trade", "mission_text": "Trocar(Comprar) (de regresso)", "event_time": now + 2459,
             "is_own": True, "is_returning": True, "origin": {"name": "Ituiutaba", "cityId": 7},
             "target": {"name": "Zen Fone1", "avatarName": "Zena22", "cityId": 900}, "cargo": {"marble": 19600},
             "fleet": {"transport": 40}}]}, [7])
        self.assertEqual(movement_routes(moves)["7"]["marble"][0]["from_name"], "Zen Fone1")
        self.assertEqual(movement_routes(moves)["7"]["marble"][0]["amount"], 19600)


class SameTransportTests(TestCase):
    """Rodrigo saw Grand Beer -> Eita Bier Pub twice in the wine cell: once from the transport job, once from a reading
    that caught the ships still loading."""

    def _moves(self, mission_text, event_time, now):
        return account_movements({"captured_at": now, "time_now": now, "movement_details": [
            {"event_id": "1", "mission": "transport", "mission_text": mission_text, "event_time": event_time,
             "origin": {"name": "Grand Beer", "cityId": 5}, "target": {"name": "Eita Bier Pub", "cityId": 6},
             "cargo": {"wine": 10709}, "fleet": {"transport": 22}}]}, [5, 6])

    def test_a_load_seen_by_the_reading_gives_way_to_the_job_that_knows_the_arrival(self):
        from apps.game.services.movements import merge_routes, movement_routes

        now = int(time.time())
        job = [{"from_name": "Grand Beer", "amount": 10709, "arrival_ts": now + 4020}]
        for text, at in (("Transportar (A carregar)", now + 60), ("Transportar (A carregar)", now - 600)):
            reading = movement_routes(self._moves(text, at, now))["6"]["wine"]
            self.assertEqual(merge_routes(reading, job), job)
        sailing = movement_routes(self._moves("Transportar (em curso)", now + 3900, now))["6"]["wine"]
        self.assertEqual(merge_routes(sailing, job), [{"from_name": "Grand Beer", "amount": 10709, "arrival_ts": now + 3900}])

    def test_past_the_end_of_the_loading_the_ships_sailed_not_arrived(self):
        now = int(time.time())
        row = self._moves("Transportar (A carregar)", now - 600, now)["transports"][0]
        self.assertEqual((row["state"], row["sailed"], row["arrives_at"]), ("Zarpou", True, 0))
        self.assertEqual(self._moves("Transportar (em curso)", now - 600, now)["transports"], [])     # this one landed


class JobSendsTests(TestCase):
    """Rodrigo: ApoloVip showed two sends in Cidades and nothing in the tab — one left after the last reading, the other
    was read while loading."""

    def test_the_tab_has_what_the_jobs_sent_and_the_job_tells_when_a_loaded_one_lands(self):
        from apps.game.services.movements import add_job_sends

        now = int(time.time())
        moves = account_movements({"captured_at": now - 1020, "time_now": now - 1020, "movement_details": [
            {"event_id": "1", "mission": "transport", "mission_text": "Transportar (A carregar)", "event_time": now - 237,
             "origin": {"name": "Grand Beer", "cityId": 5}, "target": {"name": "Eita Bier Pub", "cityId": 6},
             "cargo": {"wine": 10709}, "fleet": {"transport": 22}}]}, [5, 6])
        add_job_sends(moves, [
            {"from_name": "Grand Beer", "to_city": "6", "to_name": "Eita Bier Pub", "cargo": {"wine": 10709}, "arrival_ts": now + 4020,
             "job_url": "/jobs/a/", "job_label": "Distribuir vinho"},
            {"from_name": "Eita Bier Pub", "to_city": "5", "to_name": "", "cargo": {"crystal": 21418}, "arrival_ts": now + 3000,
             "job_url": "/jobs/b/", "job_label": "Transportar"}],
            {"5": "Grand Beer", "6": "Eita Bier Pub"})
        rows = moves["transports"]
        self.assertEqual([(r["origin"]["name"], r["state"], r["arrives_at"]) for r in rows],
                         [("Eita Bier Pub", "Enviado pelo job", now + 3000), ("Grand Beer", "A caminho", now + 4020)])
        self.assertEqual(rows[0]["target"]["name"], "Grand Beer")
        # Rodrigo: a transport the bot sent stays marked as the job's, also after the reading sees it
        self.assertEqual([(r["job_url"], r["job_label"]) for r in rows], [("/jobs/b/", "Transportar"), ("/jobs/a/", "Distribuir vinho")])
        self.assertEqual((moves["count"], moves["cargo_total"]), (2, 10709 + 21418))


class MovementsActionTests(TestCase):
    def test_the_action_and_the_default_tab(self):
        action = ACTION_CATALOG[38]
        self.assertEqual((action["name"], action["recurring"], action["ready"]), ("Movimentos", True, True))
        self.assertEqual(card_prefs.clean_settings({"default_tab": "moves"})["default_tab"], "moves")
