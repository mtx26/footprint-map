"""The site editor: a local web page that draws the plan of a site, shows the walking model it becomes and fits its cameras, served by this program.

Walkable ground, camera fit, ways and checks are computed here by the engine's own code, so the page shows what the engine will do.
It listens on this machine only.
"""
import base64
import json
import math
import os
import re
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import site as sitefile
from .camera import Camera, bent, curve, unbent
from .fit import fit, straighten
from .ground import Ground
from .walk import outline

PAGE = Path(__file__).with_name("editor.html")
LOCAL = ("127.0.0.1", "localhost")


def check(site):
    """Everything the page draws after a change: what is wrong, where one can walk, what each camera sees."""
    errors = sitefile.errors(site)
    if errors:
        return {"errors": errors}
    g = Ground(site)
    cells = bytes(c | (4 if k in g.seen else 0) for k, c in enumerate(g.c))
    return {"errors": [], "problems": g.problems, "made": g.made, "settings": g.set, "grid": {"w": g.w, "h": g.h, "step_m": g.step, "cells": base64.b64encode(cells).decode()},
            "passages": [{k: p[k] for k in ("id", "x", "y", "angle_deg", "joins", "seen_by")} for p in g.passages], "sees": g.sees}


# The plan drawn over an image, by what each thing does: the colours of the page.
SEEN = {"enclosed": "#ff453a", "line": "#ff9f0a", "closed": "#ffd60a", "go_around": "#30d158", "covered": "#bf5af2", "ground": "#64d2ff", "movable": "#aeaeb2"}


def view(site, cam):
    """The plan as a camera should see it, to lay over one of its images: if the camera is fitted right, the lines
    of the plan lie on the things of the image. Also where its clicked points fall, and its straight lines made straight."""
    c = next(c for c in site["cameras"] if c["id"] == cam)
    W, H = c["image"]
    out = {"plan": [], "points": [], "lines": []}
    if sitefile.fitted(c):
        eye, far = Camera(c), c["range_m"] * 1.5
        for e in site["elements"]:
            P = outline(e["shape"])
            P, piece = (P if e["does"] == "line" else P + P[:1]), []
            for a, b in zip(P, P[1:]):
                n = max(1, int(math.dist(a, b) / .25))
                for i in range(n + 1):
                    x, y = a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n
                    uv = eye.project(x, y) if math.dist((x, y), (c["x"], c["y"])) < far else None
                    if uv and -W / 4 < uv[0] < W * 1.25 and -H / 4 < uv[1] < H * 1.25:
                        piece.append([round(v, 1) for v in uv])
                    elif piece:
                        out["plan"].append({"id": e["id"], "does": e["does"], "points": piece})
                        piece = []
            if piece:
                out["plan"].append({"id": e["id"], "does": e["does"], "points": piece})
        out["points"] = [(lambda uv: uv and [round(v, 1) for v in uv])(eye.project(*p["ground"])) for p in c.get("points", [])]
    cu, cv = c.get("centre") or (W / 2, H / 2)
    bend, tube = c.get("distortion", 0), curve(c.get("lens"), c.get("focal_px", 0))
    for L in c.get("lines", []):  # the straight line through its ends, as this lens draws it
        (ax, ay), (bx, by) = (unbent(u - cu, v - cv, bend, W, tube) for u, v in (L[0], L[-1]))
        bow = [bent(ax + (bx - ax) * i / 24, ay + (by - ay) * i / 24, bend, W, tube) for i in range(25)]
        out["lines"].append([[round(cu + p[0], 1), round(cv + p[1], 1)] for p in bow if p])
    return out


