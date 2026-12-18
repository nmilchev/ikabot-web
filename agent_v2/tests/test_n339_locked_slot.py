"""N-339: the Bureaucracy slot (13) is sampled last, a slot the game offers nothing on is locked, and the research state is known."""
import json
import types as pytypes
import unittest

from tests.test_construction import CITY_MODULE

LAND_HTML = """
<li class="building museum"><div class="buildinginfo"><div title="Museu" class="buildingimg museum"
  onclick="ajaxHandlerCall('?action=CityScreen&function=build&buildingId=10&position=15');"></div></div></li>
<li class="building embassy"><div class="buildinginfo"><div title="Embaixada" class="buildingimg embassy"
  onclick="ajaxHandlerCall('?action=CityScreen&function=build&buildingId=12&position=15');"></div></div></li>
"""


def _client(offers):
    """offers: position -> html the game shows on that empty slot."""
    calls = []

    def _request(method, url, data=None, **_kwargs):
        calls.append(int(data["position"]))
        html = offers.get(int(data["position"]), "<p>Pesquisa necessária: Burocracia</p>")
        return pytypes.SimpleNamespace(json=lambda: [["updateGlobalData", {}], ["changeView", ["buildingGround", html]]])

    return pytypes.SimpleNamespace(_server_url="https://example.invalid/index.php", _action_request="tok", _request=_request), calls


def _city(empty, built13=None):
    buildings = [{"building": "townHall", "position": 0, "level": 16}]
    if built13:
        buildings.append({"building": built13, "position": 13, "level": 3, "type": "land"})
    buildings += [{"building": "empty", "position": pos, "type": kind, "level": 0} for pos, kind in empty]
    return {"id": "1", "name": "Addio", "buildings": buildings}


class LockedSlotTests(unittest.TestCase):
    def test_bureaucracy_slot_is_sampled_last_and_found_locked(self):
        city = _city([(13, "land"), (15, "land"), (16, "land")])
        client, calls = _client({15: LAND_HTML, 16: LAND_HTML})
        empty = [b for b in city["buildings"] if b["building"] == "empty"]
        options, probe = CITY_MODULE._sample_build_options(client, "1", empty)
        self.assertEqual(calls, [15, 13])                       # a normal slot first, then 13 once to learn the research
        self.assertEqual({o["building"] for o in options}, {"museum", "embassy"})
        locked = CITY_MODULE._locked_from_probe(probe)
        self.assertEqual(locked, {13})
        self.assertIs(CITY_MODULE._bureaucracy_state(city, probe, locked), False)
        merged = CITY_MODULE._merge_build_options_for_city({**city, "locked_positions": sorted(locked)}, options)
        self.assertEqual({tuple(o["available_positions"]) for o in merged}, {(15, 16)})

    def test_slot_13_with_offers_means_the_research_is_done(self):
        city = _city([(13, "land"), (15, "land")])
        client, _ = _client({13: LAND_HTML, 15: LAND_HTML})
        options, probe = CITY_MODULE._sample_build_options(client, "1", [b for b in city["buildings"] if b["building"] == "empty"])
        locked = CITY_MODULE._locked_from_probe(probe)
        self.assertEqual(locked, set())
        self.assertIs(CITY_MODULE._bureaucracy_state(city, probe, locked), True)
        self.assertIs(CITY_MODULE._bureaucracy_state(_city([(15, "land")], built13="museum"), {}, set()), True)

    def test_nothing_offered_anywhere_is_not_called_locked(self):
        city = _city([(13, "land"), (15, "land")])
        client, calls = _client({})                             # every land building already built
        _, probe = CITY_MODULE._sample_build_options(client, "1", [b for b in city["buildings"] if b["building"] == "empty"])
        self.assertEqual(calls, [15, 13])
        self.assertEqual(CITY_MODULE._locked_from_probe(probe), set())

    def test_a_city_with_only_slot_13_free_takes_the_account_state(self):
        known = {**_city([(13, "land"), (15, "land")]), "bureaucracy_researched": False, "locked_positions": [13]}
        only13 = {**_city([(13, "land")]), "bureaucracy_researched": None, "locked_positions": [],
                  "available_build_options": [{"building": "museum", "available_positions": [13], "preferred_position": 13}]}
        CITY_MODULE._apply_account_bureaucracy([known, only13])
        self.assertIs(only13["bureaucracy_researched"], False)
        self.assertEqual(only13["locked_positions"], [13])
        self.assertEqual(only13["available_build_options"], [])

    def test_new_building_never_goes_to_a_locked_slot_and_13_is_the_last_choice(self):
        city = _city([(13, "land"), (15, "land")])
        self.assertEqual(CITY_MODULE._find_empty_position(city, allowed_types={"land"}), 15)
        self.assertIsNone(CITY_MODULE._find_empty_position({**_city([(13, "land")]), "locked_positions": [13]}, allowed_types={"land"}))


if __name__ == "__main__":
    unittest.main()
