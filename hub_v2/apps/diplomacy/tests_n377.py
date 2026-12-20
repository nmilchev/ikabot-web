"""N-377: may this character deal with that player now? (19/12: DEUSA refused while Greed had spies inside)."""
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import Account, GameAccount, Node
from apps.diplomacy import interactions
from apps.diplomacy.models import IPSharingSnapshot, PlayerInteraction
from apps.espionage.models import SafehouseReading
from apps.game.models import AccountSnapshot
from apps.orgs import scope
from apps.orgs.services import default_organization
from apps.worldintel.models import WorldDump, WorldDumpCity, WorldDumpIsland

TARGET = "110911"   # UmSeteUm, cities 96080 and 96083


class InteractionTests(TestCase):
    def setUp(self):
        self.org = default_organization()
        self.token = scope.activate(self.org)
        self.node = Node.objects.create(name="n377", transport="https", agent_version="0.6.38", agent_last_seen_at=timezone.now())
        self.key = self.node.new_agent_token
        self.account = Account.objects.create(node=self.node, label="Lobby", email="t@example.com")
        self.deusa = self.character("DEUSA GUERREIRA", 111131)
        self.greed = self.character("Greed", 111134)
        self.guepardo = self.character("Guepardo", 111132)
        self.carcereiro = self.character("Carcereiro", 111140)
        group = [self.deusa, self.greed, self.guepardo]
        for ga in group:
            IPSharingSnapshot.objects.create(game_account=ga, checked_at=timezone.now(), source_node_id=self.node.pk,
                                             peers=[{"name": o.name, "player_id": str(o.lobby_account_id), "state": "active"}
                                                    for o in group if o != ga])
        dump = WorldDump.objects.create(account=self.account, game_account=self.deusa, status="complete", captured_at=timezone.now())
        isle = WorldDumpIsland.objects.create(dump=dump, island_id="4494", x=86, y=88, resource_type=1, city_count=3)
        for pos, (cid, owner, name) in enumerate([("96080", TARGET, "UmSeteUm"), ("96083", TARGET, "UmSeteUm"),
                                                  ("70000", "111134", "Greed")]):
            WorldDumpCity.objects.create(dump=dump, island=isle, position=pos, game_city_id=cid, type="city",
                                         owner_id=owner, owner_name=name)

    def tearDown(self):
        scope.deactivate(self.token)

    def character(self, name, identifier):
        return GameAccount.objects.create(account=self.account, name=name, lobby_account_id=identifier,
                                          server_id="s78-br", server_language="br", server_number=78)

    def spies(self, ga, city, *, waiting=True, read_at=None, count=3):
        SafehouseReading.objects.update_or_create(game_account=ga, city_id="1", defaults={
            "city_name": "Casa", "read_at": read_at or timezone.now(),
            "groups": [{"owner": "UmSeteUm", "target_city_id": city, "count_in_use": count, "is_waiting": waiting}] if count else []})

    def test_spies_of_a_partner_inside_any_city_of_the_player_hold_it(self):
        self.assertTrue(interactions.check(self.deusa, city="96080").ok)
        self.spies(self.greed, "96083")                       # seen by the game, never recorded by a job

        verdict = interactions.check(self.deusa, city="96080")   # another city of the same player

        self.assertEqual((verdict.ok, verdict.code, verdict.by, verdict.player_id), (False, "partner_busy", "Greed", TARGET))
        self.assertTrue(interactions.check(self.greed, city="96080").ok)       # the same character goes on
        self.assertTrue(interactions.check(self.carcereiro, city="96080").ok)  # outside the group: free

    def test_spies_on_the_way_without_city_id_hold_the_player_by_name(self):
        # 20/12: the hideout lists spies on the way or coming back with the player's name only
        SafehouseReading.objects.create(game_account=self.greed, city_id="2", city_name="Casa", read_at=timezone.now(),
                                        groups=[{"owner": "umseteum", "target_city_id": "", "city_name": "X",
                                                 "count_in_use": 4, "is_travelling": True}])
        verdict = interactions.check(self.deusa, city="96080")
        self.assertEqual((verdict.ok, verdict.by), (False, "Greed"))

    def test_a_reading_older_than_a_day_proves_nothing(self):
        self.spies(self.greed, "96083", read_at=timezone.now() - timedelta(hours=25))
        self.assertTrue(interactions.check(self.deusa, city="96080").ok)

    def test_a_recorded_movement_holds_until_a_fresh_reading_shows_nothing(self):
        sent = timezone.now() - timedelta(minutes=10)
        interactions.start(self.greed, "spy", city_id="96083", at=sent)
        self.assertFalse(interactions.check(self.deusa, player=TARGET).ok)

        self.spies(self.greed, "96083", waiting=False, read_at=sent + timedelta(minutes=5))   # coming back
        AccountSnapshot.objects.create(game_account=self.greed, account=self.account,
                                       movements={"captured_at": int(timezone.now().timestamp()), "movement_details": []})
        self.assertEqual(interactions.reconcile(self.greed), 0)
        self.assertFalse(interactions.check(self.deusa, player=TARGET).ok)

        self.spies(self.greed, "", count=0)                   # the hideout shows nothing any more
        self.assertEqual(interactions.reconcile(self.greed), 1)
        self.assertTrue(interactions.check(self.deusa, player=TARGET).ok)

    def test_a_reading_older_than_the_movement_proves_nothing(self):
        interactions.start(self.greed, "attack", city_id="96083")
        AccountSnapshot.objects.create(game_account=self.greed, account=self.account,
                                       movements={"captured_at": int((timezone.now() - timedelta(minutes=5)).timestamp()),
                                                  "movement_details": []})
        self.assertEqual(interactions.reconcile(self.greed), 0)

    def test_a_partner_fleet_on_its_way_holds_the_player_until_it_lands(self):
        lands = timezone.now() + timedelta(minutes=40)
        AccountSnapshot.objects.create(game_account=self.guepardo, account=self.account, movements={
            "captured_at": int(timezone.now().timestamp()),
            "movement_details": [{"is_own": True, "event_time": int(lands.timestamp()),
                                  "origin": {"cityId": "555"}, "target": {"cityId": "96080", "avatarName": "UmSeteUm"}}]})
        verdict = interactions.check(self.deusa, city="96083")
        self.assertEqual((verdict.code, verdict.by), ("partner_busy", "Guepardo"))
        self.assertEqual(int(verdict.until.timestamp()), int(lands.timestamp()))

    def test_a_movement_nobody_saw_end_expires_at_its_ceiling(self):
        interactions.start(self.greed, "spy", player_id=TARGET, at=timezone.now() - interactions.CEILING["spy"] - timedelta(minutes=1))
        self.assertTrue(interactions.check(self.deusa, player=TARGET).ok)

    def test_a_refusal_waits_for_the_partner(self):
        lands = timezone.now() + timedelta(hours=2)
        interactions.start(self.greed, "pillage", city_id="96083", until=lands)
        text = "Não é possível devido ao acordo de partilha de IP."
        self.assertTrue(interactions.is_refusal(text))

        row = interactions.refused(self.deusa, city_id="96080", message=text)

        self.assertEqual((row.target_player_id, row.until), (TARGET, lands))
        self.assertIn("com Greed", row.message)

    def test_a_refusal_with_nothing_known_retries_in_an_hour(self):
        row = interactions.refused(self.deusa, city_id="96080", message="partilha de IP")
        self.assertLessEqual(row.until, timezone.now() + interactions.REFUSAL_RETRY)
        self.assertEqual(interactions.check(self.deusa, city="96080").code, "refused")

    def test_own_and_shared_players(self):
        self.assertEqual(interactions.check(self.deusa, city="70000").code, "own")   # Greed's city: ours
        IPSharingSnapshot.objects.filter(game_account=self.deusa).update(peers=[{"name": "UmSeteUm", "player_id": TARGET, "state": "active"}])
        self.assertEqual(interactions.check(self.deusa, city="96080").code, "same_group")

    def test_pick_keeps_the_player_with_whoever_already_has_it(self):
        interactions.start(self.greed, "spy", player_id=TARGET)
        order = interactions.pick([self.deusa, self.carcereiro, self.greed, self.guepardo], player_id=TARGET)
        self.assertEqual(order, [self.greed, self.carcereiro])

    def test_agent_endpoints(self):
        headers = {"HTTP_X_AGENT_TOKEN": self.key, "HTTP_X_AGENT_NODE_ID": str(self.node.pk)}
        post = lambda path, body: self.client.post(f"/api/agent/{path}/", body, content_type="application/json", **headers)

        r = post("espionage/safehouse", {"game_account_id": str(self.greed.pk), "city_id": "1", "city_name": "Casa",
                                         "groups": [{"owner": "UmSeteUm", "target_city_id": "96083", "count_in_use": 4, "is_waiting": True}]})
        self.assertEqual(r.status_code, 200, r.content)
        since = SafehouseReading.objects.get(game_account=self.greed).groups[0]["since"]
        post("espionage/safehouse", {"game_account_id": str(self.greed.pk), "city_id": "1",
                                     "groups": [{"owner": "UmSeteUm", "target_city_id": "96083", "count_in_use": 4, "is_waiting": True}]})
        self.assertEqual(SafehouseReading.objects.get(game_account=self.greed).groups[0]["since"], since)   # kept

        verdicts = post("interactions/check", {"game_account_id": str(self.deusa.pk), "city_ids": ["96080", "999"]}).json()["verdicts"]
        self.assertEqual((verdicts["96080"]["ok"], verdicts["96080"]["by"], verdicts["999"]["ok"]), (False, "Greed", True))
        self.assertEqual(post("interactions/record", {"game_account_id": str(self.carcereiro.pk), "kind": "spy",
                                                       "city_id": "96080"}).status_code, 201)
        self.assertEqual(post("interactions/refused", {"game_account_id": str(self.deusa.pk), "city_id": "96080",
                                                        "message": "partilha de IP"}).status_code, 201)
        picked = post("interactions/pick", {"game_account_ids": [str(self.deusa.pk), str(self.carcereiro.pk)], "city_id": "96080"}).json()
        self.assertEqual(picked["game_account_ids"], [str(self.carcereiro.pk)])
        self.assertEqual(PlayerInteraction.objects.count(), 2)

    def test_a_campaign_asks_about_characters_of_another_node(self):
        # 20/12: the campaign runs on one node and hands targets to characters of other nodes; the check got 404
        # there, the agent took it as "free", and children were created only to be held (263 in 40 minutes)
        other = Node.objects.create(name="n377b", transport="https", agent_version="0.6.40", agent_last_seen_at=timezone.now())
        lobby = Account.objects.create(node=other, label="Outro", email="o@example.com")
        GameAccount.objects.filter(pk=self.deusa.pk).update(account=lobby)
        self.spies(self.greed, "96083")
        headers = {"HTTP_X_AGENT_TOKEN": self.key, "HTTP_X_AGENT_NODE_ID": str(self.node.pk)}
        post = lambda path, body: self.client.post(f"/api/agent/{path}/", body, content_type="application/json", **headers)

        r = post("interactions/check", {"game_account_id": str(self.deusa.pk), "player_ids": [TARGET]})

        self.assertEqual(r.status_code, 200, r.content)
        self.assertFalse(r.json()["verdicts"][TARGET]["ok"])
        self.assertEqual(post("interactions/record", {"game_account_id": str(self.deusa.pk), "kind": "spy",
                                                       "city_id": "96080"}).status_code, 404)   # writing stays per node


class SpyPresenceBoardTests(InteractionTests):
    def test_spies_on_the_way_join_the_line_of_their_player(self):
        from apps.espionage.services.presence import board

        WorldDumpCity.objects.filter(game_city_id="96080").update(name="Alfa")
        self.spies(self.greed, "96083")
        SafehouseReading.objects.create(game_account=self.deusa, city_id="2", city_name="Casa", read_at=timezone.now(),
                                        groups=[{"owner": "UmSeteUm", "target_city_id": "", "city_name": "Alfa",
                                                 "count_in_use": 4, "is_travelling": True}])
        SafehouseReading.objects.create(game_account=self.guepardo, city_id="3", city_name="Velha",
                                        read_at=timezone.now() - timedelta(hours=30),
                                        groups=[{"owner": "Outro", "target_city_id": "1", "count_in_use": 2, "is_waiting": True}])

        players = board(GameAccount.objects.all())["players"]

        self.assertEqual(len(players), 1)
        self.assertEqual((players[0]["owner"], players[0]["total_cities"], players[0]["spied"]), ("UmSeteUm", 2, 2))
        self.assertEqual((players[0]["waiting"], players[0]["travelling"]), (3, 4))
        self.assertTrue(players[0]["split"])
