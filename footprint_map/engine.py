"""From Frigate's tracked objects to visits: where each person was, the pieces of one camera joined, the cameras linked
by the ground, the doors gone through. A list of events in, a list of visits out; nothing is read from an image.

A camera of the site is the camera of Frigate named like its `frigate`, or its id when it has none.
"""
import math
import time

from . import cars as carlib
from .camera import Camera
from .site import fitted


def tracks(events, g, skip=(), parked=()):
    """Each tracked person as places on the plan: [time, x, y], on outdoor ground its camera sees.

    skip: names (Frigate's sub_label) to leave out, for a setup that marks its false detections with one.
    parked: where cars stood, and when (the "parked" of `cars.known`): they hide the feet of who is behind.
    """
    cams = {c.get("frigate", c["id"]): (Camera(c), c) for c in g.site["cameras"] if fitted(c)}
    out, seen = [], _kept(g, "tracks")
    for e in events:
        name = e.get("sub_label")
        name = (name[0] if isinstance(name, list) else name) or None
        if e.get("camera") not in cams or e.get("label", "person") != "person" or e.get("false_positive") or name in skip:
            continue
        cam, c = cams[e["camera"]]
        data = e.get("data") or {}
        path, boxes = data.get("path_data") or [], data.get("boxes") or []
        if data.get("box") and data.get("snapshot_frame_time"):  # the one whole box Frigate's list gives
            boxes = [*boxes, [data["box"], data["snapshot_frame_time"]]]
        # Live, the same people come back at every look: one whose sightings did not change is not placed again.
        key = (e["id"], e["camera"], name, len(path), *(q for s in path[:1] + path[-1:] for q in (*s[0], s[1])), len(boxes), *(q for b in boxes[-1:] for q in (*b[0], b[1])))
        stood = [r for r in parked if path and r["start"] <= path[-1][1] and (r["end"] is None or r["end"] >= path[0][1])]
        key += tuple((r["x"], r["y"], r["axis_deg"], r["start"], r["end"]) for r in stood)
        if key in seen:
            if seen[key]:
                out.append({**seen[key], "also": []})
            continue
        seen[key] = None
        edge = cam.H - g.set["feet_edge_px"]
        rough = {}  # the places guessed (feet under the image, or never seen): their time, and the middle of the line of sight they are on
        away = []  # when and where they were seen in a space marked away (the street beyond a gate)
        guessed = []  # those behind a thing of the plan that shows their head, placed by it: written as `rows`
        rows = []  # each sighting on ground the camera sees: its time, the place, the cell, whether the feet were seen
        for (u, v), t in sorted(path, key=lambda s: s[1]):
            p = cam.place(u * cam.W, v * cam.H, g.set["correction_max_m"], g.set["correction_spread"])  # the feet: bottom centre of the box, 0 to 1 in the image
            if p is None:
                continue
            q = _behind(g, cam, c, boxes, t, p)
            k = g.free(q[0], q[1], g.set["snap_reach_m"], seen_by=c["id"]) if q else None
            if k is not None and g.zone.get(k) not in g.indoors | g.away:
                guessed.append((t, p, k, True))
                rough[t] = tuple(round(q, 2) for q in g.xy(k))
                continue
            if p[2] > c["range_m"]:  # too far to be placed, yet beyond the grounds is beyond the grounds
                if g.zone.get(g.at(p[0], p[1])) in g.tells.get(c["id"], ()):
                    away.append((t, g.zone[g.at(p[0], p[1])]))
                continue
            k = g.free(p[0], p[1], g.set["snap_reach_m"], seen_by=c["id"])
            if k is None or g.zone.get(k) in g.indoors:  # seen through a window: indoors nobody is followed
                continue
            if edge <= v * cam.H <= cam.H:
                # A box that touches the bottom of the image has its feet under it: the person is on that line of
                # sight, between the camera and the lowest ground it sees. Their head says where; without it, halfway
                # is never far off, so close by.
                half = g.free((p[0] + cam.x) / 2, (p[1] + cam.y) / 2, g.set["snap_reach_m"], seen_by=c["id"])
                q = _by_head(cam, boxes, t, p, g.set)
                k = g.free(q[0], q[1], g.set["snap_reach_m"], seen_by=c["id"]) if q else None
                k = half if k is None else k
                if k is not None:
                    rows.append((t, p, k, True))
                    rough[t] = tuple(round(q, 2) for q in g.xy(k if half is None else half))
                continue
            rows.append((t, p, k, not g.hides(c, *g.xy(k))))  # behind a thing of the plan, the feet are hidden
        kept = {t for t, _ in _feet_seen([r[:2] for r in rows], g.set["max_speed_m_s"], g.set["walk_speed_m_s"], 2 * g.set["sighting_noise_m"])}
        # A person whose feet were never seen is still there: a rough place is better than none.
        # Seen in a space marked away (the street beyond a gate): they left, and nobody is followed there.
        away += [(r[0], g.zone[r[2]]) for r in rows if g.zone.get(r[2]) in g.tells.get(c["id"], ())]  # a camera that sees a gate to it can tell
        rows = [r for r in rows if g.zone.get(r[2]) not in g.away] + guessed
        kept |= {r[0] for r in guessed}  # their feet are not seen: they tell no leap
        sure = [r for r in rows if r[3] and r[0] in kept]
        if len(sure) == len(guessed):  # the feet were seen nowhere
            sure, rough = rows, {**{r[0]: tuple(round(q, 2) for q in g.xy(r[2])) for r in rows}, **rough}
        pts = [[t, *(round(v, 2) for v in g.xy(k))] for t, _, k, _ in sure]
        if pts:
            raw = {r[0]: r[1] for r in sure if r[0] not in rough}
            # A path grows only when they move: the boxes tell how long they stood there, before the first place and after the last.
            first, last = min(pts)[0], max(pts)[0]
            before, after = max((t for _, t in path if t < first), default=-math.inf), min((t for _, t in path if t > last), default=math.inf)
            when = [b[1] for b in boxes if before < b[1] < after]
            heads = {t: q for t, p in raw.items() if (q := _by_car(g, cam, c, boxes, t, p, [r for r in stood if r["start"] <= t and (r["end"] is None or t <= r["end"])]))}
            seen[key] = {"id": e["id"], "camera": c["id"], "name": name, "points": sorted(pts), "rough": {p[0]: rough[p[0]] for p in pts if p[0] in rough},
                         "heads": heads,  # where those whose feet a parked car hides are shown: links and doors are decided without it, as for `rough`
                         "stay": (min([first, *when]), max([last, *when])),
                         "path": sorted((t, u, v * cam.H / cam.W) for (u, v), t in path),  # every sighting, in widths of the image
                         "left": next((z for t, z in sorted(away, reverse=True) if t > max(p[0] for p in pts)), None)}  # last seen out there: they left
            out.append({**seen[key], "also": []})
    return sorted(out, key=lambda t: t["points"][0][0])


