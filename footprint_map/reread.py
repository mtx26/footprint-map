"""Reads the recordings again around who Frigate found, to follow them better than live: the whole image, a more careful
model, and a way decided knowing what comes next. What it finds has the shape of Frigate's own list, so doors, links and
cars are told by the same engine. The journal goes in a folder of its own: that of `watch` is only read.

Not the standard library alone: it needs `onnxruntime` (or `onnxruntime-webgpu`, for a graphics chip), `numpy` and `av`, and a model of the D-FINE family (Apache 2.0) that
gives `logits` and `pred_boxes`; and `Pillow` with a model that turns the image of a person into a vector, when how they
look is compared (`--look`). Images are read in memory from Frigate, one after the other; none is written, nor any vector."""
import concurrent.futures
import http.client
import io
import itertools
import json
import math
import os
import threading
import time
import urllib.parse
import urllib.request

from . import cars as carlib
from . import engine, watch
from .camera import Camera
from .site import fitted


def periods(events, s):
    """When to read again: around each person found, those close in time together."""
    out = []
    for a, b in sorted((e["start_time"] - s["reread_margin_seconds"], (e.get("end_time") or e["start_time"]) + s["reread_margin_seconds"]) for e in events):
        if out and a <= out[-1][1]:
            out[-1][1] = max(b, out[-1][1])
        else:
            out.append([a, b])
    return out


def _get(url):
    with urllib.request.urlopen(url, timeout=60) as f:
        return f.read()


def recorded(frigate, camera, a, b):
    """The images of a camera between two times: (time, frame). A recording is asked for whole, one at a time: cut, it
    would start at the image before, and the times would be wrong."""
    import av
    url = f"{frigate.rstrip('/')}/api/{urllib.parse.quote(camera)}"
    for r in sorted(json.loads(_get(f"{url}/recordings?after={a}&before={b}")), key=lambda r: r["start_time"]):
        start, end = r["start_time"], r["end_time"]
        try:
            with av.open(io.BytesIO(_get(f"{url}/start/{start + .01}/end/{end - .01}/clip.mp4"))) as film:
                for frame in film.decode(video=0):
                    if a <= start + frame.time <= b:
                        yield start + frame.time, frame
        except (OSError, av.FFmpegError) as e:  # erased meanwhile, or cut short: the others are read
            print(time.strftime("%Y-%m-%d %H:%M:%S"), f"{camera}: a recording cannot be read:", e, flush=True)


def anew(frames):
    """The images not shown before: a video can go back a second, the same to the last pixel, and who walks there would walk
    twice. One that stays is kept."""
    shown, last, kept = set(), None, False
    for t, frame in frames:
        k = hash(bytes(frame.planes[0]))
        kept = k not in shown or kept and k == last
        shown.add(k)
        last = k
        if kept:
            yield t, frame


def _shared(a, b):
    """The ground two boxes [x1, y1, x2, y2] share, over both and over the smaller."""
    both = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))
    one, two = ((c[2] - c[0]) * (c[3] - c[1]) for c in (a, b))
    return both / (one + two - both or 1), both / (min(one, two) or 1)


def once(found):
    """Each person once: found = [(score, box, cut)], cut when the box ends where its part of the image does."""
    out = []
    for score, box, cut in sorted(found, key=lambda f: (f[2], -f[0])):
        if all(both < .5 and not (cut and small > .5) for both, small in (_shared(box, o) for _, o in out)):
            out.append((score, box))
    return out


