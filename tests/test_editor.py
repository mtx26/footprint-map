import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import urllib.error
import urllib.request

from footprint_map import site as sitefile
from footprint_map.editor import server

SITE = sitefile.load("examples/site.json")


class EditorTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.file = os.path.join(self.dir.name, "site.json")
        self.srv = server(self.file, 0)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.dir.cleanup)
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def call(self, method, path, body=None, headers=None):
        h = {"Content-Type": "application/json"} if body is not None else {}
        r = urllib.request.Request(f"http://127.0.0.1:{self.srv.server_port}{path}", json.dumps(body).encode() if body is not None else None, {**h, **(headers or {})}, method=method)
        try:
            with urllib.request.urlopen(r) as f:
                return f.status, f.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def test_new_file_starts_empty_and_is_saved_as_the_engine_reads_it(self):
        code, body = self.call("GET", "/api/site")
        self.assertEqual(json.loads(body)["site"], sitefile.EMPTY)
        self.assertEqual(self.call("PUT", "/api/site", SITE)[0], 200)
        self.assertEqual(sitefile.load(self.file), SITE)
        with open(self.file, encoding="utf-8") as saved, open("examples/site.json", encoding="utf-8") as example:
            self.assertEqual(saved.read(), example.read())  # the example is a file the editor writes

    def test_unreadable_site_is_refused_and_not_written(self):
        code, body = self.call("PUT", "/api/site", {**SITE, "elements": [{"id": "x", "name": "X"}]})
        self.assertEqual(code, 400)
        self.assertTrue(json.loads(body)["errors"])
        self.assertFalse(os.path.exists(self.file))

    def test_check_gives_ground_views_and_problems(self):
        r = json.loads(self.call("POST", "/api/check", SITE)[1])
        self.assertEqual((r["errors"], r["problems"]), ([], []))
        self.assertEqual((r["grid"]["w"], r["grid"]["h"]), (300, 200))
        self.assertEqual(set(r["sees"]), {"front", "back"})
        self.assertEqual(r["made"]["bed"], {"auto": "step_over", "kind": "step_over", "see_through": True, "width_m": 0.6})
        self.assertEqual({p["id"]: p["angle_deg"] % 180 for p in r["passages"]}, {"gate": 0, "front-door": 0, "back-door": 0})

    def test_ways_are_the_engine_s(self):
        r = json.loads(self.call("POST", "/api/ways", {"site": SITE, "a": [15, 6], "b": [15, 17]})[1])
        self.assertIn(["front-door", "back-door"], [w["passages"] for w in r["ways"]])

    def test_the_plan_as_a_camera_sees_it_and_the_bend_of_its_lens(self):
        code, body = self.call("POST", "/api/view", {"site": SITE, "camera": SITE["cameras"][0]["id"]})
        seen = json.loads(body)
        self.assertEqual(code, 200)
        self.assertIn("lawn", {p["id"] for p in seen["plan"]})
        self.assertTrue(all(len(q) == 2 for p in seen["plan"] for q in p["points"]))
        code, body = self.call("POST", "/api/straighten", {"image": [1280, 720], "lines": [[[100, 100], [640, 85], [1180, 100]]]})
        self.assertLess(json.loads(body)["distortion"], 0)  # a line of the top whose ends drop towards the centre: a barrel
        bent = {**SITE, "cameras": [{**SITE["cameras"][0], "distortion": -.1, "lines": [[[100, 100], [640, 90], [1180, 100]]]}] + SITE["cameras"][1:]}
        curve = json.loads(self.call("POST", "/api/view", {"site": bent, "camera": SITE["cameras"][0]["id"]})[1])["lines"][0]
        self.assertEqual((curve[0], curve[-1]), ([100, 100], [1180, 100]))
        self.assertLess(curve[12][1], 100)  # drawn bowed as the lens bends it

    def test_the_cameras_and_their_images_come_from_frigate_and_nothing_else_is_asked(self):
        asked = []

        class Frigate(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                asked.append(self.path)
                body = (json.dumps({"cameras": {"front": {"detect": {"width": 1280, "height": 720}}, "<img src=x>": {"detect": {"width": 1, "height": 1}}, "side": {"detect": {"width": "\"><script>", "height": 720}}}}) if self.path == "/api/config" else
                        json.dumps([{"start_time": 1699990000.0, "end_time": 1699990010.0}, {"start_time": 1700000300.0, "end_time": 1700000310.0}, {"start_time": 1700000340.0, "end_time": 1700000350.0}]) if "recordings?" in self.path else
                        json.dumps([{"data": {"box": [.4, .3, .06, .3]}}, {"data": {"box": [.4, .7, .06, .3]}}, {"data": {}}]) if "/api/events" in self.path else "\xff\xd8 image").encode("latin-1")
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        fr = ThreadingHTTPServer(("127.0.0.1", 0), Frigate)
        threading.Thread(target=fr.serve_forever, daemon=True).start()
        self.addCleanup(fr.server_close)
        self.addCleanup(fr.shutdown)
        self.assertEqual(json.loads(self.call("GET", "/api/frigate")[1]), {"cameras": []})  # started without Frigate
        srv = server(self.file, 0, f"http://127.0.0.1:{fr.server_port}/")
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        get = lambda path: urllib.request.urlopen(f"http://127.0.0.1:{srv.server_port}{path}")
        self.assertEqual(json.load(get("/api/frigate")), {"cameras": [{"name": "front", "image": [1280, 720]}]})
        self.assertEqual(get("/api/frigate/front.jpg").read(), b"\xff\xd8 image")
        self.assertEqual(get("/api/frigate/front.jpg?at=1700000000.5").read(), b"\xff\xd8 image")
        for path in ("/api/frigate/other.jpg", "/api/frigate/front.jpg?at=1;x", "/api/frigate/..%2Fconfig.jpg"):
            with self.assertRaises(urllib.error.HTTPError):
                get(path)
        self.assertEqual(json.load(get("/api/frigate/front/recorded")), {"spans": [[1699990000.0, 1699990010.0], [1700000300.0, 1700000350.0]]})  # the moments Frigate recorded, for the timeline
        # For a script or an AI: the image of a camera, closer, with a grid numbered in pixels and the plan over it.
        site_ = {**SITE, "cameras": [{**SITE["cameras"][0], "id": "front"}] + SITE["cameras"][1:]}
        self.assertEqual(urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{srv.server_port}/api/site", json.dumps(site_).encode(), {"Content-Type": "application/json"}, method="PUT")).status, 200)
        svg = get("/api/shot.svg?camera=front&x=200&y=100&w=320&at=1700000000.5").read().decode()
        self.assertIn('viewBox="200.0 100.0 320.0 180.0"', svg)
        self.assertIn('href="/api/frigate/front.jpg?at=1700000000.5"', svg)
        self.assertIn(">300<", svg)  # a line of the grid, numbered
        self.assertIn("<polyline", svg)
        for path in ("/api/shot.svg?camera=other", "/api/shot.svg?camera=front&w=abc", "/api/shot.svg?camera=front&at=1%22%3E"):
            with self.assertRaises(urllib.error.HTTPError):
                get(path)
        # The people Frigate saw help the fit: near or far they must come out as tall.
        pts = [{"image": [600, 400], "ground": [13, 4]}, {"image": [1000, 420], "ground": [16, 4.5]}, {"image": [900, 500], "ground": [15, 5]}]
        r = urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{srv.server_port}/api/fit", json.dumps({"camera": site_["cameras"][0], "points": pts}).encode(), {"Content-Type": "application/json"}))
        self.assertEqual(json.load(r)["people"], 1)  # of the two it saw, the one whose box is whole
        self.assertTrue(all(p == "/api/config" or p.startswith("/api/front/") or p.startswith("/api/events?camera=front&label=person&") for p in asked), asked)
        self.assertIn("/api/front/recordings/1700000000.5/snapshot.jpg", asked)

    def test_fit_reports_too_few_points(self):
        self.assertEqual(self.call("POST", "/api/fit", {"camera": SITE["cameras"][0], "points": []})[0], 400)

    def test_another_site_s_page_cannot_reach_it(self):
        self.assertEqual(self.call("GET", "/api/site", headers={"Host": "evil.example"})[0], 403)
        r = urllib.request.Request(f"http://127.0.0.1:{self.srv.server_port}/api/site", json.dumps(SITE).encode(), {"Content-Type": "text/plain"}, method="PUT")
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(r)
        self.assertEqual(e.exception.code, 415)

    def test_page_is_served(self):
        code, body = self.call("GET", "/")
        self.assertEqual(code, 200)
        self.assertIn(b"<svg", body)


if __name__ == "__main__":
    unittest.main()