def _by_head(cam, boxes, t, lowest, s):
    """The place of a person whose feet are under the image, or behind a car, from the top of their whole box ([[x, y, w, h], time],
    0 to 1 in the image) closest in time: (x, y, distance), or None when it does not tell. Someone crouching, or a
    child, comes out too close to the camera; someone taller too far, yet never beyond the lowest ground the camera
    sees there, where their feet would show."""
    box, at = min(boxes, key=lambda b: abs(b[1] - t), default=(None, None))
    if box is None or abs(at - t) > s["head_seconds"] or box[1] * cam.H <= s["feet_edge_px"]:
        return None
    p = cam.ground((box[0] + box[2] / 2) * cam.W, box[1] * cam.H, s["person_height_m"])
    if p is None or p[2] < 0:  # a camera no higher than a head cannot tell
        return None
    return p if p[2] < lowest[2] else lowest


def _behind(g, cam, c, boxes, t, feet):
    """The place (x, y, distance) by the head of someone behind a thing of the plan lower than they are, a fence: the bottom of
    their box is on it, and the ground seen there far behind them. None when the plan hides no feet there, or no box tells."""
    if not g.hides(c, feet[0], feet[1]) or g.hides(c, feet[0], feet[1], g.set["person_height_m"]):
        return None
    q = _by_head(cam, boxes, t, feet, g.set)
    if not q:
        return None
    # Nobody in front of a thing has their feet hidden by it: from the head on, the first place where they are.
    far = min(1, q[2] / feet[2])
    while far < 1:
        at = [getattr(cam, k) + (v - getattr(cam, k)) * far for k, v in zip("xy", feet)]
        if g.hides(c, *at):
            return (*at, far * feet[2])
        far += g.step / feet[2]
    return feet


def _by_car(g, cam, c, boxes, t, feet, parked):
    """The place (x, y) by the head of someone whose feet a parked car hides: the bottom of their box is on the car, and
    the ground seen there far behind them. None when no car hides them, or no box tells."""
    behind = carlib.hidden(g, c, feet, parked)
    q = behind and _by_head(cam, boxes, t, feet, g.set)
    if not q:
        return None
    if q[2] < behind[0]:  # nobody in front of a car has their feet hidden by it: they sit in it, or bend over it
        far = sum(behind) / 2 / feet[2]
        q = (cam.x + (feet[0] - cam.x) * far, cam.y + (feet[1] - cam.y) * far)
    elif q[2] > sum(behind) / 2 and q[2] < behind[1]:  # nor does anyone stand in it: they are just behind, bent a little
        far = min(1, (behind[1] + g.set["person_radius_m"]) / feet[2])
        q = (cam.x + (feet[0] - cam.x) * far, cam.y + (feet[1] - cam.y) * far)
    k = g.free(q[0], q[1], g.set["snap_reach_m"], seen_by=c["id"])
    return None if k is None or g.zone.get(k) in g.indoors else tuple(round(v, 2) for v in g.xy(k))


def _kept(g, what):
    """What was worked out at an earlier look, for the same question asked again: emptied when it grows too big."""
    kept = g._cache.setdefault(what, {})
    if len(kept) > 20000:
        kept.clear()
    return kept


def _feet_seen(feet, speed, walk, noise):
    """The sightings whose feet were really seen: [(time, (x, y, distance))] without the stretches where they were hidden.

    When something hides the feet (a parked car), the bottom of the box sits on its top and the person seems to leap
    away along the line of sight, then back when the feet show again. Nobody moves away faster than `speed`: a leap
    in distance faster than that, and larger than the noise of two sightings, opens a hidden stretch. It closes when
    the person is again where a walk could have led them from the last place their feet were seen.
    A leap back as fast, with none before, says that what came just before was hidden: the sightings from which a walk
    could not have led there are dropped, no more (the box of someone bending wobbles as much, for a blink)."""
    out, since = [], None  # since: the last sighting before the feet were hidden
    for i, (t, p) in enumerate(feet):
        if i and since is None:
            t0, p0 = feet[i - 1]
            leap, fast = p[2] - p0[2], max(speed * (t - t0), noise)
            if leap > fast:
                since = feet[i - 1]
            elif -leap > fast:  # what came just before was hidden: back to the last place a walk could have led from
                while out and out[-1][1][2] - p[2] > walk * (t - out[-1][0]) + noise:
                    out.pop()
        if since and p[2] - since[1][2] <= walk * (t - since[0]) + noise:
            since = None
        if since is None:
            out.append((t, p))
    return out


