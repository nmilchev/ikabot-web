"""N-331: the game's advisors swapped for the Ikabot's kits during manual control."""

import base64

from django.test import override_settings

from apps.accounts.avatars import clean_avatar, gallery
from apps.game.models import DashboardCardPref
from apps.game.services import card_prefs
from apps.manual_control import gateway, services
from apps.manual_control.tests import GAME, GATEWAY, _Base


@override_settings(ROOT_URLCONF="config.gateway_urls", MIDDLEWARE=[], ALLOWED_HOSTS=[".gw.test", "testserver"], **GATEWAY)
class AdvisorKitTests(_Base):
    def setUp(self):
        super().setUp()
        self.session = self._active()
        self.host = f"{self.session.token}.gw.test"

    def _choose(self, kit):
        DashboardCardPref.objects.update_or_create(user=self.user, game_account=self.ga, defaults={"settings": {"advisors": kit}})

    def test_every_kit_has_all_the_pictures_the_game_asks_for(self):
        for kit in card_prefs.ADVISOR_KITS:
            if kit == "original":
                continue
            folder = gateway.ADVISORS_DIR / kit
            for role in gateway.ADVISOR_ROLES:
                for suffix in ("", "_active", "_premium", "_premium_active"):
                    self.assertTrue((folder / f"{role}{suffix}.png").is_file(), f"{kit}/{role}{suffix}")
            for suffix in ("_alert", "_premium_alert"):
                self.assertTrue((folder / f"general{suffix}.png").is_file(), f"{kit}/general{suffix}")

    def test_without_a_choice_the_page_gets_the_ikabot_kit(self):
        style = gateway.advisor_style(self.session)
        self.assertIn("#header #advisors #advCities .normal{background-image:url(/__ikabot/advisors/ikabot/mayor.png)!important}", style)
        self.assertIn("#advMilitary .normalalert{background-image:url(/__ikabot/advisors/ikabot/general_alert.png)", style)
        self.assertIn(style, gateway.page_script(self.session))

    def test_the_kit_chosen_on_the_card_is_the_one_used(self):
        self._choose("sombrio")
        self.assertIn("/__ikabot/advisors/sombrio/diplomat_premium_active.png", gateway.advisor_style(self.session))

    def test_original_leaves_the_game_alone_and_an_unknown_kit_falls_back(self):
        self._choose("original")
        self.assertEqual(gateway.advisor_style(self.session), "")
        self._choose("nao-existe")
        self.assertIn("/advisors/ikabot/", gateway.advisor_style(self.session))

    def test_the_style_reaches_the_game_page(self):
        url = services.new_start_url(self.session)
        self.client.get(url[len(f"https://{self.host}"):], HTTP_HOST=self.host)
        self.agent.reply = lambda payload: {
            "ok": True, "status": 200, "origin": GAME, "headers": {"content-type": "text/html; charset=utf-8"},
            "body": base64.b64encode(b"<!DOCTYPE html><html><head></head><body>jogo</body></html>").decode(),
        }
        html = self.client.get("/index.php", HTTP_HOST=self.host).content.decode()
        self.assertIn('<style id="ikabot-advisors">', html)

    def test_the_session_serves_the_pictures_and_nothing_else(self):
        image = self.client.get("/__ikabot/advisors/ikabot/mayor_premium_active.png", HTTP_HOST=self.host)
        self.assertEqual(image.status_code, 200)
        self.assertEqual(image["Content-Type"], "image/png")
        self.assertTrue(image.content.startswith(b"\x89PNG"))
        for name in ("advisors/ikabot/../../gateway.py", "advisors/ikabot/foo.png", "advisors/nada/mayor.png",
                     "advisors/IKABOT/mayor.png", "advisors/ikabot/mayor.png.bak"):
            self.assertEqual(self.client.get(f"/__ikabot/{name}", HTTP_HOST=self.host).status_code, 404, name)

    def test_the_card_keeps_only_known_kits(self):
        self.assertEqual(card_prefs.clean_settings({"advisors": "steampunk"})["advisors"], "steampunk")
        self.assertEqual(card_prefs.clean_settings({"advisors": "<script>"})["advisors"], "ikabot")
        self.assertEqual(card_prefs.clean_settings({})["advisors"], "ikabot")
        keys = [kit["key"] for kit in card_prefs.advisors_for_ui()]
        self.assertEqual(keys, list(card_prefs.ADVISOR_KITS))

    def test_the_characters_can_be_the_account_picture(self):
        portraits = [item["path"] for item in gallery() if item["group"] == "Conselheiros"]
        self.assertEqual(len(portraits), 28)
        self.assertEqual(clean_avatar("game/conselheiros/ikabot_governadora.png"), "game/conselheiros/ikabot_governadora.png")