def look(frames, find, s, there=(), second=None):
    """Who is in the images of a camera, [(time, [(score, box)])]: now and then first, then each image around whoever may be
    there, as long as someone new is found. frames: [(time, image)]; find: who is in one; there: when Frigate saw someone
    there, [(start, end)], read whole: who passes in two seconds can be missed between two looks. second: who is asked again,
    slower and better than `find`, where someone is near and nobody was told clearly."""
    seen, times = {}, [t for t, _ in frames]
    todo, last = {k for k, t in enumerate(times) if any(a - s["reread_around_seconds"] <= t <= b + s["reread_around_seconds"] for a, b in there)}, -math.inf
    for k, t in enumerate(times):
        if t - last >= s["reread_glance_seconds"] - .01 or k == len(times) - 1:
            todo.add(k)
            last = t
    while todo:
        for k in sorted(todo):
            seen[k] = find(frames[k][1])
        near = [times[k] for k in todo if any(score >= s["reread_glance_score"] for score, _ in seen[k])]
        todo = {k for k, t in enumerate(times) if k not in seen and any(abs(t - n) <= s["reread_around_seconds"] + .01 for n in near)}
    best = {k: max((score for score, _ in found), default=0) for k, found in seen.items()}
    near = [(times[k], box) for k, found in seen.items() for score, box in found if score >= s["reread_glance_score"]]
    for k in sorted(seen) if second else ():
        around = [box for t, box in near if abs(times[k] - t) <= s["reread_around_seconds"] + .01]
        if around and best[k] < s["reread_glance_score"]:
            # It goes on with a way, and never starts one: alone, it takes a statue for a person, and one person for two.
            more = [(min(score, s["reread_sure"] - .01), box, False) for score, box in second(frames[k][1], around)]
            seen[k] = once(more + [(score, box, False) for score, box in seen[k]])
    return [(times[k], seen[k]) for k in sorted(seen)]


def _stuck():
    print(time.strftime("%Y-%m-%d %H:%M:%S"), "the model does not answer: stopping", flush=True)
    os._exit(1)


class People:
    """The people in an image, looked at in squares as high as it is, so that those far away stay large enough."""
    def __init__(self, model, s, threads=1):
        import numpy
        import onnxruntime
        have, options = onnxruntime.get_available_providers(), onnxruntime.SessionOptions()
        options.intra_op_num_threads = threads
        self.net = onnxruntime.InferenceSession(model, options, providers=[p for p in ("WebGpuExecutionProvider", "CPUExecutionProvider") if p in have])
        self.names = self.net.get_inputs()[0].name, [o.name for o in self.net.get_outputs()]
        self.np, self.s, self.side, self.looks = numpy, s, 640, 0
        self.start()

    def start(self):
        """Another camera, or another time: what was seen before tells nothing."""
        self.before = {}

    def small(self, frame):
        """An image as high as the squares it is looked at in, in the two bytes a dot or less it is kept in meanwhile."""
        return frame.reformat(width=max(self.side, round(frame.width * self.side / frame.height / 2) * 2), height=self.side, format="yuv420p")

    def __call__(self, frame, around=None):
        """[(score, [x1, y1, x2, y2])], in heights of the image; around: only in the squares that hold a part of these boxes."""
        n, wide = self.side, frame.width
        image = frame.to_ndarray(format="rgb24")
        count, found = math.ceil(wide / n), []
        for i in range(count):
            left = round(i * (wide - n) / max(1, count - 1))
            if around is not None and not any(x1 * n < left + n and x2 * n > left for x1, _, x2, _ in around):
                continue
            part = image[:, left:left + n]
            small = part.reshape(n // 4, 4, n // 4, 4, 3).mean((1, 3, 4))
            old = self.before.get(left)
            if old and (abs(small - old[0]) > self.s["reread_still_light"]).mean() <= self.s["reread_still_share"]:
                found += old[1]
                continue
            self.looks += 1
            given = self.np.ascontiguousarray(part.transpose(2, 0, 1)[None], self.np.float32) / 255
            stuck = threading.Timer(self.s["reread_stuck_seconds"], _stuck)  # a chip that hangs never answers: nothing else ends it
            stuck.daemon = True
            stuck.start()
            try:
                told, here = dict(zip(self.names[1], self.net.run(None, {self.names[0]: given}))), []
            finally:
                stuck.cancel()
            scores = 1 / (1 + self.np.exp(-told["logits"][0][:, 0]))  # the first class is a person
            for k in self.np.flatnonzero(scores >= self.s["reread_maybe"]):
                x, y, w, h = map(float, told["pred_boxes"][0][k])
                cut = left > 0 and x - w / 2 < .01 or left + n < wide and x + w / 2 > .99
                here.append((float(scores[k]), [x - w / 2 + left / n, y - h / 2, x + w / 2 + left / n, y + h / 2], cut))
            self.before[left] = small, here
            found += here
        return once(found)


class Wear:
    """How people look, as vectors: closer for one person than for two. The model is of the SigLIP 2 NaFlex family, trained
    to tell people apart: it takes an image cut in tiles of 16 dots, 11 across and 22 down here."""
    def __init__(self, model, s, threads=1):
        import numpy
        import onnxruntime
        from PIL import Image
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = threads
        self.net = onnxruntime.InferenceSession(model, options, providers=["CPUExecutionProvider"])
        self.np, self.Image, self.s, self.looks = numpy, Image, s, 0

    def __call__(self, frame, boxes):
        """The vector of the person in each box [x1, y1, x2, y2], in heights of the image; none from an infrared image."""
        np, image = self.np, frame.to_image()
        small = image.resize((96, 54))
        if carlib.colour([[small.getpixel((x, y)) for x in range(96)] for y in range(54)], (0, 0, 1, 1), light=0) is None:
            return []
        out = []
        for x1, y1, x2, y2 in boxes:
            h = image.height
            part = image.crop((max(0, int(x1 * h)), max(0, int(y1 * h)), int(x2 * h), int(y2 * h))).resize((176, 352), self.Image.BILINEAR)
            tiles = (np.asarray(part, np.float32) / 127.5 - 1).reshape(22, 16, 11, 16, 3).transpose(0, 2, 1, 3, 4).reshape(242, 768)
            given, real = np.zeros((1, 256, 768), np.float32), np.zeros((1, 256), np.int64)
            given[0, :242], real[0, :242] = tiles, 1
            v = self.net.run(None, {"pixel_values": given, "pixel_attention_mask": real, "spatial_shapes": np.array([[22, 11]], np.int64)})[0].ravel()
            self.looks += 1
            out.append((v / np.linalg.norm(v)).tolist())
        return out


def worn(frames, images, wear, s):
    """How those found for sure look, now and then: {(time, box): vector}. Not who is behind someone else."""
    out, at, last = {}, dict(frames), -math.inf
    for t, found in images:
        sure = [tuple(box) for score, box in found if score >= s["reread_sure"]]
        clear = [b for b in sure if all(o is b or _over(b, o) <= s["cross_hidden_share"] for o in sure)]
        if clear and t - last >= s["reread_look_seconds"] - .01:
            last = t
            out.update(zip([(t, b) for b in clear], wear(at[t], clear)))
    return out


def _over(a, b):
    """The part of a box another one covers."""
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1])) / ((a[2] - a[0]) * (a[3] - a[1]) or 1)


