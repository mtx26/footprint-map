"""Reads the recordings again around who Frigate found, to follow them better than live: the whole image, a more careful
model, and a way decided knowing what comes next. What it finds has the shape of Frigate's own list, so doors, links and
cars are told by the same engine. The journal goes in a folder of its own: that of `watch` is only read.

Not the standard library alone: it needs `onnxruntime` (or `onnxruntime-webgpu`, for a graphics chip), `numpy` and `av`, and a model of the D-FINE family (Apache 2.0) that
gives `logits` and `pred_boxes`. Images are read in memory from Frigate, one after the other; none is written."""
import io
import json
import math
import os
import time
import urllib.parse
import urllib.request

from . import cars as carlib
from . import engine, watch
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


def look(frames, find, s, there=()):
    """Who is in the images of a camera, [(time, [(score, box)])]: now and then first, then each image around whoever may be
    there, as long as someone new is found. frames: [(time, image)]; find: who is in one; there: when Frigate saw someone
    there, [(start, end)], read whole: who passes in two seconds can be missed between two looks."""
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
    return [(times[k], seen[k]) for k in sorted(seen)]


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

    def __call__(self, frame):
        """[(score, [x1, y1, x2, y2])], in heights of the image."""
        n, wide = self.side, frame.width
        image = frame.to_ndarray(format="rgb24")
        count, found = math.ceil(wide / n), []
        for i in range(count):
            left = round(i * (wide - n) / max(1, count - 1))
            part = image[:, left:left + n]
            small = part.reshape(n // 4, 4, n // 4, 4, 3).mean((1, 3, 4))
            old = self.before.get(left)
            if old and (abs(small - old[0]) > self.s["reread_still_light"]).mean() <= self.s["reread_still_share"]:
                found += old[1]
                continue
            self.looks += 1
            given = self.np.ascontiguousarray(part.transpose(2, 0, 1)[None], self.np.float32) / 255
            told, here = dict(zip(self.names[1], self.net.run(None, {self.names[0]: given}))), []
            scores = 1 / (1 + self.np.exp(-told["logits"][0][:, 0]))  # the first class is a person
            for k in self.np.flatnonzero(scores >= self.s["reread_maybe"]):
                x, y, w, h = map(float, told["pred_boxes"][0][k])
                cut = left > 0 and x - w / 2 < .01 or left + n < wide and x + w / 2 > .99
                here.append((float(scores[k]), [x - w / 2 + left / n, y - h / 2, x + w / 2 + left / n, y + h / 2], cut))
            self.before[left] = small, here
            found += here
        return once(found)


def _middle(b):
    return (b[0] + b[2]) / 2, (b[1] + b[3]) / 2, b[3] - b[1]


def _off(a, b, on=(0, 0)):
    """How far apart two boxes are, in heights of a person, `on` being the way made meanwhile; None: not the same person."""
    (x, y, h), (u, v, k) = _middle(a), _middle(b)
    return math.hypot(u - x - on[0], v - y - on[1]) / max(h, k) if .5 < k / h < 2 else None


def follow(images, s):
    """The way of each person through the images of a camera: images = [(time, [(score, box)])], gives [[(time, box, score)]].
    Who is found for sure is matched first, then who may be (as ByteTrack does); the pieces are then joined, the closest first."""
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
    while True:
        pairs = []
        for a in ways:
            for b in ways:
                gap = b[0][0] - a[-1][0]
                off = _off(a[-1][1], b[0][1]) if 0 < gap <= s["reread_join_seconds"] else None
                if off is not None and off < s["reread_step"] + s["reread_pace"] * gap:
                    pairs.append((off, len(pairs), a, b))
        if not pairs:
            break
        _, _, a, b = min(pairs, key=lambda p: p[:2])
        a += b
        ways = [w for w in ways if w is not b]
    return [w for w in ways if max(p[2] for p in w) >= s["reread_still_score"] or max(_off(w[0][1], p[1]) or 0 for p in w) > s["reread_step"]]


def as_events(camera, ways, wide):
    """The ways as Frigate would list them, places from 0 to 1 in the image, `wide` heights wide."""
    out = []
    for w in ways:
        boxes = [[[x1 / wide, y1, (x2 - x1) / wide, y2 - y1], t] for t, (x1, y1, x2, y2), _ in w]
        out.append({"id": f"{w[0][0]:.3f}-{camera}-{len(out)}", "camera": camera, "label": "person", "sub_label": None, "start_time": w[0][0], "end_time": w[-1][0],
                    "data": {"path_data": [[[x + w_ / 2, min(1, y + h)], t] for (x, y, w_, h), t in boxes], "boxes": boxes}})
    return out


def named(found, events, s):
    """Gives back the names Frigate read, each to who was where it had seen them, most of the time."""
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
            names.setdefault(best[-1], set()).add(e["sub_label"][0] if isinstance(e["sub_label"], list) else e["sub_label"])
    return [{**f, "sub_label": next(iter(names[k]))} if len(names.get(k, ())) == 1 else f for k, f in enumerate(found)]


def run(g, frigate, state, out, model, since, until, skip=()):
    """The journal of the people between two times, read again. Returns the visits."""
    s, find = g.set, People(model, g.set)
    if os.path.realpath(state) == os.path.realpath(out):
        raise ValueError("the journal read again goes in a folder of its own")
    os.makedirs(out, exist_ok=True)
    heard = [e for e in watch.fetch(frigate, since) if e["start_time"] < until and e.get("end_time") and e.get("sub_label") not in skip]
    found, looked = [], 0
    for a, b in periods(heard, s):
        for camera in dict.fromkeys(c.get("frigate", c["id"]) for c in g.site["cameras"] if fitted(c)):
            find.start()
            images, frames, last, wide = [], [], -math.inf, 1
            there = [(e["start_time"], e["end_time"]) for e in heard if e["camera"] == camera]
            for t, frame in recorded(frigate, camera, a, b):
                if t - last >= s["reread_every_seconds"] - .01:
                    last, wide = t, frame.width / frame.height
                    if frames and t - frames[0][0] >= s["reread_block_seconds"]:  # not all kept in memory at once
                        images += look(frames, find, s, there)
                        frames = []
                    frames.append((t, find.small(frame)))
            images += look(frames, find, s, there)
            looked += len(images)
            found += as_events(camera, follow(images, s), wide)
        print(time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(a)), f"{b - a:.0f} s read again, {looked} images so far, {find.looks} looks", flush=True)
    found = named(found, heard, s)
    with open(os.path.join(out, "events.json"), "w", encoding="utf-8") as f:
        json.dump(found, f)
    parked = [r for r in carlib.known(g, state, time.time()) if r["kind"] == "parked"]
    V = engine.run(g, found, skip, parked)["visits"]
    with open(os.path.join(out, "journal.jsonl"), "w", encoding="utf-8") as f:
        f.writelines(json.dumps(v, ensure_ascii=False) + "\n" for v in V)
    with open(os.path.join(out, "journal.txt"), "w", encoding="utf-8") as f:
        f.writelines(line + "\n" for line in engine.journal(V, g))
    return V
