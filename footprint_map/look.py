"""How unlike two people look: asked by the engine only when where they are does not tell who is who.

The only part of the program that is not the standard library alone: it needs `openvino`, `numpy` and `Pillow`, and a
model that turns the image of a person into a vector, closer for one person than for two (`person-reidentification-retail-0286`
of Open Model Zoo). They are in the image `-look`, and loaded only when `watch --look=MODEL` asks for them.
An image is read in memory from Frigate, of which a vector is kept as long as the person is followed; nothing is written."""
import io
import time
import urllib.parse
import urllib.request

from . import cars


class Look:
    def __init__(self, frigate, model, again=10):
        import numpy
        import openvino
        from PIL import Image
        self.np, self.Image, self.url, self.again = numpy, Image, frigate.rstrip("/"), again
        core = openvino.Core()
        self.model = core.compile_model(core.read_model(model), "CPU", {"INFERENCE_NUM_THREADS": 2})
        self.boxes, self.live, self.known = {}, set(), {}

    def follow(self, events):
        """The people followed now: what is known of the others is forgotten."""
        self.boxes = {e["id"]: (e.get("data") or {}).get("box") for e in events}
        self.live = {e["id"] for e in events if not e.get("end_time")}
        self.known = {i: v for i, v in self.known.items() if i in self.boxes}

    def __call__(self, a, b):
        """0 the same, 1 nothing in common; None when one of them cannot be compared: no image, or an infrared one."""
        a, b = self.vector(a), self.vector(b)
        return None if a is None or b is None else 1 - float(a @ b)

    def vector(self, id):
        now = time.monotonic()
        v, at, last = self.known.get(id, (None, None, False))
        if at is None or now - at > self.again and not last:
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
        image = self.Image.open(io.BytesIO(data)).convert("RGB")
        small = image.resize((96, 54))
        rows = [[small.getpixel((x, y)) for x in range(96)] for y in range(54)]
        if cars.colour(rows, (0, 0, 1, 1), light=0) is None:
            return None
        (w, h), (x, y, bw, bh) = image.size, box
        _, _, high, wide = self.model.input(0).shape
        person = image.crop((max(0, int(x * w)), max(0, int(y * h)), int((x + bw) * w), int((y + bh) * h))).resize((wide, high), self.Image.BILINEAR)
        v = self.model(self.np.asarray(person, self.np.float32)[:, :, ::-1].transpose(2, 0, 1)[None])[0].ravel()  # blue first
        return v / self.np.linalg.norm(v)
