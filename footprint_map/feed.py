"""The cars Frigate tells of live (`watch.hear`): the box of each at each moment. Its list of tracked objects gives only
the path of the bottom centre of the boxes, which does not place a car."""
import threading


class Feed:
    def __init__(self, keep_seconds):
        self.keep, self.objects, self.lock = keep_seconds, {}, threading.Lock()

    def take(self, id, camera, t, box, ended):
        """The box of a car at a moment: [x, y, w, h], 0 to 1 in the image."""
        x, y, w, h = box
        with self.lock:
            o = self.objects.setdefault(id, {"id": id, "camera": camera, "boxes": []})
            o["ended"] = ended
            if not o["boxes"] or t > o["boxes"][-1][0]:
                o["boxes"].append([t, x, y, x + w, y + h])

    def cut(self):
        """No longer listening: what ends meanwhile will never be told, so nothing is held as still tracked."""
        with self.lock:
            for o in self.objects.values():
                o["ended"] = True

    def now(self, now):
        """The cars told of lately, or still tracked: {id: {camera, ended, boxes: [[time, x0, y0, x1, y1]]}}, 0 to 1 in the image."""
        with self.lock:
            for id, o in list(self.objects.items()):
                if o["ended"] and now - o["boxes"][-1][0] > self.keep:
                    del self.objects[id]
                else:  # a car that stands still is seldom told of: its last boxes are kept however old
                    o["boxes"] = [b for b in o["boxes"][:-5] if now - b[0] <= self.keep] + o["boxes"][-5:]
            return {id: {**o, "boxes": list(o["boxes"])} for id, o in self.objects.items()}