class Handler(BaseHTTPRequestHandler):
    path_of_site = None
    frigate = None  # its address, to take the cameras and their images from it; it is only read

    def cameras(self):
        """The cameras Frigate knows, with the size of the image it detects on."""
        with urllib.request.urlopen(self.frigate.rstrip("/") + "/api/config", timeout=15) as f:
            found = [(n, [c["detect"]["width"], c["detect"]["height"]]) for n, c in json.load(f)["cameras"].items()]
        # The page writes these into itself: only a plain name and a real size get in.
        return [{"name": n, "image": size} for n, size in found if re.fullmatch(r"[\w.-]+", n) and all(isinstance(v, int) and not isinstance(v, bool) and 0 < v < 20000 for v in size)]

    def people(self, name):
        """The boxes Frigate drew round the people a camera saw, whole ones: [left, top, width, height], 0 to 1."""
        q = urllib.parse.urlencode({"camera": name, "label": "person", "limit": 300, "include_thumbnails": 0})
        with urllib.request.urlopen(f"{self.frigate.rstrip('/')}/api/events?{q}", timeout=30) as f:
            boxes = [(e.get("data") or {}).get("box") for e in json.load(f) if not e.get("false_positive")]
        ok = lambda b: isinstance(b, list) and len(b) == 4 and all(isinstance(v, (int, float)) for v in b) and b[0] > .03 and b[1] > .02 and b[0] + b[2] < .97 and b[1] + b[3] < .97
        return [b for b in boxes if ok(b)]

    def shot(self):
        """For a script or an AI: the image of a camera, the part asked for, with a grid numbered in pixels of the
        image and the plan drawn over it as the camera should see it. ?camera=ID [&at=moment] [&x=&y=&w= the part]"""
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        site = sitefile.load(self.path_of_site)
        c = next((c for c in site["cameras"] if c["id"] == q.get("camera", [""])[0]), None)
        at = q.get("at", [""])[0]
        if c is None or not re.fullmatch(r"(\d+(\.\d+)?)?", at):
            return self.reply(404, {"errors": ["not a camera of this site, or not a moment"]})
        W, H = c["image"]
        x, y, w = (float(q.get(k, [d])[0]) for k, d in (("x", 0), ("y", 0), ("w", W)))
        if not (0 < w <= W * 2 and -W <= x <= 2 * W and -H <= y <= 2 * H):
            raise ValueError("the part asked for is not in the image")
        h, step = w * H / W, next(s for s in (5, 10, 20, 50, 100, 200, 500) if s >= w / 16 or s == 500)
        name, seen, u = urllib.parse.quote(c.get("frigate", c["id"])), view(site, c["id"]), w / 640
        line = lambda P, colour, more="": f'<polyline points="{" ".join(f"{a},{b}" for a, b in P)}" fill="none" stroke="{colour}" stroke-width="{1.5 * u}"{more}/>'
        out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{x} {y} {w} {h}" width="1280" height="{round(1280 * H / W)}" font-family="sans-serif" font-size="{9 * u}">',
               f'<image href="/api/frigate/{name}.jpg{"?at=" + at if at else ""}" width="{W}" height="{H}"/>']
        out += [line(p["points"], SEEN[p["does"]], ' stroke-opacity=".85"') for p in seen["plan"]]
        out += [line(L, "#00e5ff") for L in seen["lines"]] + [f'<circle cx="{a}" cy="{b}" r="{2.5 * u}" fill="#00e5ff"/>' for L in c.get("lines", []) for a, b in L]
        for n, p in enumerate(c.get("points", [])):  # yellow: where it was clicked; pink: where the fit puts it
            a, b = p["image"]
            if n < len(seen["points"]) and seen["points"][n]:
                out.append(line([p["image"], seen["points"][n]], "#e6007a"))
            out.append(f'<circle cx="{a}" cy="{b}" r="{4 * u}" fill="#ffd400" stroke="#000" stroke-width="{.5 * u}"/><text x="{a + 5 * u}" y="{b - 5 * u}" fill="#ffd400" stroke="#000" stroke-width="{.4 * u}" paint-order="stroke">{n + 1}</text>')
        for g in range(int(x // step) * step, int(x + w) + 1, step):
            out.append(f'<line x1="{g}" y1="{y}" x2="{g}" y2="{y + h}" stroke="#fff" stroke-opacity=".3" stroke-width="{.5 * u}"/><text x="{g + u}" y="{y + 10 * u}" fill="#fff" stroke="#000" stroke-width="{.4 * u}" paint-order="stroke">{g}</text>')
        for g in range(int(y // step) * step, int(y + h) + 1, step):
            out.append(f'<line x1="{x}" y1="{g}" x2="{x + w}" y2="{g}" stroke="#fff" stroke-opacity=".3" stroke-width="{.5 * u}"/><text x="{x + u}" y="{g - u}" fill="#fff" stroke="#000" stroke-width="{.4 * u}" paint-order="stroke">{g}</text>')
        self.reply(200, "".join(out).encode() + b"</svg>", "image/svg+xml")

    def image(self):
        """An image of one camera of Frigate: the latest, or the one recorded at a moment (?at=seconds since 1970).
        /recorded gives the moments Frigate recorded, for a timeline: it only records when something moves."""
        m = re.fullmatch(r"/api/frigate/([^/?]+)(\.jpg|/recorded)(\?at=\d+(\.\d+)?)?", urllib.parse.unquote(self.path))
        if not m or m[1] not in [c["name"] for c in self.cameras()] or (m[2] == "/recorded" and m[3]):
            return self.reply(404, {"errors": ["not a camera of Frigate, or not a moment"]})
        name, at = m[1], m[3] or ""
        if m[2] == "/recorded":
            now = time.time()
            with urllib.request.urlopen(f"{self.frigate.rstrip('/')}/api/{name}/recordings?after={now - 30 * 86400}&before={now}", timeout=60) as f:
                spans = []
                for seg in sorted(json.load(f), key=lambda seg: seg["start_time"]):
                    if spans and seg["start_time"] - spans[-1][1] < 90:  # pieces a few seconds apart are one moment
                        spans[-1][1] = max(spans[-1][1], seg["end_time"])
                    else:
                        spans.append([seg["start_time"], seg["end_time"]])
            return self.reply(200, {"spans": spans})
        path = f"/api/{name}/recordings/{at[4:]}/snapshot.jpg" if at else f"/api/{name}/latest.jpg"
        with urllib.request.urlopen(self.frigate.rstrip("/") + path, timeout=30) as f:
            self.reply(200, f.read(), "image/jpeg")

    def log_message(self, *a):
        pass

    def reply(self, code, body, kind="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def local(self):
        # A page of another site must not reach this one through a name that resolves here.
        if self.headers.get("Host", "").rsplit(":", 1)[0] in LOCAL:
            return True
        self.reply(403, {"errors": ["open the editor at http://127.0.0.1"]})

    def body(self):
        # Asking for JSON makes a browser refuse a request sent by another site's page.
        if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            return self.reply(415, {"errors": ["JSON expected"]})
        try:
            return json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        except ValueError:
            return self.reply(400, {"errors": ["not JSON"]})

    def do_GET(self):
        if not self.local():
            return
        if self.path == "/":
            self.reply(200, PAGE.read_bytes(), "text/html")
        elif self.path.startswith("/api/shot.svg"):
            try:
                self.shot()
            except (OSError, KeyError, ValueError) as e:
                self.reply(400, {"errors": [str(e) or type(e).__name__]})
        elif self.path.startswith("/api/frigate"):
            try:
                if self.path == "/api/frigate":
                    self.reply(200, {"cameras": self.cameras() if self.frigate else []})
                elif self.frigate:
                    self.image()
                else:
                    self.reply(404, {"errors": ["the editor was started without Frigate"]})
            except (OSError, KeyError, ValueError) as e:
                self.reply(502, {"errors": [f"Frigate does not answer: {e}"]})
        elif self.path == "/api/site":
            p = self.path_of_site
            self.reply(200, {"file": os.path.basename(p), "site": sitefile.load(p) if os.path.exists(p) else sitefile.EMPTY})
        else:
            self.reply(404, {"errors": ["not found"]})

    def do_POST(self):
        if not self.local() or (b := self.body()) is None:
            return
        try:
            if self.path == "/api/check":
                self.reply(200, check(b))
            elif self.path == "/api/fit":
                seen = []
                if self.frigate:  # the people Frigate saw help: near or far, they must come out as tall
                    try:
                        seen = self.people(b["camera"].get("frigate", b["camera"]["id"]))
                    except OSError:
                        pass  # Frigate away: the points alone
                s = {**sitefile.SETTINGS, **b.get("settings", {})}
                camera, errors = fit(b["camera"], b["points"], people=seen, person_height_m=s["person_height_m"], reach_m=s["camera_move_m"])
                self.reply(200, {"camera": camera, "errors_m": errors, "people": len(seen)})
            elif self.path == "/api/view":
                if e := sitefile.errors(b["site"]):
                    return self.reply(400, {"errors": e})
                self.reply(200, view(b["site"], b["camera"]))
            elif self.path == "/api/straighten":
                self.reply(200, straighten(b["lines"], b["image"], b.get("centre")))
            elif self.path == "/api/ways":
                if e := sitefile.errors(b["site"]):
                    return self.reply(400, {"errors": e})
                self.reply(200, {"ways": Ground(b["site"]).between(b["a"], b["b"])})
            else:
                self.reply(404, {"errors": ["not found"]})
        except (KeyError, TypeError, ValueError) as e:
            self.reply(400, {"errors": [str(e) or type(e).__name__]})

    def do_PUT(self):
        if not self.local() or (b := self.body()) is None:
            return
        if self.path != "/api/site":
            return self.reply(404, {"errors": ["not found"]})
        try:
            sitefile.save(self.path_of_site, b)
            self.reply(200, {"errors": []})
        except ValueError as e:
            self.reply(400, {"errors": str(e).split("; ")})


def server(path, port=8377, frigate=None):
    return ThreadingHTTPServer(("127.0.0.1", port), type("H", (Handler,), {"path_of_site": path, "frigate": frigate}))
