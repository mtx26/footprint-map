"""Cars on the live map: where each stands, turned how, moving or not, of what colour, and who is in it.

A car is not placed by the bottom centre of its box as a person is: that is its nearest corner, well off its middle. A
block of the size of an ordinary car is moved on the ground until its outline in the image fills the box. One box does
not tell two headings at right angles apart: the way the car moves does, or else the parking area it stands on.
The way it goes does not tell the nose, a car can back in: an axis, 0 to 180 degrees, 0 along x. Its red rear lamps, seen
by day at the end turned to the camera or missing there, tell the nose (`nose_deg`, 0 to 360); unknown until then.
"""
import contextlib
import json
import math
import os
import statistics
import struct
import zlib

from . import drive
from .camera import Camera
from .site import fitted
from .walk import outline


def block(cam, x, y, axis, size, corners=.6):
    """The box, in the image, of a car standing there: [x0, y0, x1, y1] in pixels, or None when it is behind the camera.
    corners: the part of its width its ends keep, 1 for square ones."""
    length, width, height = size
    c, s, U = math.cos(math.radians(axis)), math.sin(math.radians(axis)), []
    for i in (-.5, .5):
        for j in (-.5, .5):
            for z, k, m in ((.15, 1, corners), (.15, .8, 1), (height, .8, .8)):  # off the ground by its wheels, its corners round; the roof is shorter than the body
                p = cam.project(x + i * k * length * c - j * m * width * s, y + i * k * length * s + j * m * width * c, z)
                if p is None:
                    return None
                U.append(p)
    u, v = [p[0] for p in U], [p[1] for p in U]
    keep = lambda a, most: max(0, min(a, most))
    return [keep(min(u), cam.W), keep(min(v), cam.H), keep(max(u), cam.W), keep(max(v), cam.H)]


def fit(cam, box, axes, size, corners=.6):
    """The place of the block that fills a box best, among these headings: (error in pixels, x, y, axis) or None."""
    p, best = cam.ground((box[0] + box[2]) / 2, box[3]), None
    if p is None:
        return None

    def off(x, y, a):
        q = block(cam, x, y, a, size, corners)
        return math.inf if q is None else sum(abs(m - n) for m, n in zip(q, box)) / 4
    away = max(p[2], .1)  # its middle is behind its nearest side
    for a in axes:
        x, y, step = p[0] + (p[0] - cam.x) / away * size[1], p[1] + (p[1] - cam.y) / away * size[1], 1.6
        e = off(x, y, a)
        while step > .03:
            n = min((off(x + i * step, y + j * step, a), x + i * step, y + j * step) for i in (-1, 0, 1) for j in (-1, 0, 1))
            if n[0] < e - 1e-6:
                e, x, y = n
            else:
                step /= 2
        if e < math.inf and (best is None or e < best[0]):
            best = (e, x, y, a)
    return best


def outer(boxes, share=.8):
    """The boxes that are not inside a bigger one: a detector often gives the front of a car beside the whole of it."""
    area = lambda b: max(0, b[2] - b[0]) * max(0, b[3] - b[1])
    common = lambda a, b: area([max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])])
    return {i for i, a in boxes.items() if not any(j != i and (area(b), j) > (area(a), i) and common(a, b) >= share * area(a) for j, b in boxes.items())}


def _place(cam, o, size):
    return fit(cam, _middle(o["boxes"]), [0, 45, 90, 135], size)


def _shared(a, b):
    """How much of the smaller of two boxes is in the other."""
    w, h = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    return max(0, w) * max(0, h) / max(1e-9, min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1])))


def _two(g, a, b, size):
    """Whether two tracks of a camera are two cars: both told of during the same time, at two places. A track Frigate
    has lost is held a few seconds, but no longer told of."""
    A, B, cam = a["boxes"], b["boxes"], _cameras(g)[a["camera"]][0]
    if a["camera"] != b["camera"] or A[-1][0] <= B[0][0] or B[-1][0] <= A[0][0] or _shared(_middle(A), _middle(B)) >= .5:
        return False
    p, q = _place(cam, a, size), _place(cam, b, size)
    return bool(p and q) and math.dist(p[1:3], q[1:3]) > g.set["car_same_m"]


def _across(car, x, y):
    """A point seen from the middle of a car: how far along it, and how far across."""
    cx, cy = car.get("home") or (car["x"], car["y"])
    c, s = math.cos(math.radians(car["axis_deg"])), math.sin(math.radians(car["axis_deg"]))
    return abs((x - cx) * c + (y - cy) * s), abs(-(x - cx) * s + (y - cy) * c)


def apart(car, x, y, size):
    """How far a point is from the body of a car, where it stands or last stood."""
    u, v = _across(car, x, y)
    return math.hypot(max(0, u - size[0] / 2), max(0, v - size[1] / 2))


