import contextlib
import io
import time
import unittest
import urllib.error

from footprint_map.look import Look
from footprint_map.site import SETTINGS


class Fake(Look):
    """Without the model nor its packages: the vector is the image."""
    def __init__(self, again=10):
        self.start({**SETTINGS, "look_again_seconds": again})
        self.images, self.asked = {}, []

    def fetch(self, id):
        self.asked.append(id)
        return self.images[id]

    def read(self, data, box):
        return data

    def latest(self, camera):
        self.asked.append(camera)
        return self.images[camera]

    def vectors(self, data, boxes):
        return {i: data[i] for i in boxes}


class Vector(list):
    def __matmul__(self, other):
        return sum(a * b for a, b in zip(self, other))


def person(id, ended=True, box=(0, 0, 1, 1)):
    return {"id": id, "end_time": 1 if ended else None, "data": {"box": box}}


class LookTest(unittest.TestCase):
    def test_two_people_compared(self):
        k = Fake()
        k.images = {"a": Vector([1, 0]), "b": Vector([1, 0]), "c": Vector([0, 1]), "night": None}
        k.follow([person(i) for i in ("a", "b", "c", "night")] + [person("no box", box=None)])
        self.assertEqual([k("a", i) for i in ("b", "c", "night", "no box")], [0, 1, None, None])
        k("a", "b")
        self.assertEqual(sorted(k.asked), ["a", "b", "c", "night"])  # an image is read once

    def test_the_image_of_who_is_still_tracked_is_read_again(self):
        k = Fake(again=0)
        k.images = {"a": Vector([1, 0]), "b": Vector([0, 1])}
        k.follow([person("a"), person("b", ended=False)])
        self.assertEqual(k("a", "b"), 1)
        k.images["b"] = Vector([1, 0])
        self.assertEqual(k("a", "b"), 0)
        self.assertEqual(k.asked, ["a", "b", "b"])

    def test_a_missing_image_does_not_stop_the_watch(self):
        k = Fake()
        k.images = {"a": Vector([1, 0])}
        k.follow([person("a"), person("b")])
        with contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual([k("a", "b"), k("a", "b")], [None, None])
        self.assertEqual((k.asked, said.getvalue().count("no image to compare")), (["a", "b"], 1))  # not asked at every look

    def test_an_image_frigate_does_not_have_is_not_asked_for_again(self):
        k = Fake(again=0)

        def gone(id):
            k.asked.append(id)
            raise urllib.error.HTTPError("", 404, "Not Found", {}, None)
        k.fetch = gone
        k.follow([person("a"), person("b", ended=False)])
        with contextlib.redirect_stdout(io.StringIO()):
            for _ in range(3):
                k.vector("a"), k.vector("b")
        self.assertEqual((k.asked.count("a"), k.asked.count("b")), (1, 3))  # one still tracked can have one later

    def test_everyone_placed_lately_is_looked_at_live(self):
        k = Fake()
        k.images = {"front": {"a": Vector([1, 0]), "b": Vector([0, 1])}}
        k.watched = {"front"}  # looked at by hand below
        k.told("front", "b", 0, (0, 0, .2, 1))
        k.told("front", "a", 5, (.1, 0, .2, 1))
        self.assertTrue(k.glance("front", 6))
        self.assertTrue(k.glance("front", 32))  # nothing told of b for too long
        k.told("front", "a", 33, (.1, 0, .2, 1), ended=True)
        self.assertFalse(k.glance("front", 33))
        self.assertEqual({i: [(q[0], round(q[2], 2)) for q in L] for i, L in k.seen.items()}, {"a": [(6, .5), (32, .5)], "b": [(6, .5)]})
        self.assertEqual((len(k.asked), k.watched), (2, set()))  # nobody left: no image is asked for

    def test_the_ground_where_someone_was_is_not_them(self):
        """A detector holds who left some seconds: meanwhile, the images taken where they were show nobody."""
        k = Fake()
        k.images, k.watched = {"front": {"a": Vector([1, 0]), "b": Vector([0, 1])}}, {"front"}
        k.told("front", "b", 9, (.5, 0, .2, 1))
        k.told("front", "a", 5, (0, 0, .2, 1))
        for t in (4, 5, 7, 9):
            k.glance("front", t)
        latest = k.latest
        k.latest = lambda camera: (k.told("front", "a", 5, (0, 0, .2, 1), ended=True), latest(camera))[1]  # told while an image is read
        k.glance("front", 10)
        self.assertEqual({i: [q[0] for q in L] for i, L in k.seen.items()}, {"a": [4, 5], "b": [4, 5, 7, 9, 10]})
        k.told("front", "b", 3, (.5, 0, .2, 1), ended=True)
        self.assertNotIn("b", k.seen)

    def test_a_camera_is_looked_at_while_someone_is_there(self):
        k = Fake()
        k.s["cross_look_seconds"], k.images = 0, {"front": {"a": Vector([1, 0])}}
        k.told("front", "a", 100, (0, 0, .2, 1))
        k.told("front", "a", 100, (0, 0, .2, 1))
        while not k.seen:
            time.sleep(.001)
        k.told("front", "a", 101, (0, 0, .2, 1), ended=True)
        while k.watched:
            time.sleep(.001)
        self.assertAlmostEqual(k.seen["a"][0][0], 100, delta=.5)  # in Frigate's time

    def test_no_live_image_does_not_stop_the_watch(self):
        k = Fake()
        k.watched, k.now = {"front"}, {"front": {"a": (0, (0, 0, .2, 1))}}
        with contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertTrue(k.glance("front", 1))
        self.assertIn("no image to look at", said.getvalue())

    def test_tracks_exchanged_are_given_back_and_the_image_kept_says_nothing(self):
        k = Fake()
        k.images = {"a": Vector([1, 0]), "b": Vector([0, 1])}
        k.seen = {i: [(t, Vector([1, 0] if (i == "a") == (t < 5) else [0, 1]), .1, i) for t in range(10)] for i in ("a", "b")}
        two = [{**person(i), "camera": "front", "data": {"box": (0, 0, 1, 1), "path_data": [[[x, .5], t] for t in range(10)]}} for i, x in (("a", .1), ("b", .9))]
        self.assertEqual([[q[0][0] for q in e["data"]["path_data"]] for e in k.follow(two)], [[.1] * 5 + [.9] * 5, [.9] * 5 + [.1] * 5])
        self.assertIsNone(k("a", "b"))
        k.seen = {}
        self.assertEqual((k.follow(two), k("a", "b")), (two, 1))

    def test_a_name_comes_when_it_is_first_told(self):
        k = Fake()
        k.follow([{**person("a"), "camera": "front", "sub_label": "Ann"}, {**person("b"), "camera": "front"}])
        k.follow([{**person("a"), "camera": "front", "sub_label": "Ann"}, {**person("b"), "camera": "front", "sub_label": "Bob"}])
        self.assertEqual((k.names["a"], k.names["b"][1] is None), (("Ann", None), False))  # when Ann was read is not known

    def test_who_is_no_longer_followed_is_forgotten(self):
        k = Fake()
        k.images = {"a": Vector([1, 0]), "b": Vector([1, 0])}
        k.follow([person("a"), person("b")])
        k("a", "b")
        k.follow([person("a")])
        self.assertEqual(list(k.known), ["a"])


if __name__ == "__main__":
    unittest.main()
