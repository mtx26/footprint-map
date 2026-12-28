import json
import pathlib
import queue
import shutil
import subprocess
import tempfile
import threading
import unittest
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
  navigator.sendBeacon("/", JSON.stringify({ held, slid, after: n, rest: sharp.style.transform, pictures: [...sharp.querySelectorAll("image")].every(e => (e.getAttribute("href") || "").startsWith("data:image/svg+xml,")) }));
});
</script>"""


class MapTest(unittest.TestCase):
    @unittest.skipUnless(CHROME, "no Chrome here")
    def test_the_plan_is_not_drawn_again_while_a_finger_moves_it(self):
        page = pathlib.Path(watch.__file__).with_name("map.html").read_text(encoding="utf-8")
        page = page.replace("<script>", DRAG % json.dumps(watch.plan(Ground(site.load("examples/site.json")))) + "<script>", 1).encode()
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
                got = told.get(timeout=60)
            finally:
                chrome.kill()
                chrome.wait()
        self.assertEqual((got["held"], got["after"]), (0, 1))  # slid under the finger, sharp again once it is gone
        self.assertNotEqual(got["slid"], got["rest"])
        self.assertTrue(got["pictures"])


if __name__ == "__main__":
    unittest.main()