def hidden(g, c, feet, parked):
    """The first of these parked cars that stands between a camera and the ground where feet seem to be (x, y, distance):
    how far from the camera its body begins and ends on that line, or None when the feet are seen. What a person stands
    against does not hide them, as in `Ground.hides`; its corners are round and its roof shorter and narrower than the body,
    as in `block`, and its edge a little lower than its top: feet seen just over it are in sight."""
    size, d = _size(g), math.hypot(feet[0] - c["x"], feet[1] - c["y"])
    step = g.set["person_radius_m"]
    for r in sorted(parked, key=lambda r: math.hypot(r["x"] - c["x"], r["y"] - c["y"])):
        over, hides = [], False
        for i in range(int(d / step) + 1):
            q = i * step
            high, at = c["height_m"] * (1 - q / d) / size[2], [c[k] + (v - c[k]) * q / d for k, v in zip("xy", feet)]
            u, v = (2 * p / n for p, n in zip(_across({**r, "home": None}, *at), size))  # 1 at its ends and at its sides
            if max(u, v) <= 1:
                over.append(q)
                k = 1 - .2 * high
                hides |= high < .93 and q < d - 2 * step and max(u, v) <= k and 2 * u + v <= 2.6 * k
        if hides:
            return over[0], over[-1]
    return None


def _size(g):
    return [g.set[k] for k in ("car_length_m", "car_width_m", "car_height_m")]


def _cameras(g):
    if "cars" not in g._cache:
        g._cache["cars"] = {c.get("frigate", c["id"]): (Camera(c), c) for c in g.site["cameras"] if fitted(c)}
    return g._cache["cars"]


def _axes(g, x, y):
    """The headings a car can have where nothing told how it came: along the parking area, any other elsewhere."""
    area = g.parked.get(g.at(x, y))
    shape = next((e["shape"] for e in g.site["elements"] if e["id"] == area), {})
    if shape.get("form") != "rectangle":
        return range(0, 180, 15)
    a, long, wide = shape["angle_deg"] % 180, shape["length_m"], shape["width_m"]
    if max(long, wide) < 1.2 * min(long, wide):
        return [a, (a + 90) % 180]  # square: cars stand along either side
    return [a if long > wide else (a + 90) % 180]


def _on_site(g, x, y):
    k = g.free(x, y, g.set["snap_reach_m"])
    zone = g.zone.get(k)
    return zone is not None and zone not in g.away and zone not in g.indoors


def _in_solid(g, x, y, axis):
    """Whether a car would stand in what nobody crosses (`closed`): a woodpile under a sheet has the box of a car."""
    if "solid" not in g._cache:
        g._cache["solid"] = {k for e in g.site["elements"] if e["does"] == "closed" for k in g.filled(outline(e["shape"]))}
    length, width, _ = _size(g)
    body = set(g.filled(outline({"form": "rectangle", "x": x, "y": y, "length_m": length, "width_m": width, "angle_deg": axis})))
    return len(body & g._cache["solid"]) > g.set["car_solid_share"] * len(body)


def _on_top(cam, box, car, place, size):
    """Whether a box ends on a parked car that is closer than the place it is given: an open tailgate over its roof, or a
    car behind it whose wheels are hidden. Neither stands where the bottom of the box meets the ground."""
    b, x, y = block(cam, car["x"], car["y"], car["axis_deg"], size), (box[0] + box[2]) / 2, box[3]
    far = lambda x, y: math.dist((x, y), (cam.x, cam.y))
    return bool(b) and b[0] <= x <= b[2] and b[1] <= y <= b[3] and far(car["x"], car["y"]) < far(*place[1:3])