def mean(vectors):
    """What several images of one person have in common, of length 1; None from none."""
    total = [sum(q) for q in zip(*vectors)]
    long = math.hypot(*total)
    return [q / long for q in total] if long else None


def unlike(a, b):
    """0 the same, 1 nothing in common; None when one of them is not known."""
    return None if a is None or b is None else 1 - sum(p * q for p, q in zip(a, b))


def _seen(way, looks):
    return [(k, looks[t, tuple(box)]) for k, (t, box, _) in enumerate(way) if (t, tuple(box)) in looks]


def _one_each(way, looks, s):
    """A way cut where someone else goes on with it: how they look changes there, and stays changed."""
    V, n, most = _seen(way, looks), s["reread_look_times"], s["reread_look_most"]
    change = [(unlike(mean(v for _, v in V[max(0, k - most):k]), mean(v for _, v in V[k:k + most])), V[k][0]) for k in range(n, len(V) - n + 1)]
    far, k = max(change, default=(0, 0))
    return [way] if far <= s["reread_look_apart"] else _one_each(way[:k], looks, s) + _one_each(way[k:], looks, s)


def _middle(b):
    return (b[0] + b[2]) / 2, (b[1] + b[3]) / 2, b[3] - b[1]


def _off(a, b, on=(0, 0)):
    """How far apart two boxes are, in heights of a person, `on` being the way made meanwhile; None: not the same person."""
    (x, y, h), (u, v, k) = _middle(a), _middle(b)
    return math.hypot(u - x - on[0], v - y - on[1]) / max(h, k) if .5 < k / h < 2 else None


def _parted(way, ways):
    """A way cut where another one, whole, lies between two of its images: one person who went away and came back."""
    for k, (p, q) in enumerate(zip(way, way[1:]), 1):
        if any(p[0] < w[0][0] and w[-1][0] < q[0] for w in ways):
            return [way[:k]] + _parted(way[k:], ways)
    return [way]


