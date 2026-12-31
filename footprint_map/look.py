"""How unlike two people look: asked by the engine only when where they are does not tell who is who, and followed live
to give back to each what comes after an exchange of their tracks (`cross.py`).

The only part of the program that is not the standard library alone: it needs `openvino`, `numpy` and `Pillow`, and a
model that turns the image of a person into a vector, closer for one person than for two (`person-reidentification-retail-0286`
of Open Model Zoo). They are in the image `-look`, and loaded only when `watch --look=MODEL` asks for them.
An image is read in memory from Frigate, of which vectors are kept as long as the person is followed; nothing is written."""
import io
import threading
import time
import urllib.parse
import urllib.request

from . import cars, cross
from .site import SETTINGS


class Look:
    def __init__(self, frigate, model, s=SETTINGS):
        import numpy
        import openvino
        from PIL import Image
        self.np, self.Image, self.url = numpy, Image, frigate.rstrip("/")
        core = openvino.Core()
        self.model = core.compile_model(core.read_model(model), "CPU", {"INFERENCE_NUM_THREADS": 2})
        self.start(s)

    def start(self, s):
        self.s, self.boxes, self.live, self.known = s, {}, set(), {}
        self.names, self.mixed, self.kept = None, set(), {}
        self.now, self.seen, self.clock, self.watched, self.lock = {}, {}, {}, set(), threading.Lock()
        self.one = threading.Lock()  # the model answers one question at a time

    def follow(self, events, skip=()):
        """The people followed now: what is known of the others is forgotten. Returns them with what follows an exchange of
        two tracks given back to the right one (`cross.untangle`), but for those whose name is in `skip`."""
        self.boxes = {e["id"]: (e.get("data") or {}).get("box") for e in events}
        self.live = {e["id"] for e in events if not e.get("end_time")}
        self.known = {i: v for i, v in self.known.items() if i in self.boxes}
        # Frigate does not tell when it read a name: it is when it first comes, unknown for those there at the start.
        old, now = self.names, time.time()
        self.names = {e["id"]: (e.get("sub_label"), None if old is None else now if old.get(e["id"], (None,))[0] != e.get("sub_label") else old[e["id"]][1]) for e in events if e.get("sub_label")}
        with self.lock:
            last = max((L[-1][0] for L in self.seen.values()), default=0)
            lately = last - self.s["look_again_seconds"]  # one just found is told live before it is listed
            self.seen = {i: L for i, L in self.seen.items() if i in self.boxes or L[-1][0] > lately}
            self.now = {c: {i: q for i, q in here.items() if i in self.live or q[0] > lately} for c, here in self.now.items()}
            seen = {e["id"]: list(self.seen[e["id"]]) for e in events if e["id"] in self.seen and e.get("sub_label") not in skip}
        events, self.mixed = cross.untangle([{**e, "named_at": self.names[e["id"]][1]} if e["id"] in self.names else e for e in events], seen, self.s, self.kept)
        return events

    def told(self, camera, id, t, box, ended=False):
        """Live: where someone is in the image now, [x, y, w, h], 0 to 1. Their camera is looked at from now on, apart from
        who tells: Frigate is listened to meanwhile."""
        with self.lock:
            here = self.now.setdefault(camera, {})
            here[id] = t, box
            self.clock[camera] = t - time.monotonic()  # Frigate's time, which need not be ours
            if ended:  # held for a while after it was last seen: what was looked at since is the ground where they were
                del here[id]
                self.seen[id] = [q for q in self.seen.get(id, []) if q[0] <= t]
                if not self.seen[id]:
                    del self.seen[id]
            if not here or camera in self.watched:
                return
            self.watched.add(camera)
        threading.Thread(target=self.watch, args=(camera,), daemon=True).start()

    def watch(self, camera):
        """Looks at a camera every `cross_look_seconds`, until nobody was placed there lately."""
        while self.glance(camera, time.monotonic() + self.clock[camera]):
            time.sleep(self.s["cross_look_seconds"])

    def glance(self, camera, t):
        """How everyone looks in the image of a camera at this moment. False when nobody was placed there lately."""
        with self.lock:
            here = dict(self.now.get(camera, {}))
            people = {i: box for i, (at, box) in here.items() if t - at <= self.s["cross_box_seconds"]}
            if not people:
                self.watched.discard(camera)
                return False
        try:
            data = self.latest(camera)
            for i, v in self.vectors(data, people).items():
                hidden = max((_covered(people[i], box) for j, (_, box) in here.items() if j != i), default=0)
                with self.lock:
                    if i in self.now.get(camera, {}):
                        self.seen.setdefault(i, []).append((t, v, hidden, i))
        except Exception as e:  # they are not told apart at that moment, the watch goes on
            print(time.strftime("%Y-%m-%d %H:%M:%S"), "no image to look at:", e, flush=True)
        return True

    def latest(self, camera):
        with urllib.request.urlopen(f"{self.url}/api/{urllib.parse.quote(camera)}/latest.jpg?height=720", timeout=5) as f:
            return f.read()

    def __call__(self, a, b):
        """0 the same, 1 nothing in common; None when one of them cannot be compared: no image, or an infrared one."""
        a, b = self.vector(a), self.vector(b)
        return None if a is None or b is None else 1 - float(a @ b)

    def vector(self, id):
        if id in self.mixed:
            return None  # the image kept may be of either of the two
        now = time.monotonic()
        v, at, last = self.known.get(id, (None, None, False))
        if at is None or now - at > self.s["look_again_seconds"] and not last:
            ended = id not in self.live
            try:
                v, last = self.read(self.fetch(id), self.boxes[id]) if self.boxes.get(id) else None, ended
            except Exception as e:  # Frigate busy, no image kept, one cut short: they are not told apart, the watch goes on
                last = ended and getattr(e, "code", None) == 404  # none will come
                print(time.strftime("%Y-%m-%d %H:%M:%S"), "no image to compare:", e, flush=True)
            self.known[id] = v, now, last
        return v

    def fetch(self, id):
        with urllib.request.urlopen(f"{self.url}/api/events/{urllib.parse.quote(id)}/snapshot.jpg?bbox=0&timestamp=0", timeout=5) as f:
            return f.read()

    def read(self, data, box):
        """The vector of the person in a box (0 to 1 in the image: x, y, width, height), of length 1. None from an infrared image."""
        return self.vectors(data, {0: box}).get(0)

    def vectors(self, data, boxes):
        """The same for several people of one image: {id: vector}, none from an infrared one."""
        image, out = self.Image.open(io.BytesIO(data)).convert("RGB"), {}
        small = image.resize((96, 54))
        rows = [[small.getpixel((x, y)) for x in range(96)] for y in range(54)]
        if cars.colour(rows, (0, 0, 1, 1), light=0) is None:
            return out
        (w, h), (_, _, high, wide) = image.size, self.model.input(0).shape
        for id, (x, y, bw, bh) in boxes.items():
            person = image.crop((max(0, int(x * w)), max(0, int(y * h)), int((x + bw) * w), int((y + bh) * h))).resize((wide, high), self.Image.BILINEAR)
            with self.one:
                v = self.model(self.np.asarray(person, self.np.float32)[:, :, ::-1].transpose(2, 0, 1)[None])[0].ravel().copy()  # blue first
            out[id] = v / self.np.linalg.norm(v)
        return out


def _covered(a, b):
    """How much of a box another one covers, 0 to 1."""
    x, y = (max(0, min(a[k] + a[k + 2], b[k] + b[k + 2]) - max(a[k], b[k])) for k in (0, 1))
    return x * y / (a[2] * a[3] or 1)
