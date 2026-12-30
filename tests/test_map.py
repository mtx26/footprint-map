import json
import pathlib
import queue
import shutil
import struct
import subprocess
import tempfile
import threading
import unittest
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from footprint_map import site, watch
from footprint_map.ground import Ground

CHROME = next(filter(None, map(shutil.which, ("google-chrome", "chromium", "chromium-browser"))), None)
# A finger goes twice across the map, zoomed, then leaves it: how often the plan is drawn again meanwhile, and after.
DRAG = """<script>
const answers = { plan: %s, live: { time: 1, people: [], cars: [] }, journal: { visits: [], cars: [], clips: {} } };
window.fetch = async path => new Response(JSON.stringify(answers[/\\w+$/.exec(path)[0]]));
Element.prototype.setPointerCapture = () => {}; // the finger is made up
addEventListener("load", async () => {
  const wait = ms => new Promise(ok => setTimeout(ok, ms)), map = document.getElementById("plan"), sharp = document.getElementById("sharp");
  const finger = (type, x, y) => map.dispatchEvent(new PointerEvent(type, { pointerId: 9, pointerType: "touch", clientX: x, clientY: y, bubbles: true }));
  while (!painted) await wait(50);
  byHand(15, 10, 8); await wait(1000);
  let n = 0; new MutationObserver(all => n += all.length).observe(sharp, { attributes: true, attributeFilter: ["viewBox"] });
  finger("pointerdown", 100, 200);
  for (let i = 0; i < 40; i++) { finger("pointermove", 100 + 15 * (i %% 20), 200); await wait(20) }
  await wait(500); const held = n, slid = sharp.style.transform;
  finger("pointerup", 100, 200); await wait(1000);
  navigator.sendBeacon("/", JSON.stringify({ held, slid, after: n, rest: sharp.style.transform, pictures: [...sharp.querySelectorAll("image:not(.seen)")].every(e => (e.getAttribute("href") || "").startsWith("data:image/svg+xml,")) }));
});
</script>"""


# The colour in the middle of a small plan of a past visit, what is drawn of the shapes, and what is under a mouse.
SHOWN = """<script>
const visit = { id: "v", start: 1, end: 9, name: null, doors: [], trail: [{ kind: "seen", camera: "front", points: [[1, 14, 10], [9, 16, 10]] }] };
const answers = { plan: %s, live: { time: 1, people: [], cars: [] }, journal: { visits: [visit], cars: [], clips: {} } };
window.fetch = async path => new Response(JSON.stringify(answers[/\\w+$/.exec(path)[0]]));
addEventListener("load", async () => {
  while (!document.querySelector(".visit canvas")?.getContext("2d").getImageData(2, 2, 1, 1).data[3]) await new Promise(ok => setTimeout(ok, 50));
  const seen = [...document.querySelectorAll("#plan image.seen")];
  navigator.sendBeacon("/", JSON.stringify({ corner: [...document.querySelector(".visit canvas").getContext("2d").getImageData(2, 2, 1, 1).data], hrefs: seen.map(e => e.getAttribute("href")),
    wide: seen.map(e => [e.getAttribute("x"), Math.round(e.getAttribute("width") / plan.width_m / (e.getAttribute("height") / plan.height_m) * 1000)]), patterns: document.querySelectorAll("#ground pattern").length,
    names: [...document.querySelectorAll("#ground .named + title")].map(e => e.textContent), shapes: shapes.length, doors: document.querySelectorAll("#ground .door").length, sent: decodeURIComponent(document.querySelector("#sharp .near").getAttribute("href")).includes('class="named"') }));
});
</script>"""


def picture(red, green, blue):
    """A small picture of one colour, as `watch.pictured` writes it."""
    part = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    png = b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0)) + part(b"IDAT", zlib.compress((b"\0" + bytes((red, green, blue)) * 2) * 2)) + part(b"IEND", b"")
    with tempfile.TemporaryDirectory() as d:
        file = pathlib.Path(d, "site.png")
        file.write_bytes(png)
        return watch.pictured(str(file))


class MapTest(unittest.TestCase):
    @unittest.skipUnless(CHROME, "no Chrome here")
    def test_a_picture_is_shown_instead_of_the_shapes(self):
        plan = watch.plan(Ground(site.load("examples/site.json")))
        got = self.told(SHOWN, {**plan, "picture": picture(200, 30, 60)})
        self.assertEqual(got["corner"], [200, 30, 60, 255])
        self.assertTrue(all(h.startswith("data:image/png;base64,") for h in got["hrefs"]) and len(got["hrefs"]) == 2)
        self.assertEqual(got["wide"], [["0", 1000]] * 2)  # as many pixels a metre each way: it covers the extent
        self.assertEqual((got["patterns"], got["doors"], got["sent"]), (0, len(plan["openings"]), False))
        self.assertEqual(len(got["names"]), got["shapes"])
        broken = self.told(SHOWN, {**plan, "picture": "data:image/png;base64,AAAA"})
        self.assertEqual((broken["names"], broken["hrefs"]), ([], [None, None]))
        self.assertGreater(broken["patterns"], 0)

    def test_only_a_picture_is_taken(self):
        with self.assertRaises(ValueError):
            watch.pictured("examples/site.json")

    @unittest.skipUnless(CHROME, "no Chrome here")
    def test_the_plan_is_not_drawn_again_while_a_finger_moves_it(self):
        got = self.told(DRAG, watch.plan(Ground(site.load("examples/site.json"))))
        self.assertEqual((got["held"], got["after"]), (0, 1))  # slid under the finger, sharp again once it is gone
        self.assertNotEqual(got["slid"], got["rest"])
        self.assertTrue(got["pictures"])

    def told(self, script, plan):
        """What this script says of the page of the map, opened on this plan."""
        page = pathlib.Path(watch.__file__).with_name("map.html").read_text(encoding="utf-8")
        page = page.replace("<script>", script % json.dumps(plan) + "<script>", 1).encode()
        told = queue.Queue()

        class Page(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(page)))
                self.end_headers()
                self.wfile.write(page)

            def do_POST(self):
                told.put(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(204)
                self.end_headers()

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Page)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            chrome = subprocess.Popen([CHROME, "--headless", "--no-sandbox", "--disable-gpu", "--no-first-run", f"--user-data-dir={d}", "--window-size=900,600", f"http://127.0.0.1:{srv.server_port}/"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                return told.get(timeout=60)
            finally:
                chrome.kill()
                chrome.wait()


if __name__ == "__main__":
    unittest.main()