def _let_go(way, ways, s):
    """A way up to where it was last sure, when another one starts after that: its last, faint boxes are on a thing they passed."""
    k = max((k for k, p in enumerate(way, 1) if p[2] >= s["reread_sure"]), default=len(way))
    return way[:k] if any(way[k - 1][0] < w[0][0] <= way[-1][0] for w in ways) else way


def _whole(ways, looks, s):
    """The ways, those two that are one person seen in turns made one: the box of someone who bends down, or passes another, can
    leap far enough to start a second way while the first goes on with what is left of them."""
    def one(a, b):
        if a[0][0] > b[-1][0] or b[0][0] > a[-1][0]:
            return False
        seen = {t: box for t, box, score in a if score >= s["reread_sure"]}
        both = sum(_shared(seen[t], box)[1] < .5 for t, box, score in b if score >= s["reread_sure"] and t in seen)
        far = unlike(*(mean(v for _, v in _seen(w, looks)) for w in (a, b)))
        if both >= s["reread_times"] or far is None or far > s["reread_look_alone"]:
            return False
        near = []
        for t, box, _ in b:
            if a[0][0] <= t <= a[-1][0]:
                q = min(a, key=lambda p: abs(p[0] - t))
                off = _off(q[1], box)
                near.append(off is not None and off < s["reread_step"] + s["reread_pace"] * abs(q[0] - t))
        return sum(near) > len(near) / 2
    ways = list(ways)
    while pair := next(((a, b) for k, a in enumerate(ways) for b in ways[k + 1:] if one(a, b)), None):
        best = {}
        for p in (*pair[0], *pair[1]):
            best[p[0]] = max(best.get(p[0], p), p, key=lambda q: q[2])
        ways = [w for w in ways if all(w is not p for p in pair)] + [[best[t] for t in sorted(best)]]
    return ways


def follow(images, s, looks=None):
    """The way of each person through the images of a camera: images = [(time, [(score, box)])], gives [[(time, box, score)]].
    Who is found for sure is matched first, then who may be (as ByteTrack does); the pieces are then joined, the closest first.
    looks: how they look at some of these moments (`worn`): a way two people share is cut, and never joined again."""
    ways, live = [], []
    for t, found in images:
        live, left = [w for w in live if t - w[-1][0] <= s["reread_lost_seconds"]], list(found)
        for least in (s["reread_sure"], s["reread_maybe"]):
            pairs = []
            for w in live:
                if w[-1][0] == t:
                    continue
                (t0, first, _), (t1, last, _) = w[-4:][0], w[-1]
                (x0, y0, _), (x1, y1, _) = _middle(first), _middle(last)
                k = min(t - t1, 1) / max(t1 - t0, s["reread_every_seconds"])  # they go on as they went, for a second at most
                for f in left:
                    off = _off(last, f[1], ((x1 - x0) * k, (y1 - y0) * k)) if f[0] >= least else None
                    if off is not None and off < s["reread_step"] + s["reread_pace"] * (t - t1):
                        pairs.append((off, len(pairs), w, f))
            for _, _, w, f in sorted(pairs, key=lambda p: p[:2]):
                if w[-1][0] < t and f in left:
                    w.append((t, f[1], f[0]))
                    left.remove(f)
        for score, box in left:
            if score >= s["reread_sure"]:
                live.append([(t, box, score)])
                ways.append(live[-1])
    ways = [w for w in ways if sum(p[2] >= s["reread_sure"] for p in w) >= s["reread_times"]]
    looks = looks or {}
    ways = [piece for w in ways for piece in _one_each(w, looks, s)]
    ways = [_let_go(w, ways, s) for w in ways]
    while True:
        pairs = []
        for a in ways:
            for b in ways:
                gap = b[0][0] - a[-1][0]
                off = _off(a[-1][1], b[0][1]) if 0 < gap <= s["reread_join_seconds"] else None
                if off is not None and off < s["reread_step"] + s["reread_pace"] * gap and (unlike(*(mean(v for _, v in _seen(w, looks)) for w in (a, b))) or 0) <= s["reread_look_apart"]:
                    pairs.append((off, len(pairs), a, b))
        if not pairs:
            break
        _, _, a, b = min(pairs, key=lambda p: p[:2])
        a += b
        ways = [w for w in ways if w is not b]
    ways = [w for w in _whole(ways, looks, s) if max(p[2] for p in w) >= s["reread_still_score"] or max(_off(w[0][1], p[1]) or 0 for p in w) > s["reread_step"]]
    return [piece for w in ways for piece in _parted(w, ways)]