def look(g, objects, now, state):
    """One look: brings `state`, the list of the cars known, up to date with what the feed tells. Returns those on the
    site, the very objects of the state."""
    s, size, cams = g.set, _size(g), _cameras(g)
    for k in state:  # kept by 0.8.0, that did not note how it had turned them
        for name, v in (("guessed", True), ("turns", {}), ("off", 1e9), ("shake", 0), ("was", [k["x"], k["y"], k["axis_deg"]]), ("nose_deg", None), ("noses", [])):
            k.setdefault(name, v)
    told = {}
    for i, o in objects.items():
        if o["camera"] in cams and o["boxes"]:  # in pixels of the image the camera was fitted on, whatever size Frigate looks at
            W, H = cams[o["camera"]][0].W, cams[o["camera"]][0].H
            told[i] = {**o, "boxes": [[t, x0 * W, y0 * H, x1 * W, y1 * H] for t, x0, y0, x1, y1 in o["boxes"]]}
    for camera in {o["camera"] for o in told.values()}:  # among those still tracked: an old box hides nobody
        last = {i: o["boxes"][-1][1:] for i, o in told.items() if o["camera"] == camera and not o["ended"]}
        for i in set(last) - outer(last):
            del told[i]
    _at_their_place(g, state, told, {k: c["id"] for k, (_, c) in cams.items()})
    of = {}
    for i, o in told.items():
        cam, c = cams[o["camera"]]
        car = next((k for k in state if i in k["tracks"]), None)
        others = lambda k: [told[j] for j in k["tracks"] if j != i and j in told]
        if car and any(_two(g, o, q, size) and q["boxes"][0][0] <= o["boxes"][0][0] for q in others(car)):  # taken for another car, both are seen since
            car["tracks"].remove(i)
            if car["moving"] and car["guessed"]:
                _put_back(car)
            car = None
        if car is None:
            box = _middle(o["boxes"])
            # A part of a car that no other track tells of any more: at night a detector finds the whole of it, then its front.
            car = None if o["ended"] else next((k for k in state if k["stood"] and k.get("box") and k["camera"] == cams[o["camera"]][1]["id"]
                                                and _shared(k["box"], box) >= .8 and all(q["ended"] for q in others(k))), None)
            if car:
                car["tracks"] = [*car["tracks"], i][-20:]
        if car is None:
            p = _place(cam, o, size)
            p = p and fit(cam, box, _axes(g, p[1], p[2]), size)
            if o["ended"] or p is None or not _on_site(g, p[1], p[2]) or _in_solid(g, *p[1:4]):
                continue
            far, first = lambda k: math.dist((k["x"], k["y"]), p[1:3]), o["boxes"][-1][0]
            # A car that has not parked and is no longer placed can be this one farther on, though Frigate holds it 5 s more.
            # shortcut: of two cars that drive in one behind the other, the second can be taken for the first; look at where each goes if it happens
            silent = lambda k: first - k["path"][-1][0] if k["path"] and not k["stood"] else 0
            near = min((k for k in state if not any(_two(g, o, q, size) for q in others(k)) and far(k) <= s["car_same_m"] + (s["car_speed_m_s"] * silent(k) if silent(k) >= 1 else 0)), key=far, default=None)
            if near is None and any(k["stood"] and _on_top(cam, box, k, p, size) for k in state):
                continue  # placed once its wheels are in sight
            if near is None:
                near = {"id": i, "camera": c["id"], "x": round(p[1], 2), "y": round(p[2], 2), "axis_deg": p[3], "guessed": True, "turns": {}, "off": p[0], "shake": 0, "moving": False, "stood": False, "since": first, "last_seen": first,
                        "path": [], "tracks": [], "people": [], "colour": None, "nose_deg": None, "noses": [], "home": [p[1], p[2]]}
                state.append(near)
            elif far(near) > s["car_same_m"]:
                near["was"] = [near["x"], near["y"], near["axis_deg"]]
                near["moving"], near["moved_at"] = True, near.get("moved_at", near["path"][-1][0])
            near["tracks"] = [*near["tracks"], i][-20:]
            car = near
        of.setdefault(id(car), []).append(o)
    for car in list(state):
        mine = of.get(id(car), [])
        live = [o for o in mine if not o["ended"]]
        if live:  # the track told of last, Frigate holding a lost one 5 s; of two cameras that see it, the closest one
            fresh = max(o["boxes"][-1][0] for o in live)
            live = [o for o in live if car["stood"] or fresh - o["boxes"][-1][0] < 1]
            o = min(live, key=lambda o: math.dist((car["x"], car["y"]), (cams[o["camera"]][0].x, cams[o["camera"]][0].y)))
            if car["stood"] and car.get("box") and car["camera"] == cams[o["camera"]][1]["id"]:
                beside = [k["box"] for k in state if k is not car and k["stood"] and not k["moving"] and k["camera"] == car["camera"]]
                o["boxes"] = [b for b in o["boxes"] if not _patchy(g, car["box"], b[1:], beside)]
                if not o["boxes"]:  # still tracked, in sight in part
                    car["last_seen"] = now
                    continue
            _follow(g, car, cams[o["camera"]][0], o["boxes"], size)
            _keep_nose(car)
            car["camera"], car["last_seen"], car["box"] = cams[o["camera"]][1]["id"], now, _middle(o["boxes"])
            if not car["moving"] and now - car["since"] >= s["car_still_seconds"]:
                car["stood"] = True  # still tracked and seldom told of: Frigate says nothing of a car that does not move
        # Seen at a gate for less than a stop, then no more: it drove on, or the gate that closes was taken for it.
        brief = car["last_seen"] - car.get("halted", -math.inf) < s["car_stop_seconds"] and _gate(g, car["x"], car["y"])
        if not _on_site(g, car["x"], car["y"]) or now - car["last_seen"] > s["car_lost_seconds" if not car["stood"] else "car_stop_seconds" if brief else "car_unseen_seconds"]:
            state.remove(car)  # out by a gate or into a building; or no longer seen
        elif car["guessed"] and not car["moving"] and _in_solid(g, car["x"], car["y"], car["axis_deg"]):
            state.remove(car)  # nobody saw it come: its first box was a poor one, or the version before kept it
    parked = sorted((k for k in state if k["stood"] and not k["moving"]), key=lambda k: k["since"])
    for n, b in enumerate(parked):  # two cars do not stand in one another: the one known first stays
        a = next((k for k in parked[:n] if k in state and k["camera"] == b["camera"] and math.dist((k["x"], k["y"]), (b["x"], b["y"])) <= s["car_same_m"]
                  and _alike(k["box"], b["box"]) >= s["car_alike_share"]), None)
        if a:
            a["tracks"], a["last_seen"] = [*a["tracks"], *(i for i in b["tracks"] if i not in a["tracks"])][-20:], max(a["last_seen"], b["last_seen"])
            state.remove(b)
    return state[:]


