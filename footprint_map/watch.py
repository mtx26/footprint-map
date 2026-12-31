"""Live, observing only: every few seconds, reads the people Frigate tracks, follows them, and writes where they are
now and the journal of the visits that ended. It asks Frigate for a list, listens to what it tells live and writes
its own files: nothing else.

  live.json       the people on the site now: place, circle of uncertainty, camera, since when
  journal.jsonl   one visit per line, with its legs and doors
  journal.txt     the same, one readable line per visit
  shown.jsonl     what the map showed at each look with someone on the site: where each dot was. `quality` judges it
                  against what the journal knows afterwards; `rehearse` writes the same files from an export, look by look
  cars.jsonl      the cars that came and left, and where each stood until when: apart from the journal, which holds people only
  boxes.jsonl     the whole box of each person at each moment, as Frigate tells it live: its list gives only the feet

With an address to listen on, it also serves the live map: a page that draws the plan and the people moving on it.
The map only reads what is written here; it has no password, so the address decides who can see it.
"""
import base64
import contextlib
import ipaddress
import json
import math
import mimetypes
import os
import socket
import ssl
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import cars as carlib
from . import engine
from .feed import Feed
from .site import SETTINGS
from .walk import outline

PAGE = Path(__file__).with_name("map.html")
DRAWING = ThreadPoolExecutor(1, "drawing")  # past visits, one at a time: two questions do not draw the same one twice


def fetch(frigate, after):
    """The people tracked since a time, ended or not (Frigate's GET /api/events)."""
    out = {}
    for more in ({}, {"in_progress": 1}):
        q = urllib.parse.urlencode({"label": "person", "after": after, "limit": 1000, "include_thumbnails": 0, **more})
        with urllib.request.urlopen(f"{frigate.rstrip('/')}/api/events?{q}", timeout=20) as f:
            out.update({e["id"]: e for e in json.load(f)})
    return list(out.values())


def unsteady(frigate):
    """The cameras whose picture comes late or with gaps, as Frigate judges their last hour (its `connection_quality`,
    0.17 and later; none told by an older one). It holds a track by counting images: without images, it holds it on."""
    with urllib.request.urlopen(f"{frigate.rstrip('/')}/api/stats", timeout=20) as f:
        return {n for n, c in json.load(f).get("cameras", {}).items() if c.get("connection_quality") in ("poor", "unusable")}


def _messages(url):
    """What a WebSocket sends, message by message, until it hangs up (an OSError). The standard library has no client:
    this one listens, and answers the pings that keep the line open."""
    u = urllib.parse.urlparse(url)
    with socket.create_connection((u.hostname, u.port or (443 if u.scheme == "https" else 80)), timeout=90) as line:
        if u.scheme == "https":
            line = ssl.create_default_context().wrap_socket(line, server_hostname=u.hostname)
        with line, line.makefile("rb") as f:
            line.sendall(f"GET {u.path} HTTP/1.1\r\nHost: {u.netloc}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                         f"Sec-WebSocket-Key: {base64.b64encode(os.urandom(16)).decode()}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode())
            if b" 101 " not in (status := f.readline()):
                raise OSError(f"no live messages at {url}: {status.decode(errors='replace').strip()}")
            while f.readline().strip():
                pass

            def read(n):
                if len(data := f.read(n)) < n:
                    raise ConnectionError("Frigate hung up")
                return data
            whole = b""
            while True:
                first, size = read(2)
                data = read(size if size < 126 else int.from_bytes(read(2 if size == 126 else 8), "big"))
                kind = first & 15
                if kind == 8:
                    raise ConnectionError("Frigate hung up")
                if kind == 9:  # a ping: answered, masked as all a client sends
                    mask = os.urandom(4)
                    line.sendall(bytes([0x8A, 0x80 | len(data)]) + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))
                elif kind < 3:
                    whole += data
                    if first & 128:
                        yield whole
                        whole = b""