def as_events(camera, ways, wide):
    """The ways as Frigate would list them, places from 0 to 1 in the image, `wide` heights wide."""
    out = []
    for w in ways:
        boxes = [[[x1 / wide, y1, (x2 - x1) / wide, y2 - y1], t] for t, (x1, y1, x2, y2), _ in w]
        out.append({"id": f"{w[0][0]:.3f}-{camera}-{len(out)}", "camera": camera, "label": "person", "sub_label": None, "start_time": w[0][0], "end_time": w[-1][0],
                    "data": {"path_data": [[[x + w_ / 2, min(1, y + h)], t] for (x, y, w_, h), t in boxes], "boxes": boxes}})
    return out


def outside(g, found):
    """Those who were found, without their places seen through a glazed building. They are in it: its sill hides their feet, which
    seem to be on the ground far behind. Who was seen there only is nobody outside."""
    glazed = {e["id"] for e in g.site["elements"] if e["does"] == "enclosed" and e.get("fix", {}).get("see_through")}
    cams = {c.get("frigate", c["id"]): Camera(c) for c in g.site["cameras"] if fitted(c)}

    def through(cam, u, v):
        p = cam.place(u * cam.W, v * cam.H, g.set["correction_max_m"], g.set["correction_spread"])
        n = int(math.dist(p[:2], (cam.x, cam.y)) / g.step) if p else 0
        return g.step * sum(g.zone.get(g.at(cam.x + (p[0] - cam.x) * k / n, cam.y + (p[1] - cam.y) * k / n)) in glazed for k in range(1, n)) > g.set["reread_glass_m"]
    told = [{**e, "data": {**e["data"], "path_data": [q for q in e["data"]["path_data"] if not through(cams[e["camera"]], *q[0])]}} for e in found]
    return [e for e in told if e["data"]["path_data"]]


def got_out(g, found, parked):
    """Those who were found, from when they are out of the parked car they were first seen in. The model finds people through a
    windscreen: who gets in beside someone still seen outside would be one person more. Who was seen there only is left out."""
    cams, s = carlib._cameras(g), g.set

    def seated(e, box, t):
        """Whether a car hides the ground under someone whose head is over it: 2 when it is on the near side, where nobody
        standing has their feet hidden."""
        (cam, c), (x, y, w, h) = cams[e["camera"]], box
        feet = cam.place((x + w / 2) * cam.W, min(1, y + h) * cam.H, s["correction_max_m"], s["correction_spread"])
        car = feet and carlib.hidden(g, c, feet, [r for r in parked if r["start"] <= t and (r["end"] is None or t <= r["end"])])
        head = car and cam.ground((x + w / 2) * cam.W, y * cam.H, s["person_height_m"])
        return 0 if not head or head[2] < 0 else 2 if head[2] < car[0] else head[2] < car[1]
    out = []
    for e in found:
        first = list(itertools.takewhile(lambda q: q[0], ((seated(e, *b), b[1]) for b in e["data"]["boxes"])))
        till = first[-1][1] if sum(q == 2 for q, _ in first) > len(first) / 2 else -math.inf  # once is someone who bends down behind it
        path = [q for q in e["data"]["path_data"] if q[1] > till]
        if path:
            out.append({**e, "data": {**e["data"], "path_data": path, "boxes": [b for b in e["data"]["boxes"] if b[1] > till]}})
    return out