def _alike(a, b):
    """How much of the two boxes together is in both: 1 the same box."""
    w, h = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    both = max(0, w) * max(0, h)
    return both / max(1e-9, (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - both)


def _at_their_place(g, state, told, camera):
    """A parked car is known by its place in the image, not by its track: a detector hands the track of one car to the one
    beside it, for a blink by day, for hours at night. A track is that of the parked car whose box it has now; what it told
    before of another one is left out."""
    parked = [k for k in state if k["stood"] and not k["moving"] and k.get("box")]
    for i, o in told.items():
        car = next((k for k in state if i in k["tracks"]), None)
        if car and car["moving"]:
            continue
        near = [k for k in parked if k["camera"] == camera[o["camera"]]]
        at = [max(((_alike(k["box"], b[1:]), n) for n, k in enumerate(near)), default=(0, None)) for b in o["boxes"]]
        at = [near[n] if like >= g.set["car_alike_share"] else None for like, n in at]
        known = car["path"][-1][0] if car and car["path"] else -math.inf
        last = next((k for k, b in zip(reversed(at), reversed(o["boxes"])) if k and b[0] > known), None)
        if last and last is not car:
            if car:
                car["tracks"].remove(i)
            last["tracks"] = [*last["tracks"], i][-20:]
            car = last
        if car:
            o["boxes"] = o["boxes"][max((n + 1 for n, k in enumerate(at) if k and k is not car), default=0):] or o["boxes"][-1:]


def _patchy(g, whole, box, beside):
    """Whether a box tells nothing of where a parked car stands: one that lies on another parked car as its own never does,
    drawn around both or around the other, or only what shows of it behind someone, a side or the bottom still where it was.
    Of a car that drives off, all of them move."""
    s, wide, high = g.set, whole[2] - whole[0], whole[3] - whole[1]
    if any(_covered(b, box) >= s["car_alike_share"] > _covered(b, whole) for b in beside):
        return True
    return (_shared(whole, box) >= 1 - 2 * s["car_edge_share"] and (box[2] - box[0]) * (box[3] - box[1]) < s["car_part_share"] * wide * high
            and any(abs(whole[k] - box[k]) <= s["car_edge_share"] * wide for k in (0, 2, 3)))


def _covered(a, b):
    """How much of the first box is in the second."""
    w, h = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    return max(0, w) * max(0, h) / max(1e-9, (a[2] - a[0]) * (a[3] - a[1]))


def _middle(boxes):
    """The box of a car that stands still: at night one look in two gives only a part of it. Of one that drives, the last:
    a middle one would put it back where it came from, there again after it left."""
    if _shared(boxes[-5:][0][1:], boxes[-1][1:]) < .5:
        return boxes[-1][1:]
    return [statistics.median(b[k] for b in boxes[-5:]) for k in (1, 2, 3, 4)]


def _put_back(car):
    """It had not moved: a box that changed, or another car taken for it."""
    car["moving"], (car["x"], car["y"], car["axis_deg"]) = False, car["was"]
    car["home"], car["path"] = [car["x"], car["y"]], car["path"][-1:]


def _keep_nose(car):
    """The nose follows the axis as it turns, backing or not. An axis that leaps was a wrong guess: the nose is to be read again."""
    if car["moving"]:
        car["noses"] = []  # read again where it parks
    if car["nose_deg"] is not None:
        off = (car["axis_deg"] - car["nose_deg"] + 90) % 180 - 90
        car["nose_deg"], car["noses"] = (round((car["nose_deg"] + off) % 360, 1), car["noses"]) if abs(off) <= 45 else (None, [])


def _follow(g, car, cam, boxes, size):
    s, done = g.set, car["path"][-1][0] if car["path"] else -math.inf
    for n, (t, *box) in enumerate(boxes):
        if t <= done:
            continue
        p = fit(cam, box, [car["axis_deg"]], size)
        if p is None:
            continue
        here, still = p[1:3], _middle(boxes[:n + 1])
        if not car["moving"]:
            before, now = (math.dist(q, car["home"]) for q in (car["path"][-1][1:3] if car["path"] else here, here))
            if now < before:  # farther, then back: as far as its box makes a car that stands still jump
                if len(car["path"]) > 1:  # one image alone sets nothing off: only a jump that lasted two tells how unsteady its box is
                    jump = min(before, math.dist(car["path"][-2][1:3], car["home"]))
                    if jump >= car["shake"] or t - car.get("shaken", t) > s["car_shake_seconds"]:
                        car["shake"], car["shaken"] = jump, t
                if not car["stood"] and before > s["car_moved_m"] and (q := fit(cam, still, [car["axis_deg"]], size)):
                    car["home"] = list(q[1:3])  # its first box was perhaps the wrong one
            enough = max(s["car_moved_m"], 1.2 * car["shake"] if t - car.get("shaken", t) <= s["car_shake_seconds"] else 0)
            gone = [q for q in car["path"][-2:] if math.dist(q[1:3], car["home"]) > enough]
            if len(gone) == 2 and math.dist(here, car["home"]) > enough and _one_way(car["home"], gone, here):
                car["was"] = [car["x"], car["y"], car["axis_deg"]]
                car["moving"], car["stood"], car["moved_at"] = True, False, gone[0][0]
        if car["moving"]:
            back = next((q for q in reversed(car["path"]) if math.dist(q[1:3], here) >= s["car_turn_m"]), None)
            edge = s["feet_edge_px"]  # a box cut by the side of the image tells the place poorly, and the heading not at all
            if back and edge < box[0] and box[2] < cam.W - edge and box[3] < cam.H - edge:  # turned the way it goes, then placed again so turned
                car["axis_deg"] = round(math.degrees(math.atan2(here[1] - back[2], here[0] - back[1])) % 180, 1)
                here = fit(cam, box, [car["axis_deg"]], size)[1:3]
            car["x"], car["y"] = (round(v, 2) for v in here)
        else:
            if car["guessed"]:  # nobody saw it come: each image says how it could stand, the clearer the more it counts
                axes = _axes(g, *p[1:3])
                for a in axes:
                    q = fit(cam, box, [a], size, 1 if len(axes) < 3 else .6)  # on real boxes square corners place a car worse, but tell the two sides of an area apart far more often
                    car["turns"][str(a)] = car["turns"].get(str(a), 0) + 1 / (1 + q[0]) ** 2
                car["axis_deg"] = float(max(axes if len(axes) < 3 else car["turns"], key=lambda a: car["turns"][str(a)]))  # on an area, not one read before it came there
                q = fit(cam, still, [car["axis_deg"]], size)
                if q[0] + s["car_clearer_px"] < car["off"] and math.dist(q[1:3], car["home"]) <= s["car_moved_m" if car["stood"] else "car_length_m"]:
                    car["off"], car["home"] = q[0], list(q[1:3])  # its first box was perhaps a part of it
            q = fit(cam, still, [car["axis_deg"]], size)
            if q and math.dist(q[1:3], car["home"]) <= s["car_moved_m"]:
                car["x"], car["y"] = (round(v, 2) for v in q[1:3])
        car["path"] = [q for q in car["path"][:-5] if t - q[0] <= 60] + car["path"][-5:] + [[t, round(here[0], 2), round(here[1], 2), car["axis_deg"]]]
        lately = [q[1:3] for q in car["path"] if t - q[0] <= s["car_still_seconds"]]
        if car["moving"] and t - car["moved_at"] > s["car_still_seconds"]:
            half = len(lately) // 2
            a, b = ([statistics.median(q[k] for q in part) for k in (0, 1)] for part in (lately[:half] or lately, lately[half:]))
            if math.dist(a, b) <= s["car_moved_m"]:  # its middle place: a box that changes makes it jump, not go
                if math.dist(b, car["was"][:2]) < s["car_passage_m"]:  # as far as a box that changes makes it jump: that way tells no heading
                    car["axis_deg"], car["off"] = car["was"][2], 1e9
                    car["x"], car["y"] = (round(v, 2) for v in fit(cam, still, [car["axis_deg"]], size)[1:3])
                else:
                    car["guessed"], car["shake"] = False, 0
                car["moving"], car["home"] = False, [car["x"], car["y"]]
                car["stood"], car["halted"] = True, t


def _one_way(home, gone, here):
    """Farther at each look: a box cut short puts a car that stands still a metre off, then back."""
    d = [math.dist(q[1:3], home) for q in gone] + [math.dist(here, home)]
    return d[0] < d[1] < d[2]


def aboard(g, state, visits, unseen, now):
    """Who is in which car. Someone lost next to a parked car is in it once it moves off, not before; someone found next
    to a car that people came in got out of it. Returns the visits not to draw, those that got out of a car {visit: car},
    and those that wait next to a car that has not moved."""
    s, size = g.set, _size(g)
    hidden, out, waiting = set(), {}, set()
    for v in visits:
        (t0, *first), (t1, *last) = v["legs"][0]["points"][0], v["legs"][-1]["points"][-1]
        within = lambda p: min(((apart(k, *p[:2], size), k["id"], k) for k in state if apart(k, *p[:2], size) <= s["vehicle_reach_m"]), default=(0, 0, None))[2]
        inside = next((k for k in state if any(p["id"] == v["id"] for p in k["people"])), None)
        if inside:
            if t1 <= inside["moved_at"]:
                hidden.add(v["id"])
                continue
            inside["people"] = [p for p in inside["people"] if p["id"] != v["id"]]  # seen since: they were not in it, or got out
        elif unseen[v["id"]] and (car := within(last)):
            if car["moving"] and t1 <= car["moved_at"] and now - t1 <= s["link_seconds"]:
                car["people"].append({"id": v["id"], "name": v["name"]})
                hidden.add(v["id"])
                continue
            if not car["moving"]:
                waiting.add(v["id"])
        came = next((k for k in state if v["id"] in k.get("got_out", [])), None)
        if came is None and not inside and (car := within(first)) and not car["moving"] and car["people"] and t0 > car.get("moved_at", 0):
            who = next((p for p in car["people"] if v["name"] and p["name"] == v["name"]), car["people"][0])
            car["people"].remove(who)
            car["got_out"], came = [*car.get("got_out", []), v["id"]][-20:], car
        if came:
            out[v["id"]] = came["id"]
    return hidden, out, waiting


def _gate(g, x, y):
    """The gate to a space beyond the grounds a place is at, or None. Beyond it, however far."""
    def off(p):
        a = math.radians(p["angle_deg"])
        u, v = (x - p["x"]) * math.cos(a) + (y - p["y"]) * math.sin(a), -(x - p["x"]) * math.sin(a) + (y - p["y"]) * math.cos(a)
        return math.hypot(max(0, abs(u) - p["width_m"] / 2), v)
    d, i = min(((off(p), p["id"]) for p in g.passages if g.away & set(p["joins"])), default=(math.inf, None))
    return i if d <= g.set["car_gate_m"] or g.zone.get(g.free(x, y, g.set["snap_reach_m"])) in g.away else None


def _passage(g, car, end, parked):
    """What the way of a car since it last stood was: came in, left, or came and left at once. None when it only moved on
    the site, or did not move: a box that changes, a car hidden by another or a new track do not go to a gate.
    parked: it stands there now; one place can be near a gate, and who stood before does not come in, nor who stands now leave."""
    way, far = car["way"], g.set["car_passage_m"]
    (t0, *a, _), (x, y) = way[0], (car["x"], car["y"])
    came, left = None if car["stay"] else _gate(g, *a), None if parked else _gate(g, x, y)
    if came and left:
        kind = "by" if car["stopped"] and max(math.dist(a, q[1:3]) for q in way) >= far else None
    else:
        kind = ("in" if came else "out" if left else None) if math.dist(a, (x, y)) >= far else None
    if not kind:
        return []
    kept = [q for i, q in enumerate(way) if q[0] <= end and (i in (0, len(way) - 1) or max(math.dist(q[1:3], way[j][1:3]) for j in (i - 1, i + 1)) > .1)]
    return [{"kind": kind, "id": car["id"], "start": t0, "end": end, **_stands(car), "colour": car["colour"], "path": kept,
             "doors": [{"door": d, "direction": w} for d, w in ((came, "in"), (left, "out")) if d], "people": [p["name"] for p in car["people"]]}]


def _set_off(g, car):
    """Its way starts when it moved, not when it was first seen standing there."""
    way = car["way"]
    del way[:max(0, next((i for i, q in enumerate(way) if math.dist(q[1:3], way[0][1:3]) > g.set["car_moved_m"]), 1) - 1)]


def _stands(car):
    return {k: car[k] for k in ("x", "y", "axis_deg", "nose_deg")}


def history(g, before, state, now):
    """What this look adds to the history: the cars that came in and left ("in", "out", "by"), and where each stood
    until now ("parked"). before: the cars known before the look, `state`: after it (`look`)."""
    s, new, here = g.set, [], {id(c) for c in state}
    for car in {id(c): c for c in [*before, *state]}.values():
        for name, v in (("stay", None), ("way", []), ("stopped", False)):
            car.setdefault(name, v)
        stay, gone, rest = car["stay"], id(car) not in here, car["stood"] and not car["moving"]
        if car["moving"]:
            since = car["way"][-1][0] if car["way"] else car["moved_at"] if stay else -math.inf
            if stay and not car["way"]:
                car["way"] = [[since, stay["x"], stay["y"], stay["axis_deg"]]]
            car["way"] += [q for q in car["path"] if q[0] > since]

        def close(until):
            return [{"kind": "parked", "id": car["id"], "start": stay["start"], "end": until, **_stands(stay), "colour": car["colour"]}]
        if rest and stay and (not car["way"] or math.dist((car["x"], car["y"]), (stay["x"], stay["y"])) <= s["car_same_m"]):
            car["way"], car["stopped"] = [], False  # it had not moved, or is back
            stay.update(_stands(car))
        elif rest:
            car["stopped"] = car["stopped"] or bool(car["way"])
            end = next((q[0] for q in car["way"] if math.dist(q[1:3], (car["x"], car["y"])) <= s["car_moved_m"]), car["way"][-1][0]) if car["way"] else car["since"]
            # Last seen at a gate less than a stop ago, it waits for it to close, or the closed gate is taken for it: it left if nothing more is seen of it.
            leaves = car["last_seen"] - end < s["car_stop_seconds"] and stay and _gate(g, car["x"], car["y"])
            if gone or now - end >= s["car_stop_seconds"] and not leaves:
                _set_off(g, car)
                if car["way"]:
                    new += (close(car["way"][0][0]) if stay else []) + _passage(g, car, end, not leaves)
                    if gone and leaves:
                        continue
                stay = car["stay"] = {"start": end, **_stands(car)}
                car["way"], car["stopped"] = [], False
        if gone:
            _set_off(g, car)
            if stay:
                new += close(car["way"][0][0] if car["way"] else car["last_seen"])
            if car["way"]:
                new += _passage(g, car, car["way"][-1][0], False)
    return new


def shown(g, state):
    """The cars as the map draws them, those that move on the way they drive (`drive.way`): the last half minute of it."""
    def lately(c):
        way = drive.way(c.get("way") or c["path"], g.set, start=c["way"][0][1:] if c.get("way") and c.get("stay") else None)
        return [q for q in way if q[0] >= way[-1][0] - 30]
    return [{k: c[k] for k in ("id", "camera", "x", "y", "axis_deg", "nose_deg", "moving", "since", "last_seen", "people", "colour")} | {"path": lately(c) if c["moving"] else []} for c in state]


def pixels(data):
    """The image of a PNG file, rows of (red, green, blue): 8 bits a colour, not interlaced, as Frigate gives them."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG image")
    at, body, head = 8, b"", None
    while at < len(data):
        n, kind = struct.unpack(">I4s", data[at:at + 8])
        part, at = data[at + 8:at + 8 + n], at + 12 + n
        if kind == b"IHDR":
            head = struct.unpack(">IIBBBBB", part)
        elif kind == b"IDAT":
            body += part
    if head is None or head[2:] != (8, 2, 0, 0, 0) or head[0] * head[1] > 1 << 22:
        raise ValueError("not an image this program reads")
    w, h = head[:2]
    wide, raw = 3 * w, zlib.decompressobj().decompress(body, (3 * w + 1) * h)
    if len(raw) < (wide + 1) * h:
        raise ValueError("an image cut short")
    out, up = [], bytes(wide)
    for y in range(h):
        how, line = raw[y * (wide + 1)], bytearray(raw[y * (wide + 1) + 1:(y + 1) * (wide + 1)])
        for i in range(wide) if how else ():
            a, b, c = line[i - 3] if i > 2 else 0, up[i], up[i - 3] if i > 2 else 0
            line[i] = (line[i] + (a if how == 1 else b if how == 2 else (a + b) // 2 if how == 3 else min((a, b, c), key=lambda v: abs(a + b - c - v)))) & 255
        up = bytes(line)
        out.append([tuple(up[i:i + 3]) for i in range(0, wide, 3)])
    return out


def colour(rows, box, light=60, hue=12):
    """The colour of the car in a box (0 to 1 in the image): the middle value of its lower half, under the glass,
    [red, green, blue]. None from an image too dark (`light`, its mean out of 255) or with no colour in it, as infrared
    gives at night (`hue`: nine points in ten have their three colours closer than this)."""
    every = [p for r in rows[::3] for p in r[::3]]
    if sum(map(sum, every)) / (3 * len(every)) < light or sorted(max(p) - min(p) for p in every)[int(.9 * (len(every) - 1))] < hue:
        return None
    h, w, (x0, y0, x1, y1) = len(rows), len(rows[0]), box
    part = _part(rows, (x0 + .15 * (x1 - x0)) * w, (y0 + .5 * (y1 - y0)) * h, (x0 + .85 * (x1 - x0)) * w, (y0 + .8 * (y1 - y0)) * h)
    return [int(statistics.median(p[k] for p in part)) for k in range(3)] if part else None


def _part(rows, x0, y0, x1, y1):
    return [p for r in rows[max(0, int(y0)):int(y1) + 1] for p in r[max(0, int(x0)):int(x1) + 1]]


def end_seen(g, car):
    """The end of a parked car turned to its camera: (its side along the axis, 1 or -1, its box in the image, 0 to 1).
    None when the camera sees the car from the side: no end shows well."""
    cam = next(c for c, k in _cameras(g).values() if k["id"] == car["camera"])
    (length, width, _), a = _size(g), math.radians(car["axis_deg"])
    c, s = math.cos(a), math.sin(a)
    to = (cam.x - car["x"]) * c + (cam.y - car["y"]) * s
    if abs(to) < .5 * math.dist((cam.x, cam.y), (car["x"], car["y"])):
        return None
    e = math.copysign(1, to)
    Q = [cam.project(car["x"] + e * k * length / 2 * c - j * width / 2 * s, car["y"] + e * k * length / 2 * s + j * width / 2 * c, z)
         for k in (1, .85) for j in (-1, 1) for z in (.5, 1.1)]  # where the lamps are, on the corners too
    if None in Q:
        return None
    U, V = [q[0] / cam.W for q in Q], [q[1] / cam.H for q in Q]
    return e, [min(U), min(V), max(U), max(V)]


def nose(g, car, rows):
    """Whether the end turned to the camera is the front of a parked car: no red lamp on it. None when it cannot be told:
    a red car, a lamp half hidden, or seen from the side."""
    seen = end_seen(g, car)
    part = seen and _part(rows, *(v * n for v, n in zip(seen[1], (len(rows[0]), len(rows)) * 2)))
    if not part:
        return None
    share, least = sum(r > 70 and r > 1.7 * max(v, b) for r, v, b in part) / len(part), g.set["car_lamps_share"]
    return True if share < least / 10 else False if least <= share < .3 else None


def told(g, car, rows):
    """Takes the colour and the nose of a parked car from an image. The colour is the middle one of several: a lamp or a
    cloud changes one of them. The nose needs the same answer several times."""
    n, box = g.set["car_nose_times"], [v / m for v, m in zip(car["box"], next((c.W, c.H) for c, k in _cameras(g).values() if k["id"] == car["camera"]) * 2)]
    new = colour(rows, box, g.set["car_light"])
    if not new:
        return
    if len(shades := car.get("shades", [])) < g.set["car_colour_times"]:
        car["shades"] = shades = [*shades, new]
        car["colour"] = [int(statistics.median(c[k] for c in shades)) for k in range(3)]
    if (front := nose(g, car, rows)) is None or settled(g, car):
        return
    car["noses"] = [*car["noses"], front][-n:]
    if settled(g, car):
        car["nose_deg"] = round((car["axis_deg"] + (0 if (end_seen(g, car)[0] > 0) == front else 180)) % 360, 1)


def settled(g, car):
    """Whether the nose of a car was read enough times where it stands."""
    return len(car["noses"]) >= g.set["car_nose_times"] and len(set(car["noses"])) == 1


def write(out, new):
    if new:
        with open(os.path.join(out, "cars.jsonl"), "a", encoding="utf-8") as f:
            f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in new)


def known(g, out, now):
    """All the history of the cars, with those parked now (no end), as it was measured. A colour learnt by day is that of
    the car the night it came too."""
    R = []
    with contextlib.suppress(FileNotFoundError), open(os.path.join(out, "cars.jsonl"), encoding="utf-8") as f:
        for line in f:
            with contextlib.suppress(ValueError):  # a line being written
                R.append(json.loads(line))
    R += [{"kind": "parked", "id": c["id"], "end": c["way"][0][0] if c["way"] else None if now - c["last_seen"] <= g.set["car_unseen_seconds"] else c["last_seen"], "colour": c["colour"], **c["stay"]} for c in kept(out) if c.get("stay")]
    colours = {r["id"]: r["colour"] for r in R if r["colour"]}
    ends = {(r["id"], r["start"]): r["nose_deg"] for r in R if r["kind"] == "parked"}  # and the nose read once it was parked, that it came with
    left = {(r["id"], r["start"]): r["end"] for r in R if r["kind"] == "out"}  # when the car that stood there was out
    return list({(r["id"], r["kind"], r["start"]): {**r, **({"gone": left[r["id"], r["end"]]} if r["kind"] == "parked" and (r["id"], r["end"]) in left else {}), "colour": r["colour"] or colours.get(r["id"]), "nose_deg": r["nose_deg"] if r["nose_deg"] is not None else ends.get((r["id"], r["end"]))} for r in R}.values())  # stopped before it was noted, one is written twice


def past(g, out, since, before, now):
    """The history of the cars between two times, on the way they drove, and whether some passage is older."""
    once = known(g, out, now)
    stood = {(r["id"], r["end"]): r for r in once if r["kind"] == "parked"}
    return ([_driven(g, r, stood.get((r["id"], r["start"]))) for r in once if r["start"] < before and (r["end"] is None or r["end"] >= since)],
            any(r["kind"] != "parked" and r["end"] < since for r in once))


def _pose(r):
    return [r["x"], r["y"], r["axis_deg"]]


def _driven(g, r, start):
    """A passage with the way it drove instead of the places measured: from where it stood (`start`), to where it parked."""
    if not r.get("path"):
        return r
    start = start and _pose(start)
    drawn, key = g._cache.setdefault("driven", {}), json.dumps([r["path"], start, _pose(r)])
    if key not in drawn:
        drawn[key] = drive.way(r["path"], g.set, start=start, end=_pose(r) if r["kind"] == "in" else None)
    return {**r, "path": drawn[key]}


def keep(out, state):
    """The cars known, for the next start: a parked car can stand for days before it tells its heading or colour again."""
    tmp = os.path.join(out, "cars.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(tmp, os.path.join(out, "cars.json"))


def kept(out):
    try:
        with open(os.path.join(out, "cars.json"), encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return []