def hear(frigate, out, boxes, cars=None, look=None):
    """Notes the whole box of each person as Frigate tells it, in `boxes` ({id: [[[x, y, w, h], time]]}, 0 to 1 in the
    image) and in boxes.jsonl, until Frigate hangs up (an OSError). Its list of people gives the feet at each moment
    but the box of one image only; the head is needed when the feet are under the image. No image is kept.
    cars: where the boxes of the cars go (`feed.Feed`), when they are followed; they are not written.
    look: who looks at the people meanwhile (`look.Look`), when they are to be compared."""
    url = frigate.rstrip("/")
    with urllib.request.urlopen(url + "/api/config", timeout=20) as f:
        size = {n: (c["detect"]["width"], c["detect"]["height"]) for n, c in json.load(f)["cameras"].items()}
    for raw in _messages(url + "/ws"):
        try:
            m = json.loads(raw)
            if m["topic"] != "events":
                continue
            m = json.loads(m["payload"])
            e = m["after"]
            if e["label"] != "person" and (cars is None or e["label"] != "car" or e["false_positive"]) or e["camera"] not in size:
                continue
            (W, H), (x1, y1, x2, y2), t = size[e["camera"]], e["box"], e["frame_time"]
        except (ValueError, KeyError, TypeError):  # not a message known here: the next one may be
            continue
        box = [round(v, 4) for v in (x1 / W, y1 / H, (x2 - x1) / W, (y2 - y1) / H)]
        if e["label"] == "car":
            cars.take(e["id"], e["camera"], t, box, m.get("type") == "end")
            continue
        boxes.setdefault(e["id"], []).append([box, t])
        if look:
            look.told(e["camera"], e["id"], t, box, m.get("type") == "end")
        with open(os.path.join(out, "boxes.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"id": e["id"], "time": t, "box": box}) + "\n")


def heard(out, since=0):
    """The boxes kept in a folder (or in a file), from a time on."""
    boxes = {}
    try:
        with open(os.path.join(out, "boxes.jsonl") if os.path.isdir(out) else out, encoding="utf-8") as f:
            for l in map(json.loads, filter(str.strip, f)):
                if l["time"] >= since:
                    boxes.setdefault(l["id"], []).append([l["box"], l["time"]])
    except FileNotFoundError:
        if not os.path.isdir(out):
            raise
    return boxes


def boxed(events, boxes):
    """Frigate's list of people, each with the whole boxes known of them."""
    return [{**e, "data": {**(e.get("data") or {}), "boxes": list(boxes[e["id"]])}} if e["id"] in boxes else e for e in events]


def learn(known, visits):
    """What visits teach: the ways taken between two sightings, and where people were seen last."""
    for v in visits:
        known["ways"] += [([p[-2:] for p in l["points"]], l["to"] - l["from"]) for l in v["legs"] if l["kind"] == "estimated"]
        known["ends"].append(v["legs"][-1]["points"][-1][-2:])
    return known


def learned(out):
    """The ways of the journal, read at the start."""
    try:
        with open(os.path.join(out, "journal.jsonl"), encoding="utf-8") as f:
            return learn({"ways": [], "ends": []}, [json.loads(line) for line in f if line.strip()])
    except FileNotFoundError:
        return {"ways": [], "ends": []}


def supposed(known, place, s):
    """The way most often taken from where a person was lost, if it is a habit: taken `habit_times` times at least,
    and by `habit_share` of the people lost there (those not seen again count). A guess, shown as one.
    until: the seconds after which it is no longer believed, the person not being seen where it leads."""
    reach = s["habit_reach_m"]
    near, groups = [w for w in known["ways"] if math.dist(w[0][0], place) <= reach], []
    for w in near:  # the ways that lead to the same place are one habit
        for G in groups:
            if math.dist(G[0][0][-1], w[0][-1]) <= s["habit_arrival_m"]:
                G.append(w)
                break
        else:
            groups.append([w])
    G = max(groups, key=len, default=[])
    of = len(near) + sum(math.dist(e, place) <= reach for e in known["ends"])
    if len(G) < max(s["habit_times"], s["habit_share"] * of):
        return None
    points, seconds = sorted(G, key=lambda w: w[1])[len(G) // 2]  # the one of ordinary duration
    return {"points": points, "seconds": round(seconds), "times": len(G), "of": of, "until": round(s["habit_late"] * max(w[1] for w in G))}


def _along(P, part):
    """The point at this part (0 to 1) of the length of a line."""
    left = part * sum(math.dist(a, b) for a, b in zip(P, P[1:]))
    for a, b in zip(P, P[1:]):
        d = math.dist(a, b)
        if left <= d and d:
            return [a[0] + (b[0] - a[0]) * left / d, a[1] + (b[1] - a[1]) * left / d]
        left -= d
    return P[-1]


def _walked(g, a, b):
    """The way drawn from a place to another: straight when nothing closed is on the line, else around it on the
    ground. What is drawn never goes through what cannot be walked: that is what the plan is for."""
    n = max(1, int(math.dist(a, b) / g.step))
    cells = [g.at(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(n + 1)]
    if all(k >= 0 and g.c[k] < 2 for k in cells):
        return [list(a), list(b)]
    kept, key = engine._kept(g, "walked"), (*a, *b)
    if key not in kept:
        ways = g.between(a, b, in_view=True)
        kept[key] = [list(p[-2:]) for p in ways[0]["points"]] if ways else [list(a), list(b)]
    return kept[key]


def _timed(P, t0, t1):
    """The points of a way with the time at each, from t0 to t1, by the distance walked."""
    far = [0]
    for a, b in zip(P, P[1:]):
        far.append(far[-1] + math.dist(a, b))
    return [[round(t0 + (t1 - t0) * d / (far[-1] or 1), 2), round(x, 2), round(y, 2)] for d, (x, y) in zip(far, P)]


def _curved(g, a, b):
    """The way between two places [time, x, y, vx, vy] that turns as the paces at both ends say, instead of at a sharp
    corner; None when something closed is on it, or when it would leave the straight line by more than a step aside."""
    dt, d = b[0] - a[0], math.dist(a[1:3], b[1:3])
    n, out = int(d / g.set["drawn_step_m"]), []
    for i in range(1, n):
        f = i / n
        at = [(1 + 2 * f) * (1 - f) ** 2 * p + f * (1 - f) ** 2 * dt * v + f * f * (3 - 2 * f) * q - f * f * (1 - f) * dt * w
              for p, v, q, w in ((a[1], a[3], b[1], b[3]), (a[2], a[4], b[2], b[4]))]
        k = g.at(*at)
        if k < 0 or g.c[k] >= 2 or math.dist(at, (a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f)) > d / 4:
            return None
        out.append([round(a[0] + dt * f, 2), round(at[0], 2), round(at[1], 2)])
    return out


def _leg(g, l):
    """A leg as the map draws it: where the person was seen, steadied, on ground one can stand on and by ways one
    can walk, with the times; or the way estimated, with when."""
    if l["kind"] != "seen":
        return {"kind": "estimated", "from": l["from"], "to": l["to"], "points": l["points"]}
    kept, key = engine._kept(g, "legs"), (len(l["points"]), *l["points"][0], *l["points"][-1])
    if key not in kept:
        P = []
        for t, x, y, _, vx, vy in engine.smooth(l["points"], {**g.set, "sighting_noise_m": g.set["drawn_noise_m"]}):
            k = g.free(x, y)  # steadied into a wall: back onto the ground
            P.append([t, *((x, y) if k in (None, g.at(x, y)) else g.xy(k)), vx, vy])
        out, bends = [[round(v, 2) for v in P[0][:3]]], set()
        for a, b in zip(P, P[1:]):
            way = _timed(_walked(g, a[1:3], b[1:3]), a[0], b[0])[1:]
            bend = len(way) == 1 and _curved(g, a, b) or []
            bends |= {p[0] for p in bend}
            out += bend + way
        kept[key] = out, bends
    return {"kind": "seen", "points": kept[key][0], "bends": kept[key][1]}  # bends: the times of the points nobody was seen at


def _trail(g, legs, doors=()):
    """The legs of a visit as the map draws them. Nothing drawn goes through what cannot be walked; and a visit that
    came out by a door, or went in by one, is drawn from that door and to it: a stretch in dots, as a way estimated,
    for no camera saw it. A drawing only: the places seen, the journal and the measures are left as they are."""
    out = []
    for l in legs:
        new = _leg(g, l)
        if out and out[-1]["kind"] == new["kind"] == "seen":  # two pieces joined with no way estimated between them
            a, b = out[-1]["points"][-1], new["points"][0]
            if math.dist(a[1:], b[1:]) > g.step:  # closer, the two lines touch
                out.append({"kind": "estimated", "from": a[0], "to": b[0], "points": _walked(g, a[1:], b[1:])})
        out.append(new)
    for a, b in zip(out, out[1:]):  # a way estimated goes from where the line before it ends to where the next begins
        if a["kind"] != b["kind"]:
            i, seen, way = (-1, a, b) if a["kind"] == "seen" else (0, b, a)
            j, end = (0, seen["points"][-1][1:]) if i else (-1, seen["points"][0][1:])
            rest = way["points"][1:] if i else way["points"][:-1]
            near = _walked(g, end, rest[j]) if i else _walked(g, rest[j], end)
            way["points"] = near + rest[1:] if i else rest[:-1] + near
    if not out or out[0]["kind"] != "seen" or out[-1]["kind"] != "seen":
        return out
    at = {p["id"]: (p["x"], p["y"]) for p in g.passages}

    def stretch(direction, place):  # between the door and the first or last place, when they are believed to have gone through it
        t, x, y = place
        door = next((d for d in doors if d["direction"] == direction and abs(d["time"] - t) < .01 and d.get("towards") and d["door"] in at), None)
        if not door:
            return []
        way = _walked(g, at[door["door"]], (x, y)) if direction == "out" else _walked(g, (x, y), at[door["door"]])
        took = sum(math.dist(a, b) for a, b in zip(way, way[1:])) / g.set["walk_speed_m_s"]
        return [{"kind": "estimated", "from": round(t - took if direction == "out" else t, 2), "to": round(t if direction == "out" else t + took, 2), "points": way}]
    return stretch("out", out[0]["points"][0]) + out + stretch("in", out[-1]["points"][-1])


def _past_cars(g, points, parked, bends=()):
    """A way ([[x, y]], or [[time, x, y]]) that goes around the cars parked meanwhile. A place a little in the side of a
    car (`car_side_m`) is beside it: a car and a person are each some decimetres off. Deeper, they sit in it, and the way
    leads there. No way around that is not much longer: it is left as it was."""
    if not parked:
        return points
    kept, key = engine._kept(g, "past cars"), (*(tuple(p) for p in points), *((c["x"], c["y"], c["axis_deg"]) for c in parked))
    if key in kept:
        return kept[key]
    length, width, r = g.set["car_length_m"], g.set["car_width_m"], g.set["person_radius_m"]
    body = lambda c, m: set(g.filled(outline({"form": "rectangle", "x": c["x"], "y": c["y"], "length_m": length + 2 * m, "width_m": width + 2 * m, "angle_deg": c["axis_deg"]})))
    bodies, wide = [body(c, 0) for c in parked], [body(c, r) for c in parked]

    def side(c, x, y):
        """How deep in a car a place is (below 0: beside it), and the closest place beside it."""
        a = math.radians(c["axis_deg"])
        u, v = (x - c["x"]) * math.cos(a) + (y - c["y"]) * math.sin(a), (y - c["y"]) * math.cos(a) - (x - c["x"]) * math.sin(a)
        deep, along = min((length / 2 - abs(u), True), (width / 2 - abs(v), False))
        out = deep + g.step
        u, v = (u + math.copysign(out, u), v) if along else (u, v + math.copysign(out, v))
        return deep, (c["x"] + u * math.cos(a) - v * math.sin(a), c["y"] + u * math.sin(a) + v * math.cos(a))

    def beside(p):
        for c in parked:
            deep, q = side(c, *p[-2:])
            if 0 < deep <= g.set["car_side_m"] and g.standable(g.at(*q)):
                return [*p[:-2], *(round(v, 2) for v in q)]
        return p
    # The corners of a way estimated, and the bends drawn between two places seen, are guesses: they are not kept on a car.
    guess = lambda i, p: 0 < i < len(points) - 1 and (len(p) == 2 or p[0] in bends)
    points = [p for i, p in enumerate(points) if not guess(i, p) or not any(g.at(*p[-2:]) in w for w in wide)]
    points = [beside(p) for p in points]
    out = [points[0]]
    for a, b in zip(points, points[1:]):
        p, q = a[-2:], b[-2:]
        n = max(1, int(math.dist(p, q) / g.step * 2))
        cells, ways = {g.at(p[0] + (q[0] - p[0]) * i / n, p[1] + (q[1] - p[1]) * i / n) for i in range(n + 1)}, []
        for off, m in ((wide, r), (bodies, 0)) if any(cells & w for w in bodies) else ():
            opened = lambda k, c: any(math.dist(g.xy(k), e) <= max(0, side(c, *e)[0] + m) + 2 * g.step for e in (p, q))
            if L := g.around(p, q, {k for c, w in zip(parked, off) for k in w if not opened(k, c)}, length + width):
                # Too narrow for the width of a person, as their places tell it: taken rather than a long way round.
                ways.append((sum(map(math.dist, L, L[1:])) + (0 if m else width), L))
        way = min(ways, default=(0, None))[1]
        way = [p, *way[1:-1], q] if way else [p, q]
        out += _timed(way, a[0], b[0])[1:-1] + [b] if len(a) == 3 else [[round(v, 2) for v in w] for w in way[1:-1]] + [b]
    kept[key] = out
    return out


def _drawn(g, legs, doors=(), parked=()):
    """`_trail`, around the cars that were parked there at that time."""
    during = lambda t0, t1: [r for r in parked if r["start"] <= t1 and (r["end"] is None or r["end"] >= t0)]
    span = lambda l: (l["points"][0][0], l["points"][-1][0]) if l["kind"] == "seen" else (l["from"], l["to"])
    return [{**{k: v for k, v in l.items() if k != "bends"}, "points": _past_cars(g, l["points"], during(*span(l)), l.get("bends", ()))} for l in _trail(g, legs, doors)]


def cycle(g, events, now, out, written, skip=(), known=None, cars=None, look=None, unsteady=()):
    """One look: writes the live state, adds the visits that ended to the journal. Returns both.
    known: what the journal taught (`learned`); the visits that end here are added to it.
    cars: the cars on the site now (`cars.look`), None when they are not followed; who gets in one or out of it is told on them.
    look: how unlike two people look (`look.Look`), when they are to be compared.
    unsteady: the cameras of Frigate whose picture comes late or with gaps (`unsteady`)."""
    parked, cars = None if cars is None else [r for r in carlib.known(g, out, now) if r["kind"] == "parked"], cars or []
    if look:
        events = look.follow(events, skip)
    V, parked = engine.run(g, events, skip, parked, look)["visits"], parked or []
    gone = g.set["link_seconds"]
    unsteady = {c["id"] for c in g.site["cameras"] if c.get("frigate", c["id"]) in unsteady}
    tracked = {e["id"] for e in events if not e.get("end_time")}  # still in the image, even without a new place: standing still
    told = {e["id"]: max((q[1] for q in (e.get("data") or {}).get("path_data") or []), default=0) for e in events}  # the last sighting Frigate gave
    people, away = [], {v["id"]: 0 if tracked & set(v["tracks"]) else max(0, now - v["end"]) for v in V}
    inside, got_out, waiting = carlib.aboard(g, cars, V, away, now)
    for v in V:
        unseen = away[v["id"]]
        if v["id"] in inside:
            continue  # in a car that moved off: the car is their dot
        door = v["doors"][-1] if v["doors"] else {}
        if unseen > gone or unseen > g.set["indoors_seconds"] and (door.get("home") and (door.get("towards") or door.get("unseen")) or door.get("vehicle") and v["id"] not in waiting) and door["direction"] == "in" and door["time"] == v["end"]:
            continue  # gone, gone in a home (there nobody is followed), or left with what was parked
        if unseen and v.get("taken_up") is not None:
            continue  # cut from someone found since, who may be them going on: one of those shown, not one more
        seen = v["legs"][-1]
        last = engine.smooth(seen["points"], g.set)[-1]
        x, y, way = last[1], last[2], unseen and known and supposed(known, last[1:3], g.set)
        if way and unseen > way["until"]:
            way = None  # overdue: they did not take it
        if way:
            way = {**way, "points": _past_cars(g, way["points"], [r for r in parked if r["end"] is None])}
        if way:  # they walk the supposed way, then wait at its end: a guess, the doubt grows all the same
            x, y = _along(way["points"], min(1, unseen / max(way["seconds"], 1)))
        # The doubt starts at the last place, even while Frigate holds the track: it keeps one a few seconds after
        # losing a person (`overlap_seconds`). Held longer with no sighting at all since, they stand still in the
        # image, no farther than a camera places one person twice (`join_distance_m`); with sightings the engine
        # left out (feet hidden), they move and where is not known. Nor is it when the picture of the camera stalls:
        # Frigate holds the track for want of images, and the person may be anywhere by now.
        around, sight = engine.radius(last, max(0, now - v["end"]), g.set), now if tracked & set(v["tracks"]) else v["end"]
        if sight - v["end"] > g.set["overlap_seconds"] and max((told.get(i, 0) for i in v["tracks"]), default=0) <= v["end"]:
            if seen["camera"] in unsteady:
                sight = v["end"]
            else:
                around = min(around, g.set["join_distance_m"])
        people.append({"id": v["id"], "name": v["name"], "x": round(x, 2), "y": round(y, 2), "radius_m": round(around, 1),
                       "camera": seen["camera"], "since": v["start"], "last_seen": sight, "doors": v["doors"],
                       "trail": _drawn(g, v["legs"], v["doors"], parked), **({"supposed": way} if way else {}), **({"from_car": got_out[v["id"]]} if v["id"] in got_out else {})})
    # A visit is known by its tracks: when its first ones are too old to be read, what is left is not another visit.
    ended = [v for v in V if now - v["end"] > gone and not (written | tracked) & set(v["tracks"])]
    if ended:
        with open(os.path.join(out, "journal.jsonl"), "a", encoding="utf-8") as f:
            f.writelines(json.dumps(v, ensure_ascii=False) + "\n" for v in ended)
        with open(os.path.join(out, "journal.txt"), "a", encoding="utf-8") as f:
            f.writelines(line + "\n" for line in engine.journal(ended, g))
        written.update(t for v in ended for t in v["tracks"])
        if known:
            learn(known, ended)
    if people:  # places and times only, as everything kept here
        with open(os.path.join(out, "shown.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"time": now, "people": [{"id": p["id"], "x": p["x"], "y": p["y"], "radius_m": p["radius_m"], "unseen": round(now - p["last_seen"], 1), "supposed": "supposed" in p} for p in people]}) + "\n")
    tmp = os.path.join(out, "live.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"time": now, "people": people, "cars": carlib.shown(g, cars)}, f, ensure_ascii=False)
    os.replace(tmp, os.path.join(out, "live.json"))  # a reader never sees half a file
    return people, ended


def forget(out, days, now):
    """Drops from the journal and from what the map showed all that is older than the days kept: who came when is
    not to be held for ever."""
    since = now - days * 86400
    when = {"journal.jsonl": lambda l: json.loads(l)["end"], "shown.jsonl": lambda l: json.loads(l)["time"], "boxes.jsonl": lambda l: json.loads(l)["time"], "cars.jsonl": lambda l: json.loads(l)["end"],
            "journal.txt": lambda l: time.mktime(time.strptime(l[:19], "%Y-%m-%d %H:%M:%S"))}
    for name, at in when.items():
        path = os.path.join(out, name)
        try:
            with open(path, encoding="utf-8") as f:
                lines = [l for l in f if l.strip()]
        except FileNotFoundError:
            continue
        def recent(l):  # a line that cannot be dated is dropped: it must not hold the others for ever
            try:
                return at(l) >= since
            except (ValueError, KeyError, TypeError):
                return False
        kept = [l for l in lines if recent(l)]
        if len(kept) < len(lines):
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                f.writelines(kept)
            os.replace(path + ".tmp", path)  # a reader never sees half a file


def already(out):
    """The tracks of the visits a journal holds, so that a restart writes none twice."""
    try:
        with open(os.path.join(out, "journal.jsonl"), encoding="utf-8") as f:
            return {t for line in f if line.strip() for t in json.loads(line)["tracks"]}
    except FileNotFoundError:
        return set()


def plan(g):
    """What the map draws under the people: the shapes of the plan, its openings and its cameras."""
    s = g.site
    street = {e["id"] for e in s["elements"] if e["does"] == "ground" and (z := [g.zone.get(k) for k in g.filled(outline(e["shape"]))]) and 2 * sum(q in g.away for q in z) > len(z)}
    X, Y = zip(*[g.xy(k) for k, z in g.zone.items() if z not in g.away] or [(0, 0), (s["extent"]["width_m"], s["extent"]["height_m"])])
    return {"view": [round(v, 2) for v in (min(X), min(Y), max(X), max(Y))], "closest_m": g.set["map_closest_m"], "replay_seconds": g.set["replay_seconds"], "replay_car_times": g.set["replay_car_times"],  # view: the grounds, without the street beyond a gate
            "width_m": s["extent"]["width_m"], "height_m": s["extent"]["height_m"], "poll_seconds": g.set["poll_seconds"], "max_speed_m_s": g.set["max_speed_m_s"],
            "car": [g.set["car_length_m"], g.set["car_width_m"]],
            "parked": {e["id"]: e["name"] for e in s["elements"] if e["does"] == "movable"}, "gone_seconds": g.set["link_seconds"],
            "elements": [{"name": e["name"], "does": e["does"], "look": e["look"], "thing": e.get("thing"), "crown": "crown" in e and {"points": outline(e["crown"]), "round": e["crown"]["form"] == "ellipse"}, "home": e.get("home", False), "beyond": e["id"] in street, "round": e["shape"]["form"] == "ellipse", "points": outline(e["shape"]), **({"roof": {**e["roof"], "over": outline(e["roof"].get("over", e["shape"])), "panels": [outline(p) for p in e["roof"].get("panels", [])]}} if "roof" in e else {})} for e in s["elements"] if e["look"] != "invisible"],
            "openings": [{k: p[k] for k in ("id", "name", "x", "y", "angle_deg", "width_m")} for p in g.passages],
            "cameras": [{"id": c["id"], "name": c["name"], "frigate": c.get("frigate", c["id"]), "x": round(x, 2), "y": round(y, 2), "sees": g.sees.get(c["id"], [])}
                        for c in s["cameras"] for x, y in [g._eye(c, "camera_drawn_reach_m", "camera_drawn_out_m")]]}


def _key(m):
    """A visit, or a passage of a car, whose id is that of the car."""
    return m["id"] if "legs" in m else f"{m['kind']} {m['id']} {m['start']}"


def _beside(g, v, r, seen=False):
    """Whether a visit began beside a car that had just stopped, or ended beside one that then left; `seen`: by where they
    were seen alone, not by what the journal says of the area."""
    s = g.set
    first, last, car = v["legs"][0]["points"][0], v["legs"][-1]["points"][-1], r["path"][0][1:]
    near = lambda p, x, y, axis: carlib.apart({"home": None, "x": x, "y": y, "axis_deg": axis}, *p[1:3], [s[k] for k in ("car_length_m", "car_width_m")]) <= s["vehicle_reach_m"]
    told = lambda way: not seen and any(d.get("vehicle") and d["direction"] == way for d in v["doors"])  # the journal already says they came or went among the cars
    return (r["kind"] == "in" and 0 <= v["start"] - r["end"] <= s["scene_seconds"] and (told("out") or near(first, r["x"], r["y"], r["axis_deg"]))
            or r["kind"] == "out" and 0 <= r["start"] - v["end"] <= s["link_seconds"] and (told("in") or near(last, *car)))


def driving(g, V, r):
    """The names of those in a car that left (None: not known): who was lost beside it (`engine`), else as it was told live."""
    return [v["name"] for v in V if r["kind"] == "out" and _beside(g, v, r, seen=True)] or r["people"]


def scenes(g, V, runs):
    """What is played again together: the visits and the passages of cars (`runs`) that were there at the same time, and
    who was beside a car just after it stopped or before it left. That is where they were, not proof of who was in it.
    Gives, for the key of each, the key and the start of the first of its scene."""
    s, S = g.set, []

    def together(a, b):
        return a["start"] <= b["end"] and b["start"] <= a["end"] or any("legs" in v and "path" in r and _beside(g, v, r) for v, r in ((a, b), (b, a)))
    for m in sorted([*V, *runs], key=lambda m: m["start"]):
        start, end, of = m["start"], m["end"], [m]
        for old in [q for q in S[-50:] if q[1] >= m["start"] - s["link_seconds"] and any(together(m, o) for o in q[2])]:
            a, b = min(start, old[0]), max(end, old[1])
            if b - a <= max(s["scene_max_seconds"], end - start, old[1] - old[0]):
                S.remove(old)
                start, end, of = a, b, old[2] + of
        S.append((start, end, of))
    return {_key(m): (_key(min(of, key=lambda m: m["start"])), start) for start, _, of in S for m in of}


def clips(g, scene):
    """The recordings to ask Frigate for, to see a scene again: which camera, from when to when, in the order they saw
    it. A visit tells the camera of each of its legs; a passage of a car does not: those that see the places it went by."""
    s, by, out = g.set, {c["id"]: [] for c in g.site["cameras"]}, []
    for m in scene:
        for camera, a, b in ([(l["camera"], l["points"][0][0], l["points"][-1][0]) for l in m["legs"] if l["kind"] == "seen"] if "legs" in m
                             else [(c, q[0], q[0]) for q in m["path"] for c in g.seen.get(g.at(*q[1:3]), ())]):
            if camera in by:  # else one the site no longer has
                by[camera].append([math.floor(a - s["clip_margin_seconds"]), math.ceil(b + s["clip_margin_seconds"])])
    for camera, spans in by.items():
        one = []
        for a, b in sorted(spans):
            if one and a - one[-1][1] <= s["clip_join_seconds"]:
                one[-1][1] = max(one[-1][1], b)
            else:
                one.append([a, b])
        out += [{"camera": camera, "from": t, "to": min(b, t + s["clip_seconds"])} for a, b in one for t in range(a, b, int(s["clip_seconds"]))]
    return sorted(out, key=lambda c: c["from"])


def _journal(out):
    V = []
    with contextlib.suppress(FileNotFoundError), open(os.path.join(out, "journal.jsonl"), encoding="utf-8") as f:
        for line in f:
            with contextlib.suppress(ValueError):  # a line being written
                V.append(json.loads(line))
    return V


def told_again(live, again, s):
    """The visits of the journal, those read again (`reread`) in the place of the live ones. One who was seen live where
    nobody was found again stays: better told twice over than lost."""
    spans = [(leg["camera"], leg["points"][0][0], leg["points"][-1][0]) for v in again for leg in v["legs"] if leg["kind"] == "seen"]
    found = lambda leg: any(c == leg["camera"] and a - s["reread_name_seconds"] <= leg["points"][-1][0] and leg["points"][0][0] <= b + s["reread_name_seconds"] for c, a, b in spans)
    return again + [v for v in live if not any(found(leg) for leg in v["legs"] if leg["kind"] == "seen")]


def visits(g, out, before=math.inf, again=None):
    """The visits of the journal that started before a time, the latest first, with their trail as the live map draws it.
    Drawing one for the first time can take a while: what is not drawn within `journal_seconds` is left to the next
    question, which starts from the last one given (`more`). None in time: none given, the drawing goes on meanwhile.
    cars: what is known of the cars back to the last visit given (`cars.past`); all of it when no visit is left.
    scene: the same for all that is played again together (`scenes`); a scene is not cut between two answers.
    clips: for each scene, the recordings that show it (`clips`).
    again: the folder of `reread`, whose visits are shown in the place of the live ones."""
    V = told_again(_journal(out), _journal(again), g.set) if again else _journal(out)
    now = time.time()
    known = carlib.known(g, out, now)
    runs, parked = [r for r in known if r.get("path")], [r for r in known if r["kind"] == "parked"]
    scene, of = scenes(g, V, runs), {}
    for m in [*V, *runs]:
        of.setdefault(scene[_key(m)][0], []).append(m)
    everyone, V = V, [v for v in V if v["start"] < before]
    V.sort(key=lambda v: -v["start"])
    most = g.set["journal_visits"]
    while most < len(V) and scene[V[most]["id"]] in {scene[v["id"]] for v in V[:most]}:
        most += 1
    told, end = [], time.monotonic() + g.set["journal_seconds"]
    for v in V[:most]:
        drawing = DRAWING.submit(_drawn, g, v["legs"], v["doors"], parked)
        try:
            trail = drawing.result(max(0, end - time.monotonic()))
        except TimeoutError:
            drawing.cancel()  # not begun, behind another one: whoever asks again puts it back
            break
        told.append({**{k: v[k] for k in ("id", "name", "start", "end")}, "scene": scene[v["id"]][0], "doors": [{k: d[k] for k in ("door", "direction")} for d in v["doors"]], "trail": trail})
    more = len(V) > len(told)
    since = min((scene[v["id"]][1] for v in told), default=before) if more else -math.inf  # a car that came in just before is with who got out of it
    cars, older = carlib.past(g, out, since, before, now)
    cars = [{**r, "scene": scene[_key(r)][0], "people": driving(g, everyone, r)} if r.get("path") else r for r in cars]
    return {"visits": told, "more": more, "cars": cars, "more_cars": older, "clips": {k: clips(g, of[k]) for k in {m["scene"] for m in [*told, *cars] if "scene" in m}}}


def _asked_by_address(host, names):
    """A page of another site can reach this one through a name that resolves here, and read the plan with the
    reader's browser. Such a page cannot ask by address: only an address, localhost or a name given is answered."""
    host = host.rsplit(":", 1)[0] if host.count(":") == 1 or host.startswith("[") else host
    host = host.strip("[]").lower()
    if host == "localhost" or host in names:
        return True
    try:
        return bool(ipaddress.ip_address(host))
    except ValueError:
        return False


def pictured(path):
    """The picture of the site seen from right above, as the page takes it: written in the plan, for a page that may load nothing."""
    kind = mimetypes.guess_type(path, strict=False)[0] or ""
    if not kind.startswith("image/"):
        raise ValueError(f"{path}: not the name of a picture (.webp, .png, .jpg)")
    return f"data:{kind};base64,{base64.b64encode(Path(path).read_bytes()).decode()}"


def server(g, out, host, port, names=(), picture=None, again=None):
    """The live map: the page, the plan, and what `cycle` wrote. It answers GET only and changes nothing.
    names: the names it can be asked by, besides an address (a reverse proxy in front of it).
    picture: the file shown instead of the shapes of the plan."""
    drawn = json.dumps({**plan(g), **({"picture": pictured(picture)} if picture else {})}, ensure_ascii=False).encode()

    class Map(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if not _asked_by_address(self.headers.get("Host", ""), names):
                return self.send_error(403, "open the map by its address, or start it with --map-name")
            kind, (path, _, asked) = "application/json", self.path.partition("?")
            if self.path == "/":
                body, kind = PAGE.read_bytes(), "text/html"
            elif self.path == "/api/plan":
                body = drawn
            elif self.path == "/api/live":
                try:
                    body = Path(out, "live.json").read_bytes()
                except FileNotFoundError:
                    body = b'{"time": 0, "people": [], "cars": []}'
            elif path == "/api/journal":
                try:
                    before = float(urllib.parse.parse_qs(asked).get("before", ["inf"])[0])
                except ValueError:
                    return self.send_error(400, "before: a time in seconds")
                body = json.dumps(visits(g, out, before, again), ensure_ascii=False).encode()
            else:
                return self.send_error(404)
            self.send_response(200)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

    return ThreadingHTTPServer((host, port), Map)


def rehearse(g, events, out, skip=()):
    """An export of Frigate's tracked objects, look by look, as if it happened now: at each look, only what Frigate
    knew by then. Writes what `run` would have written, to see and judge the live map without waiting for people."""
    os.makedirs(out, exist_ok=True)
    s, written, known = g.set, already(out), learned(out)
    first = lambda e: e["data"]["path_data"][0][1]  # Frigate may track someone a while before it places them
    events = sorted((e for e in events if (e.get("data") or {}).get("path_data")), key=first)
    last = lambda e: max(e.get("end_time") or 0, e["data"]["path_data"][-1][1])
    now, end = (first(events[0]), max(map(last, events)) + s["link_seconds"] + s["poll_seconds"]) if events else (0, 0)
    while now <= end:
        then = [{**e, "end_time": e.get("end_time") if (e.get("end_time") or now + 1) <= now else None, "data": {**e["data"], **{k: [q for q in e["data"][k] if q[1] <= now] for k in ("path_data", "boxes") if k in e["data"]}}}
                for e in events if now - s["window_seconds"] <= e["start_time"] <= now and e["data"]["path_data"][0][1] <= now]
        if any(last(e) >= now - s["link_seconds"] - 2 * s["poll_seconds"] for e in then):
            cycle(g, then, now, out, written, skip, known)
            now += s["poll_seconds"]
        else:  # nobody around: on to the next person
            now = min((first(e) for e in events if first(e) > now), default=end + 1)


def _truth(v, t):
    """Where the journal says a person was at a moment: (x, y, seen or estimated), or None outside the visit."""
    for l in v["legs"]:
        if l["from"] <= t <= l["to"]:
            if l["kind"] == "estimated":
                return (*_along([p[-2:] for p in l["points"]], (t - l["from"]) / max(l["to"] - l["from"], 1e-9)), "estimated")
            P = l["points"]
            b = next((i for i, p in enumerate(P) if p[0] >= t), len(P) - 1)
            a = max(0, b - 1)
            f = (t - P[a][0]) / (P[b][0] - P[a][0]) if P[b][0] > P[a][0] else 0
            return P[a][1] + (P[b][1] - P[a][1]) * f, P[a][2] + (P[b][2] - P[a][2]) * f, "seen"
    return None


def quality(out, settings=SETTINGS):
    """How good the live map was, judged afterwards: for each look, how far each dot was from where the journal
    now says the person was. While a camera saw them; while unseen between two sightings (the journal's place is
    then an estimate too); and how long a dot stayed after the last sighting. Also how often a way was supposed.

    back: the one measure that owes nothing to an estimate. Each time a person was not placed for
    `quality_gap_seconds` or more between two sightings, by the same camera or another: how far the last dot shown
    was from where they were seen again (and how often within `quality_close_m`); how far a dot left where they
    were lost would have been; whether the circle held them, and how wide it was. By how long they were not placed:
    up to `quality_short_seconds`, up to `quality_long_seconds`, longer."""
    by = {}
    with open(os.path.join(out, "journal.jsonl"), encoding="utf-8") as f:
        V = [json.loads(line) for line in f if line.strip()]
    for v in V:
        by.update({t: v for t in v["tracks"]})
    gaps, after, judged, supposed = {"seen": [], "unseen": []}, [], set(), {"seen": 0, "unseen": 0}
    try:
        with open(os.path.join(out, "shown.jsonl"), encoding="utf-8") as f:
            looks = [json.loads(line) for line in f if line.strip()]
    except FileNotFoundError:
        looks = []
    for look in looks:
        for p in look["people"]:
            v = by.get(p["id"])
            if not v:
                continue  # still on the site, or a visit not written yet
            judged.add(v["id"])
            at = _truth(v, look["time"])
            if at is None:
                if look["time"] > v["end"]:
                    after.append((v["id"], look["time"] - v["end"]))
                continue
            kind = "seen" if at[2] == "seen" else "unseen"
            gaps[kind].append(math.dist(at[:2], (p["x"], p["y"])))
            supposed[kind] += p["supposed"]
    shown = {}
    for look in looks:
        for p in look["people"]:
            if p["id"] in by:
                shown.setdefault(by[p["id"]]["id"], []).append((look["time"], p["x"], p["y"], p["radius_m"]))
    least, close = settings["quality_gap_seconds"], settings["quality_close_m"]
    back = []  # seconds not placed, the dot to where they were seen again, where they were lost to there, the circle
    for v in V:
        seen = [l for l in v["legs"] if l["kind"] == "seen"]
        for a, b in zip(seen, seen[1:]):
            lost, found = a["points"][-1], b["points"][0]
            dots = [d for d in shown.get(v["id"], []) if lost[0] < d[0] <= found[0]] if found[0] - lost[0] >= least else []
            if dots:
                back.append((found[0] - lost[0], math.dist(dots[-1][1:3], found[1:3]), math.dist(lost[1:3], found[1:3]), dots[-1][3]))
    at = lambda L, f: round(sorted(L)[int(f * (len(L) - 1))], 1)

    def span(lo, hi):
        B = [b for b in back if lo <= b[0] < hi]
        return {"from_s": lo, "to_s": hi if hi < math.inf else None, "times": len(B),
                **({"median_m": at([b[1] for b in B], .5), "nine_in_ten_m": at([b[1] for b in B], .9), "close": round(sum(b[1] <= close for b in B) / len(B), 2),
                    "stayed_median_m": at([b[2] for b in B], .5), "stayed_nine_in_ten_m": at([b[2] for b in B], .9),
                    "in_circle": round(sum(b[1] <= b[3] for b in B) / len(B), 2), "radius_median_m": at([b[3] for b in B], .5)} if B else {})}
    edges = [least, settings["quality_short_seconds"], settings["quality_long_seconds"], math.inf]
    longest = {}
    for i, s in after:
        longest[i] = max(longest.get(i, 0), s)
    part = lambda L: {"looks": len(L), "median_m": round(sorted(L)[len(L) // 2], 1) if L else None, "nine_in_ten_m": round(sorted(L)[int(.9 * (len(L) - 1))], 1) if L else None}
    return {"visits": len(judged), "seen": part(gaps["seen"]), "unseen": {**part(gaps["unseen"]), "supposed_looks": supposed["unseen"]},
            "after_seconds": round(sorted(longest.values())[len(longest) // 2]) if longest else 0,
            "back": {"close_m": close, "all": span(least, math.inf), "spans": [span(lo, hi) for lo, hi in zip(edges, edges[1:])]}}


def report(q):
    """The quality of the live map, in a few lines."""
    line = lambda name, p: f"{name}: {p['looks']} looks" + (f", the dot {p['median_m']} m from the person (median), under {p['nine_in_ten_m']} m nine times out of ten" if p["looks"] else "")
    return "\n".join([f"{q['visits']} visits judged against the journal",
                      line("seen by a camera", q["seen"]),
                      line("unseen between two sightings (against the estimated way)", q["unseen"]) + f"; a way was supposed at {q['unseen']['supposed_looks']} of these looks",
                      f"after the last sighting, a dot stayed {q['after_seconds']} s (median)",
                      *(f"not placed for {s['from_s']} s" + (f" to {s['to_s']} s" if s["to_s"] else " or more") + f", {s['times']} times: seen again {s['median_m']} m from the dot (median), "
                        f"under {s['nine_in_ten_m']} m nine times out of ten, within {q['back']['close_m']} m {round(100 * s['close'])} % of the times; a dot left where they were lost: "
                        f"{s['stayed_median_m']} m, under {s['stayed_nine_in_ten_m']} m; in the circle {round(100 * s['in_circle'])} % of the times, its radius {s['radius_median_m']} m (median)"
                        for s in [q["back"]["all"], *q["back"]["spans"]] if s["times"])])


def tint(g, frigate, state, now, people=()):
    """The colour and the nose of the parked cars that have none yet, one car at a look: read from the image of the
    moment, of which only three numbers and an angle are kept.
    people: those on the site now. Not from a camera that sees one of them: they may stand before the car."""
    name = {c["id"]: c.get("frigate", c["id"]) for c in g.site["cameras"]}
    busy = {p["camera"] for p in people if now - p["last_seen"] <= g.set["overlap_seconds"]}
    car = next((c for c in state if not c["moving"] and c.get("box") and (len(c.get("shades", ())) < g.set["car_colour_times"] or c["stood"] and not carlib.settled(g, c) and carlib.end_seen(g, c))
                and c["last_seen"] == now and now - c.get("looked", 0) > 60 and c["camera"] not in busy), None)
    if car:
        car["looked"] = now
        with urllib.request.urlopen(f"{frigate.rstrip('/')}/api/{urllib.parse.quote(name[car['camera']])}/latest.png?height=180", timeout=20) as f:
            carlib.told(g, car, carlib.pixels(f.read()))


def run(g, frigate, out, skip=(), listen=None, names=(), cars=False, look=None, picture=None, again=None):
    os.makedirs(out, exist_ok=True)
    feed, state = Feed(g.set["link_seconds"]) if cars else None, carlib.kept(out) if cars else []
    if listen:
        s = server(g, out, *listen, names, picture, again)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        print(f"live map: http://{listen[0]}:{s.server_port}", flush=True)
    day = None
    try:  # before the journal is read: a line cut short by a stop is dropped with what is too old
        forget(out, g.set["keep_days"], time.time())
        day = time.strftime("%j")
    except OSError as e:
        print(time.strftime("%Y-%m-%d %H:%M:%S"), "nothing forgotten:", e, flush=True)
    written, known, before = already(out), learned(out), None
    print(f"watching {frigate}, writing to {out}; {len(known['ends'])} visits already in the journal, {len(known['ways'])} ways learned", flush=True)
    boxes = heard(out, time.time() - g.set["window_seconds"])
    if listen:  # the first drawing measures the ways from each door, once: not while someone waits for it
        threading.Thread(target=visits, args=(g, out, math.inf, again), daemon=True).start()

    def ears():
        while True:
            try:
                hear(frigate, out, boxes, feed, look)
            except Exception as e:  # without the boxes, feet under the image are placed halfway: the watch goes on
                print(time.strftime("%Y-%m-%d %H:%M:%S"), "listening again soon:", e, flush=True)
            if feed:
                feed.cut()
            time.sleep(g.set["listen_again_seconds"])
    threading.Thread(target=ears, daemon=True).start()
    while True:
        try:
            now = time.time()
            for i in [i for i, b in list(boxes.items()) if b[-1][1] < now - g.set["window_seconds"]]:
                del boxes[i]
            if time.strftime("%j") != day:  # at the start, then once a day; a failure is told and tried again
                forget(out, g.set["keep_days"], now)
                day = time.strftime("%j")
            if cars:
                before_it = state[:]
                carlib.look(g, feed.now(now), now, state)
                carlib.write(out, carlib.history(g, before_it, state, now))
            people, ended = cycle(g, boxed(fetch(frigate, now - g.set["window_seconds"]), boxes), now, out, written, skip, known, state if cars else None, look, unsteady(frigate))
            if cars:
                carlib.keep(out, state)
                tint(g, frigate, state, now, people)
            if ended or len(people) != before:
                print(time.strftime("%Y-%m-%d %H:%M:%S"), f"{len(people)} on the site, {len(ended)} visits ended", flush=True)
            before = len(people)
        except Exception as e:  # Frigate restarting or unreachable must not stop the watch
            print(time.strftime("%Y-%m-%d %H:%M:%S"), "not read:", e, flush=True)
        time.sleep(g.set["poll_seconds"])