def assign(M):
    """Best overall match (Hungarian method): M[i][j] is the cost of giving j to i, None when impossible.
    As many pairs as possible, at the lowest total cost: {i: j}."""
    n, m = len(M), len(M[0]) if M else 0
    N, far = n + m, 1e9
    # Made square: a row may stay alone (a column added for it), which costs more than any real match.
    cost = lambda i, j: (far if j >= m or M[i][j] is None else M[i][j]) if i < n else 0
    u, v, p, way = [0] * (N + 1), [0] * (N + 1), [0] * (N + 1), [0] * (N + 1)
    for i in range(1, N + 1):
        p[0], j0, low, used = i, 0, [math.inf] * (N + 1), [False] * (N + 1)
        while True:
            used[j0] = True
            i0, delta, j1 = p[j0], math.inf, 0
            for j in range(1, N + 1):
                if not used[j]:
                    cur = cost(i0 - 1, j - 1) - u[i0] - v[j]
                    if cur < low[j]:
                        low[j], way[j] = cur, j0
                    if low[j] < delta:
                        delta, j1 = low[j], j
            for j in range(N + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    low[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while j0:
            p[j0] = p[way[j0]]
            j0 = way[j0]
    return {p[j] - 1: j - 1 for j in range(1, m + 1) if 0 < p[j] <= n and M[p[j] - 1][j - 1] is not None}


def _at(track, t):
    """Where a track was at the time closest to t."""
    return min(track["points"], key=lambda p: abs(p[0] - t))


def _spot(track, p):
    """The place of a sighting as links are decided: of one with the feet under the image, the middle of its line of
    sight, whatever the head says. Tried on real tracks: linked from the head, two people seen together were swapped."""
    return track["rough"].get(p[0], tuple(p[1:]))


def _apart(a, b, share):
    """Whether two tracks of one camera were placed at the same moments at two places of its image: two people.
    A camera that gives one person a second track gives it at the place of the first."""
    if a["camera"] != b["camera"] or not a.get("path") or not b.get("path"):
        return False
    gaps = []
    for P, Q in ((a["path"], b["path"]), (b["path"], a["path"])):
        for t, u, v in P:
            if Q[0][0] <= t <= Q[-1][0]:
                k = next((k for k in range(1, len(Q)) if Q[k][0] >= t), len(Q) - 1)
                (t0, u0, v0), (t1, u1, v1) = Q[k - 1], Q[k]
                f = (t - t0) / (t1 - t0) if t1 > t0 else 0
                gaps.append(math.hypot(u - u0 - (u1 - u0) * f, v - v0 - (v1 - v0) * f))
    return bool(gaps) and sorted(gaps)[len(gaps) // 2] >= share


def _alone(T, links, g, cut):
    """Takes away the links that would put in one visit two tracks seen at once at two places, next to each other
    in the chain or not: the track cut off starts a visit of its own."""
    roots = sorted(set(range(len(T))) - {j for j, *_ in links.values()})
    for i in roots:
        chain = [i]
        while chain[-1] in links:
            j = links[chain[-1]][0]
            if any(_apart(T[k], T[j], g.set["same_place_share"]) for k in chain):
                cut[chain[-1]] = links.pop(chain[-1])[0]
                roots.append(j)
                break
            chain.append(j)
    return links


def absorb(T, g):
    """A track that lives inside another one, at the same place, is the same person: tracked twice by one camera,
    or seen by a second camera meanwhile (cameras agree less well than a camera with itself)."""
    out = []
    for b in T:
        for a in out:
            reach = g.set["join_distance_m" if a["camera"] == b["camera"] else "overlap_distance_m"]
            if _apart(a, b, g.set["same_place_share"]):  # side by side: two people, however close on the ground
                continue
            if b["points"][-1][0] <= a["points"][-1][0] and all(math.dist(_spot(a, _at(a, p[0])), _spot(b, p)) <= reach for p in b["points"]):
                a["also"].append(b["id"])
                break
        else:
            out.append(b)
    return out


def candidates(T, g):
    """Every way a track can be the continuation of another: {(i, j): (cost, kind, way)}."""
    s, out = g.set, {}
    home = {p["id"] for p in g.passages if g.homes & set(p["joins"])}  # who goes in a home is no longer followed
    eyes, came_out = {c["id"]: (c["x"], c["y"], c["height_m"]) for c in g.site["cameras"] if fitted(c)}, {}
    # Live, the same tracks come back at every look: the way between two of them is searched once.
    found = _kept(g, "links")
    for i, a in enumerate(T):
        ta = a["points"][-1][0]
        if a.get("left"):
            continue  # last seen beyond a gate, in a space marked away: they left, nobody after is them
        went_in, by, sheltered = None, set(), False  # lost next to a door of a home: looked at only when a link is tried
        for j in range(i + 1, len(T)):
            b = T[j]
            tb, pb = b["points"][0][0], _spot(b, b["points"][0])
            gap = tb - ta
            if gap > s["link_seconds"]:
                break  # sorted by start: none of the next ones is sooner
            if b["points"][-1][0] <= ta or gap < -s["overlap_seconds"] and a["camera"] == b["camera"]:
                continue  # one camera gives a person two tracks for a few seconds only; two cameras can for as long as both see them
            if _apart(a, b, s["same_place_share"]):
                continue  # seen at once at two places: two people
            pa = _spot(a, _at(a, tb) if gap < 0 else a["points"][-1])
            d, same, wait = math.dist(pa, pb), a["camera"] == b["camera"], s["idle_cost_m_s"] * max(gap, 0)
            if same and d <= s["join_distance_m"] and gap <= s["join_seconds"]:
                out[i, j] = (d + wait, "join", None)
            elif gap < 0:
                if not same and d <= s["overlap_distance_m"]:
                    out[i, j] = (d, "handover", None)  # two cameras see the same person at once
            elif d <= s["max_speed_m_s"] * max(gap, 1):
                if home and went_in is None:
                    at = _door(g, a["points"], "in", a["rough"], eyes[a["camera"]])
                    went_in = any(d["home"] and d["towards"] for d in at)  # busy next to a door is not through it
                    by = {d["door"] for d in at}
                    sheltered = any(not d["home"] and not d.get("vehicle") for d in at)  # lost at the door of a shed: they can wait inside
                if home and j not in came_out:  # found coming out of a home: at its door, walking from it
                    came_out[j] = {d["door"] for d in _door(g, b["points"], "out", b["rough"], eyes[b["camera"]]) if d["home"] and d["towards"]}
                # Someone who came out, unless the one lost was at that very door: busy there, lost and found again.
                came = bool(home and came_out[j] and not came_out[j] & by and not sheltered)
                key = (*pa, *pb, gap, went_in, came)  # two people lost at the same place did not walk there the same way
                if key in found:
                    if found[key]:
                        out[i, j] = found[key]
                    continue
                found[key] = None
                if went_in and came:  # in by one door of a home, out by another: a walk outside would deny both
                    continue
                ways = [w for w in g.between(pa, pb, max(gap, 1)) if w["possible"] and not home & set(w["passages"])]
                if went_in:  # the same person only if they walked on past the door: seen again no later than a slow walk takes
                    ways = [w for w in ways if w["length_m"] >= s["stroll_speed_m_s"] * gap]
                elif came:
                    # Found coming out of a home: the same person only if they walked there, or waited on the way
                    # where no camera sees. A way all in view walked slower than a slow walk was not walked.
                    ways = [w for w in ways if w["length_m"] >= s["stroll_speed_m_s"] * gap or w["unseen_m"] >= 2 * s["person_radius_m"]]
                if ways:
                    weight = lambda w: w["length_m"] + s["door_cost_m"] * len(w["passages"])
                    w = min(ways, key=weight)
                    out[i, j] = found[key] = (weight(w) + wait, "link", w)
    return out


def _told(T, C, links, g, cut, look=None):
    """Takes away the links chosen between people who cannot be told apart. Two tracks seen at once are two people.
    When giving each the other's continuation would cost about the same, within what two sightings can err, or
    when one of them has none and could as well take this one, where they are does not tell who is who: better
    a visit cut than two people swapped.
    look: how unlike two tracks look (`look.py`), asked there only: when it is clear, it says who is who."""
    doubt = {None}
    while doubt:  # a link taken away leaves a track nobody continues: those next to it are looked at again
        for _ in T:  # each exchange can clear another doubt, or raise one
            other_way = next(((pairs, swap) for pairs, swap in _doubts(T, C, links, g.set) if _like(T, pairs, swap, g.set, look) < 0), None)
            if not other_way:
                break
            for i, _ in other_way[0]:
                del links[i]
            for i, j in other_way[1]:
                links[i] = (j, *C[i, j][1:])
        doubt = {i for pairs, swap in _doubts(T, C, links, g.set) if not _like(T, pairs, swap, g.set, look) for i, _ in pairs}
        for i in doubt:
            cut[i] = links.pop(i)[0]
    return links


def _doubts(T, C, links, s):
    """The links chosen that could as well be others: [(the pairs chosen, the pairs they could be)]."""
    margin, share = 2 * s["sighting_noise_m"], s["same_place_share"]
    taken = {j: i for i, (j, *_) in links.items()}
    out = []
    for i, (j, *_) in links.items():
        for k in range(len(T)):
            if k != i and (k, j) in C and _apart(T[i], T[k], share):  # another person lost with them
                other = links.get(k, [None])[0]
                out.append(([(i, j)], [(k, j)]) if other is None else ([(i, j), (k, other)], [(k, j), (i, other)]))
            if k != j and (i, k) in C and _apart(T[j], T[k], share):  # another person found with them
                other = taken.get(k)  # None: whom nobody continues
                out.append(([(i, j)], [(i, k)]) if other is None else ([(i, j), (other, k)], [(i, k), (other, j)]))
    return [(pairs, swap) for pairs, swap in out if all(p in C for p in swap) and sum(C[p][0] for p in swap) - sum(C[p][0] for p in pairs) < margin]


def _like(T, pairs, swap, s, look):
    """What their looks say of the pairs chosen: 1 as chosen, -1 the other way, 0 not clear. Only the two ways are
    compared: how unlike two images are says little by itself."""
    if not look:
        return 0
    far = [look(T[i]["id"], T[j]["id"]) for i, j in pairs + swap]
    if None in far:
        return 0
    clearer = (sum(far[len(pairs):]) - sum(far[:len(pairs)])) / len(pairs)
    least = s["look_margin" if len({T[k]["camera"] for p in pairs + swap for k in p}) == 1 else "look_margin_cameras"]
    return (clearer >= least) - (clearer <= -least)


def chains(T, g, C=None):
    """Which track continues which, chosen together: {i: (j, kind, way)}."""
    C = candidates(T, g) if C is None else C
    group = {}  # tracks tied by a possible match are solved together, the others not at all

    def root(k):
        while group.setdefault(k, k) != k:
            k = group[k]
        return k

    for i, j in C:
        group[root(("end", i))] = root(("start", j))
    parts = {}
    for i, j in C:
        parts.setdefault(root(("end", i)), []).append((i, j))
    out = {}
    for pairs in parts.values():
        rows, cols = sorted({i for i, _ in pairs}), sorted({j for _, j in pairs})
        M = [[C[i, j][0] if (i, j) in C else None for j in cols] for i in rows]
        for r, c in assign(M).items():
            out[rows[r]] = (cols[c], *C[rows[r], cols[c]][1:])
    return out


def _unsure(eye, x, y, s):
    """How far off a place may be: what `place_doubt_deg` of the sight of its camera (x, y, height) covers on the ground
    there, along the line of sight. A few centimetres close to the camera, a metre or more far away."""
    return math.tan(math.radians(s["place_doubt_deg"])) * ((x - eye[0]) ** 2 + (y - eye[1]) ** 2 + eye[2] ** 2) / eye[2]


def _set_down(g, t, direction, parked, soon):
    """The cars that stopped at most `soon` seconds before that time (out), or left at most so long after it (in): the
    movable area each stood in, and where. One that stays there tells nothing: people walk past it."""
    since = lambda r: t - r["start"] if direction == "out" else math.inf if r["end"] is None else r["end"] - t
    return [(area, r) for r in parked or () if 0 <= since(r) <= soon and (area := g.parked.get(g.at(r["x"], r["y"])))]


def _door(g, points, direction, rough={}, eye=None, doubt=False, parked=None):
    """The door within reach of where a person was lost (in) or found (out), if any.

    A camera tells of a person a moment after they came out, and loses them a moment before they go in: the door is
    also looked for where their walk leads, `detect_seconds` before the first sighting or after the last. The walk
    is told by the sightings whose feet were seen: those at the times in `rough` are places guessed, not seen.
    `rough` gives the middle of the line of sight each is on: the head says where on it they are, not which door they took.

    A place guessed does not choose a door by itself: the person is somewhere on the line of sight from the camera
    (`eye`) through it. The doors within reach of that line are the possible ones: one alone is the likely door,
    several are none, unless the walk tells; and they went through it for sure only when the line passes through
    the door (within `passage_side_m`). A door their walk leads away from, by more than a sighting can err, is not the
    one, unless they were lost in front of it (`door_front_m`), or the walk found out passed in front of it, a moment
    before the first sighting: they came out there, wherever exactly they were first seen. Failing a door, and not among what is parked, a door round a corner:
    no camera sees well the ground in front of it (hidden, or seen through a glazed building), so people are lost
    before it. The way to it counts only over the ground a camera does see well: on the rest nobody would be seen.
    Where that ground ends is told by the camera: the limit gives way by what it may be off there (`place_doubt_deg`).
    By as much, a door in plain view that only their walk leads to must be within reach, to be gone through for sure.

    Behind a fence lower than they are, people are often not told of: they are lost before it, next to another door. A door
    or gate that way (`Ground.whole`, `door_behind_m`) is the likely one when their walk led to it, or came from it, more than
    to the door in reach by more than two sightings can err.

    doubt: the visit was cut there, they most likely went on: only a door right in front of which they
    were seen for sure (`door_front_m`) is told.

    parked: where cars stood, and when; None when they are not followed. Next to one that had just stopped, or left just
    after (`scene_seconds`), they came or left with it, whatever door is there. Among what is parked, they did when a car
    of that area moved within `link_seconds`; not followed, their place alone says it."""
    t, x, y = points[0 if direction == "out" else -1]
    vehicle = lambda area: [{"door": area, "direction": direction, "time": t, "place": None, "indoors": False, "home": False, "towards": False, "vehicle": True}]
    if not doubt and t not in rough:
        size = [g.set[k] for k in ("car_length_m", "car_width_m")]
        for area, r in _set_down(g, t, direction, parked, g.set["scene_seconds"]):
            if carlib.apart({**r, "home": None}, x, y, size) <= g.set["vehicle_reach_m"]:
                return vehicle(area)
    reach = g.set["door_reach_m"]
    off = _unsure(eye, x, y, g.set) if eye else 0
    spots, passed = [(x, y)], set()
    sure = [p for p in (points if direction == "out" else points[::-1]) if p[0] not in rough]
    # Their walk over about a second: two sightings closer in time are as much noise as walk.
    far = next((p for p in sure[1:] if abs(p[0] - sure[0][0]) >= 1), None)
    if far:
        _, bx, by = sure[0]  # the walk goes on from the last place seen for sure, for the time since then too
        k = (g.set["detect_seconds"] + abs(t - sure[0][0])) / abs(far[0] - sure[0][0])
        dx, dy = (bx - far[1]) * k, (by - far[2]) * k
        n, zone, spot = int(math.hypot(dx, dy) / g.step), g.zone.get(g.at(bx, by)), None
        for i in range(1, n + 1):  # no farther than the wall or the door in the way: beyond, the ground is another place
            q = (bx + dx * i / n, by + dy * i / n)
            if g.zone.get(g.at(*q)) != zone:
                break
            spot = q
            if direction == "out" and t not in rough:
                passed |= {p["id"] for p in g.passages if zone in p["joins"] and math.dist(q, (p["x"], p["y"])) <= g.set["door_front_m"]}
        if spot:
            spots.append(spot)
    kept = _kept(g, "doors")

    def doors(spot, which=0):  # 0: within reach; 1: round a corner; 2: all those around
        if spot not in kept:
            L = [d for d in g.lost(spot, 2 * reach / g.set["max_speed_m_s"]) if d["to"]]
            plain = [d for d in L if d["distance_m"] <= reach]
            kept[spot] = plain, [d for d in L if d not in plain and d["hidden"]], L
        return [d for d in kept[spot][1] if d["clear_m"] <= reach + off] if which == 1 else kept[spot][which]
    guessed, led = eye is not None and t in rough, None
    if guessed:  # along the line of sight, as far again as its middle
        mx, my = rough[t]
        line = [[d for d in doors((round(eye[0] + (mx - eye[0]) * f, 1), round(eye[1] + (my - eye[1]) * f, 1))) if d["door_m"] <= reach] for f in (.5, .75, 1, 1.25, 1.5, 1.75, 2)]
        through = {d["id"] for L in line for d in L if d["door_m"] <= g.set["passage_side_m"]}
        found = through if len(through) == 1 else {d["id"] for L in line for d in L}
        best = lambda i: min((d for L in line for d in L if d["id"] == i), key=lambda d: d["door_m"])
        here = [best(i) for i in found] if len(found) == 1 else []
    else:
        led = {d["id"]: d["distance_m"] for d in doors(spots[-1], 2)} if len(spots) > 1 else None
        here = [d for d in doors((x, y)) if led is None or d["id"] in passed or d["door_m"] <= g.set["door_front_m"] or led.get(d["id"], math.inf) <= d["distance_m"] + g.set["sighting_noise_m"]]
    there = doors(spots[-1]) if len(spots) > 1 else []
    near = here or there
    if near and not doubt and (behind := _behind_fence(g, points, direction, near[0]["id"], reach + off)):
        return [{"door": behind["id"], "direction": direction, "time": t, "place": behind["to"], "indoors": behind["to"] in g.indoors, "home": behind["to"] in g.homes, "towards": False, "unseen": True}]
    if not near:  # no door: among what is parked, they came or left with it
        area = None if guessed or doubt else g.parked.get(g.at(x, y))
        if area and (parked is None or any(area == a for a, _ in _set_down(g, t, direction, parked, g.set["link_seconds"]))):
            return vehicle(area)
        if guessed:
            return []
        here, there = doors((x, y), 1), doors(spots[-1], 1) if len(spots) > 1 else []
        near = here or there
        if not near:
            return []
    # Walking to it: their walk leads closer to that door than the last sighting was, by more than a sighting can
    # err; or they are lost in front of it, within `door_front_m`, or came by there just before they were found; or the
    # line of sight of a place guessed passes through it.
    noise = g.set["sighting_noise_m"]
    was = reach + noise if guessed else next((d["distance_m"] for d in here if d["id"] == near[0]["id"]), reach + noise)
    step = any(d["id"] == near[0]["id"] and d["door_m"] <= (g.set["passage_side_m"] if guessed else g.set["door_front_m"]) for d in here)
    towards = step or near[0]["id"] in passed or not guessed and was <= noise or len(spots) > 1 and any(d["id"] == near[0]["id"] and d["distance_m"] <= was - noise and (d["hidden"] or d["distance_m"] <= reach - off) for d in there)
    home = near[0]["to"] in g.homes
    if doubt and (guessed or not step or led is not None and led.get(near[0]["id"], math.inf) > near[0]["distance_m"] + noise):
        return []  # not in front of a door, or only walking past it
    return [{"door": near[0]["id"], "direction": direction, "time": t, "place": near[0]["to"], "indoors": near[0]["to"] in g.indoors, "home": home, "towards": towards,
             "unseen": near[0]["hidden"]}]  # unseen: no camera sees well the ground in front of it


def _behind_fence(g, points, direction, door, reach):
    """The door or gate whose way is hidden from the last sighting on (in), or up to the first (out), and that their walk
    tells from `door`, the one in reach. The walk is over about a second, or since the sighting before when it is older."""
    P = points if direction == "out" else points[::-1]
    far = next((p for p in P if abs(p[0] - P[0][0]) >= 1), P[-1])
    if far[1:] == P[0][1:]:
        return None
    most, kept = g.set["door_behind_m"], _kept(g, "behind")

    def ways(p):
        if (spot := tuple(p[1:])) not in kept:
            kept[spot] = {d["id"]: d for d in g.lost(spot, most / g.set["max_speed_m_s"]) if d["to"]}
        return kept[spot]
    here, err = ways(P[0]), 2 * g.set["sighting_noise_m"]
    # On ground where a camera sees them whole, nobody would have been missed: no more of it than for a door in reach.
    behind = [d for i, d in here.items() if i != door and d["whole_m"] <= reach < d["distance_m"] and d["clear_m"] - d["whole_m"] > err]
    if not behind:
        return None
    before = ways(far)
    closer = lambda i: before.get(i, {"distance_m": most})["distance_m"] - here.get(i, {"distance_m": most})["distance_m"]
    best = max(behind, key=lambda d: closer(d["id"]))
    return best if closer(best["id"]) - closer(door) > err else None


def visits(T, links, g, cut=(), doubt=((), ()), parked=None):
    """Tracks, estimated ways and doors of one person, from the first sighting to the last.
    doubt: the tracks cut from what follows, and from what comes before, for want of telling two people apart:
    no door is told there, but one right in front of which they were seen."""
    first = set(range(len(T))) - {j for j, *_ in links.values()}
    at = lambda a, p: [p[0], *a["heads"].get(p[0], p[1:])]
    eyes = {c["id"]: (c["x"], c["y"], c["height_m"]) for c in g.site["cameras"] if fitted(c)}
    place = {p["id"]: p["joins"] for p in g.passages}
    out = []
    for i in sorted(first):
        t0 = T[i]["points"][0][0]
        since = T[i].get("stay", (t0, t0))[0]
        v = {"id": T[i]["id"], "name": None, "start": t0, "tracks": [], "cameras": [], "legs": [], "doors": _door(g, T[i]["points"], "out", T[i]["rough"], eyes[T[i]["camera"]], i in doubt[1], parked)}
        walk, rough = [], {}  # the last pieces Frigate cut one walk into: together they tell where it was going
        while True:
            a = T[i]
            v["tracks"] += [a["id"], *a["also"]]
            v["name"] = v["name"] or a["name"]
            if a["camera"] not in v["cameras"][-1:]:
                v["cameras"].append(a["camera"])
            v["legs"].append({"kind": "seen", "camera": a["camera"], "from": a["points"][0][0], "to": a["points"][-1][0], "points": [at(a, p) for p in a["points"]]})
            walk, rough = walk + a["points"], {**rough, **a["rough"]}
            if i not in links:
                break
            j, kind, way = links[i]
            if kind != "join":
                walk, rough = [], {}
            if way:
                ta, tb = a["points"][-1][0], T[j]["points"][0][0]
                v["legs"].append({"kind": "estimated", "from": ta, "to": tb, "points": [at(a, a["points"][-1])[1:], *way["points"][1:-1], at(T[j], T[j]["points"][0])[1:]], "length_m": way["length_m"], "passages": way["passages"]})
                inner = [(p, next(z for z in place[p] if z in g.indoors)) for p in way["passages"] if sum(z in g.indoors for z in place[p]) == 1]
                if inner:  # only the door in and the door out are kept, never the way inside
                    v["doors"].append({"door": inner[0][0], "direction": "in", "time": ta, "place": inner[0][1], "indoors": True})
                    v["doors"].append({"door": inner[-1][0], "direction": "out", "time": tb, "place": inner[-1][1], "indoors": True})
            i = j
        t1 = T[i]["points"][-1][0]
        v["end"] = t1
        v["doors"] += _door(g, walk, "in", rough, eyes[T[i]["camera"]], i in doubt[0], parked)
        if i in cut:  # someone found later may be them going on: not told, but they are not two
            v["taken_up"] = T[cut[i]]["points"][0][0]
        gone = T[i].get("left")
        if gone and not any(d["time"] == t1 and d["home"] and d["towards"] for d in v["doors"]):
            # Seen beyond a gate after their last place here: out by the gate to that space closest to it.
            x, y = T[i]["points"][-1][1:]
            gates = [p for p in g.passages if gone in p["joins"]]
            if gates:
                gate = min(gates, key=lambda p: math.hypot(p["x"] - x, p["y"] - y))
                v["doors"] = [d for d in v["doors"] if d["time"] != t1] + [{"door": gate["id"], "direction": "in", "time": t1, "place": gone, "indoors": False, "home": True, "towards": True}]
        _stayed(v, since, T[i].get("stay", (t1, t1))[1])
        out.append(v)
    return out


def _stayed(v, since, until):
    """A visit from the first to the last time they were seen, standing still too. Links and doors are chosen before:
    how long someone stood tells nothing of where they went."""
    first, last = v["legs"][0], v["legs"][-1]
    for d in v["doors"]:
        d["time"] = since if d["direction"] == "out" and d["time"] == v["start"] else until if d["direction"] == "in" and d["time"] == v["end"] else d["time"]
    if since < v["start"]:
        first["points"].insert(0, [since, *first["points"][0][1:]])
        v["start"] = first["from"] = since
    if until > v["end"]:
        last["points"].append([until, *last["points"][-1][1:]])
        v["end"] = last["to"] = until


def _drove_off(g, a, b, parked):
    """Whether who was lost (track `a`) left with a car: beside one that then left the site (`gone`), at most `link_seconds`
    later. Who is found after (`b`) comes from elsewhere; found before it was out, they had stood behind it."""
    (t, *at), found, size = a["points"][-1], b["points"][0][0], [g.set[k] for k in ("car_length_m", "car_width_m")]
    x, y = a["heads"].get(t, at)  # behind that car their feet are hidden: their head says where they are
    return any(0 <= r["end"] - t <= g.set["link_seconds"] and found > r["gone"] and carlib.apart({**r, "home": None}, x, y, size) <= g.set["vehicle_reach_m"]
               for r in parked if r.get("gone"))


def run(g, events, skip=(), parked=None, look=None, apart=None):
    """apart: tells of two tracks, by their ids, that they are never one person. Asked of every link, so not live."""
    T = absorb(tracks(events, g, skip, parked or ()), g)
    other = lambda a, b: apart is not None and apart(a["id"], b["id"])
    C, cut = {(i, j): c for (i, j), c in candidates(T, g).items() if not _drove_off(g, T[i], T[j], parked or ()) and not other(T[i], T[j])}, {}  # cut: the links taken away, from a track to the one that may go on from it
    links = _told(T, C, chains(T, g, C), g, cut, look)
    doubt = set(cut), set(cut.values())  # they went on, as one of the people found after, or came from one lost before
    links = _alone(T, links, g, cut)
    kinds = [k for _, k, _ in links.values()]
    V = visits(T, links, g, cut, doubt, parked)
    return {"visits": V, "counts": {"events": len(events), "tracks": len(T), "absorbed": sum(len(t["also"]) for t in T), "visits": len(V),
                                    **{k: kinds.count(k) for k in ("join", "handover", "link")}, "doors": sum(len(v["doors"]) for v in V)}}


def journal(V, g):
    """One line per visit: when, how long, who, which cameras, which doors."""
    cam = {c["id"]: c["name"] for c in g.site["cameras"]}
    door = {**{e["id"]: e["name"] for e in g.site["elements"] if e["does"] == "movable"}, **{p["id"]: p["name"] for p in g.passages}}
    words = {(True, "in"): "in by", (True, "out"): "out by", (False, "in"): "left by", (False, "out"): "arrived by"}
    out = []
    for v in V:
        m, s = divmod(round(v["end"] - v["start"]), 60)
        parts = [time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(v["start"])), f"{m} min {s:02d} s" if m else f"{s} s", " ".join((v["name"] or "someone").split()), " → ".join(cam[c] for c in v["cameras"])]  # a name is Frigate's: on one line
        if v["doors"]:
            parts.append(", ".join(f"{words[d['indoors'], d['direction']]} {door[d['door']]}" for d in v["doors"]))
        out.append("  ".join(parts))
    return out


def smooth(points, settings):
    """A steady position, its circle of uncertainty and the pace: [time, x, y, radius, vx, vy].

    As a navigator does (a Kalman filter, constant velocity): place and pace are told together. Between two
    sightings the person goes on at their pace and the doubt grows, the more as a walker may have changed pace or
    direction (`pace_change_m_s2`); each sighting, known to `sighting_noise_m`, sets both right. Then what came after
    sets right each place but the last (Rauch, Tung and Striebel): else the way would go on straight past a turn."""
    r, q, out, doubt = settings["sighting_noise_m"] ** 2, settings["pace_change_m_s2"] ** 2, [], []
    for t, px, py in points:
        if not out:  # the pace is not known yet: any way, at a walk
            x, y, vx, vy, p11, p12, p22 = px, py, 0, 0, r, 0, settings["walk_speed_m_s"] ** 2
        else:
            dt = t - out[-1][0]
            x, y = x + vx * dt, y + vy * dt
            p11, p12, p22 = p11 + dt * (2 * p12 + dt * p22) + q * dt ** 4 / 4, p12 + dt * p22 + q * dt ** 3 / 2, p22 + q * dt * dt
            k1, k2, ex, ey = p11 / (p11 + r), p12 / (p11 + r), px - x, py - y
            x, y, vx, vy = x + k1 * ex, y + k1 * ey, vx + k2 * ex, vy + k2 * ey
            p11, p12, p22 = (1 - k1) * p11, (1 - k1) * p12, p22 - k2 * p12
            fast = math.hypot(vx, vy) / settings["max_speed_m_s"]
            if fast > 1:  # two sightings a blink apart can say anything: nobody goes faster
                vx, vy = vx / fast, vy / fast
        out.append([t, x, y, math.sqrt(p11), vx, vy])
        doubt.append((p11, p12, p22))
    for a, b, (p11, p12, p22) in reversed(list(zip(out, out[1:], doubt))):
        dt = b[0] - a[0]
        c12 = p12 + dt * p22
        m11, m12, m22 = p11 + dt * (p12 + c12) + q * dt ** 4 / 4, c12 + q * dt ** 3 / 2, p22 + q * dt * dt
        if det := m11 * m22 - m12 * m12:
            k = ((p11 + dt * p12) * m22 - p12 * m12) / det, (p12 * m11 - (p11 + dt * p12) * m12) / det, (c12 * m22 - p22 * m12) / det, (p22 * m11 - c12 * m12) / det
            for i in (1, 2):
                e, f = b[i] - a[i] - a[i + 3] * dt, b[i + 3] - a[i + 3]
                a[i], a[i + 3] = a[i] + k[0] * e + k[1] * f, a[i + 3] + k[2] * e + k[3] * f
    return out


def radius(last, seconds, settings):
    """The circle of a person last placed so many seconds ago: it grows at `drift_m_s` up to `doubt_reach_m`, then
    at `doubt_drift_m_s`. Measured on real passages: people are seen again within a few metres of where they were
    lost, however long after, or not at all."""
    return math.hypot(last[3], min(settings["drift_m_s"] * seconds, settings["doubt_reach_m"] + settings["doubt_drift_m_s"] * seconds))