def named(found, events, s):
    """Gives back the names Frigate read, each to who was where it had seen them, most of the time. Of two people one camera sees
    at once, one only has a name: who was seen with it longer."""
    names = {}
    for e in events:
        path = (e.get("data") or {}).get("path_data") or []
        if not e.get("sub_label") or not path:
            continue
        near = {}
        for k, f in enumerate(found):
            if f["camera"] == e["camera"]:
                near[k] = sum(any(abs(b[1] - t) <= s["reread_name_seconds"] and abs(b[0][0] + b[0][2] / 2 - x) <= b[0][2] and abs(b[0][1] + b[0][3] - y) <= b[0][3] / 2 for b in f["data"]["boxes"]) for (x, y), t in path)
        best = sorted(near, key=near.get)[-2:]
        if best and near[best[-1]] > len(path) / 2 and (len(best) == 1 or near[best[0]] < near[best[-1]]):
            name, seen = e["sub_label"][0] if isinstance(e["sub_label"], list) else e["sub_label"], names.setdefault(best[-1], {})
            seen[name] = seen.get(name, 0) + near[best[-1]]

    def other(k, name):
        return any(names[j].get(name, 0) > names[k][name] and f["camera"] == found[k]["camera"] and f["start_time"] < found[k]["end_time"] and found[k]["start_time"] < f["end_time"]
                   for j, f in enumerate(found) if j in names)
    names = {k: [n for n in seen if not other(k, n)] for k, seen in names.items()}
    return [{**f, "sub_label": names[k][0]} if len(names.get(k, ())) == 1 else f for k, f in enumerate(found)]


def passage(g, frigate, heard, a, b, people, second=None, wear=None):
    """The people of all the cameras between two times: what Frigate would have listed, and how each looks {id: vector}."""
    s, found, looked, read = g.set, [], {}, []
    with concurrent.futures.ThreadPoolExecutor(1) as aside:  # how they look is worked out on the processor meanwhile
        asked = None
        for camera in dict.fromkeys(c.get("frigate", c["id"]) for c in g.site["cameras"] if fitted(c)):
            for who in filter(None, (people, second)):
                who.start()
            images, looks, frames, last, wide = [], [], [], -math.inf, 1
            there = [(e["start_time"], e["end_time"]) for e in heard if e["camera"] == camera]

            def block():
                nonlocal asked
                seen = look(frames, people, s, there, second)
                images.extend(seen)
                if wear:
                    if asked:
                        asked.result()  # one block waits at most: they hold images in memory
                    asked = aside.submit(worn, list(frames), seen, wear, s)
                    looks.append(asked)
                frames.clear()
            for t, frame in anew(recorded(frigate, camera, a, b)):
                if t - last >= s["reread_every_seconds"] - .01:
                    last, wide = t, frame.width / frame.height
                    if frames and t - frames[0][0] >= s["reread_block_seconds"]:  # not all kept in memory at once
                        block()
                    frames.append((t, people.small(frame)))
            block()
            read.append((camera, images, looks, wide))
        for camera, images, asked, wide in read:
            looks = {k: v for part in asked for k, v in part.result().items()}
            ways = follow(images, s, looks)
            told = as_events(camera, ways, wide)
            found += outside(g, told)
            looked.update((e["id"], mean(v for _, v in _seen(w, looks))) for e, w in zip(told, ways))
    return found, looked


def others(found, looked, s):
    """Whether two ways are of two people, by how they look. Someone alone may look quite unlike themselves out of the sun, and
    another camera gives a coat another colour: there, only where they were tells. When someone else was seen at the same time as
    one of the two, it may be them, and less is enough."""
    camera = {e["id"]: e["camera"] for e in found}
    company = {a["id"] for a in found for b in found if a is not b and a["start_time"] < b["end_time"] and b["start_time"] < a["end_time"]}

    def two(a, b):
        most = s["reread_look_company"] if a in company or b in company else s["reread_look_alone"] if camera[a] == camera[b] else math.inf
        return (unlike(looked.get(a), looked.get(b)) or 0) > most
    return two


def visits(g, found, looked, state, skip=()):
    """The visits of who was found, by the engine of the live map. state: the folder of `watch`, for its cars."""
    parked = [r for r in carlib.known(g, state, time.time()) if r["kind"] == "parked"]
    found = got_out(g, found, parked)
    return engine.run(g, found, skip, parked, lambda a, b: unlike(looked.get(a), looked.get(b)), others(found, looked, g.set))["visits"]


