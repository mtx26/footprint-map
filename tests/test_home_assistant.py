import json
import pathlib
import re
import tomllib
import unittest

ROOT = pathlib.Path(__file__).parent.parent
HERE = ROOT / "custom_components" / "footprint_map"


class ExtensionTest(unittest.TestCase):
    def test_its_version_is_that_of_the_program(self):
        version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
        self.assertEqual(json.loads((HERE / "manifest.json").read_text())["version"], version)

    def test_the_card_can_give_the_page_all_it_asks_for(self):
        """The page asks by `fetch`; the card hands on whatever is asked of the map, and Home Assistant decides. A card
        stays open on a phone longer than the page: a list of its own would refuse what a newer page asks for."""
        page, card = (ROOT / "footprint_map" / "map.html").read_text(), (HERE / "card.js").read_text()
        asked = re.compile(re.search(r"const ASKED = /(.+)/;", card)[1].replace(r"\/", "/"))
        paths = re.findall(r'fetch\("(api/\w+)"', page)
        self.assertEqual(sorted(set(paths)), ["api/journal", "api/live", "api/plan"])
        for path in (*paths, "api/journal?before=1798206243.413475", "api/later?a=1&b=2"):
            self.assertEqual(asked.search(path)[1], path.removeprefix("api/"))
        film = re.compile(re.search(r"const FILM = /(.+)/;", card)[1])  # these go to Frigate's integration instead
        for what in ("recorded", "clip"):
            self.assertIn(f'ask("{what}"', page)
            self.assertEqual(film.search(asked.search(f"api/{what}?camera=front_1&from=10&to=20")[1]).groups(), (what, "front_1", "10", "20"))
        for what in ("clip?camera=../x&from=1&to=2", "clip?camera=a&from=1&to=2&x=3", "journal?before=1"):
            self.assertIsNone(film.search(what), what)
        for path in ("api/../states", "api/a/b", "/api/states", "https://example.org/api/plan", "api/plan#x", "api/%2e%2e"):
            self.assertIsNone(asked.search(path), path)
        for name in ("bg", "card", "ink", "mute", "line", "accent"):  # the colours the dashboard gives
            self.assertIn(f"--{name}:", page)
            self.assertIn(f"{name}: \"", card)
        self.assertIn("default-src 'none'", card)  # the page is shown recordings, and cannot send them elsewhere
        self.assertIn("frame-src 'none'", card)  # nor leave with them for another address
        self.assertNotRegex(page, r"""(?:src|href)=["']https?:|url\((?!#)""")


if __name__ == "__main__":
    unittest.main()