def _write(path, text):
    """All of it or nothing: the map may be reading."""
    with open(path + ".new", "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(path + ".new", path)


def write(g, out, found, V, spans):
    _write(os.path.join(out, "events.json"), json.dumps(found))
    _write(os.path.join(out, "journal.txt"), "".join(line + "\n" for line in engine.journal(V, g)))
    _write(os.path.join(out, "journal.jsonl"), "".join(json.dumps(v, ensure_ascii=False) + "\n" for v in V))
    _write(os.path.join(out, "read.json"), json.dumps(spans))


def kept(out):
    """What was read before: the people, the visits and the times read."""
    def told(name, read):
        try:
            with open(os.path.join(out, name), encoding="utf-8") as f:
                return read(f)
        except FileNotFoundError:
            return []
    return told("events.json", json.load), told("journal.jsonl", lambda f: [json.loads(line) for line in f]), told("read.json", json.load)


def due(heard, spans, now, s):
    """What is to be read now: the periods that hold someone not read yet, over long enough for the recording to be whole.
    Someone still there keeps their period waiting, `reread_wait_seconds` at most: read then, it is again once they left."""
    done = [e for e in heard if e.get("end_time")]
    new = [e for e in done if not any(a <= e["start_time"] and e["end_time"] <= b for a, b in spans)]
    late = now - s["reread_settle_seconds"]
    there = [e["start_time"] for e in heard if not e.get("end_time") and now - e["start_time"] < s["reread_wait_seconds"]]
    return [[a, b] for a, b in periods(done, s) if b < late and any(a <= e["start_time"] <= b for e in new) and not any(t <= b + s["link_seconds"] for t in there)]


def again(g, before, span, new, looked, state, skip=()):
    """The people, the visits and the times read, once a period was: only the visits it can change are told again."""
    (found, V, spans), (a, b), s = before, span, g.set
    found = sorted([f for f in found if f["end_time"] < a or f["start_time"] > b] + new, key=lambda f: f["start_time"])
    cut = a  # back to a time nobody was there for longer than two sightings of one person can be apart
    for f in sorted(found, key=lambda f: -f["end_time"]):
        if f["end_time"] >= cut - s["link_seconds"]:
            cut = min(cut, f["start_time"])
    near = [f for f in found if f["start_time"] >= cut]
    old = time.time() - s["keep_days"] * 86400
    V = [v for v in V if old < v["start"] and v["end"] < cut] + visits(g, near, looked, state, skip)
    return [f for f in found if f["start_time"] > old], V, sorted([p for p in spans if p[1] > old and not (a <= p[0] and p[1] <= b)] + [span])


def run(g, frigate, state, out, model, since=None, until=None, skip=(), second=None, looks=None):
    """The journal of the people between two times, read again; without `until`, of each passage once it is over, for ever.
    The files of the models: model finds people, second is asked where that one is not sure, looks compares them."""
    s = g.set
    if os.path.realpath(state) == os.path.realpath(out):
        raise ValueError("the journal read again goes in a folder of its own")
    os.makedirs(out, exist_ok=True)
    people, second, wear = People(model, s), second and People(second, s), looks and Wear(looks, s)
    looked, now = {}, kept(out)
    while True:
        try:
            t = until or time.time()
            heard = [e for e in watch.fetch(frigate, since or t - s["window_seconds"]) if e["start_time"] < t and e.get("sub_label") not in skip]
            for a, b in periods([e for e in heard if e.get("end_time")], s) if until else due(heard, now[2], t, s):
                start = time.monotonic()
                there = [e for e in heard if e.get("end_time")]
                new, how = passage(g, frigate, there, a, b, people, second, wear)
                looked = {**{f["id"]: looked[f["id"]] for f in now[0] if f["id"] in looked and f["end_time"] > a - s["window_seconds"]}, **how}
                now = again(g, now, [a, b], named(new, there, s), looked, state, skip)
                write(g, out, *now)
                print(time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(a)), f"{b - a:.0f} s read again in {time.monotonic() - start:.0f} s, {len(new)} ways; {people.looks} looks so far, {second.looks if second else 0} second ones, {wear.looks if wear else 0} to compare", flush=True)
        except (OSError, ValueError, http.client.HTTPException) as e:  # Frigate restarting must not stop it; a graphics chip that failed does: started again, it is asked anew
            if until:
                raise
            print(time.strftime("%Y-%m-%d %H:%M:%S"), "not read again:", e, flush=True)
        if until:
            return now[1]
        time.sleep(s["reread_poll_seconds"])
