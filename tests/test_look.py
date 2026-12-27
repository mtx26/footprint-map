import contextlib
import io
import unittest
import urllib.error

from footprint_map.look import Look


class Fake(Look):
    """Without the model nor its packages: the vector is the image."""
    def __init__(self, again=10):
        self.again, self.boxes, self.live, self.known, self.images, self.asked = again, {}, set(), {}, {}, []

    def fetch(self, id):
        self.asked.append(id)
        return self.images[id]

    def read(self, data, box):
        return data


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

    def test_who_is_no_longer_followed_is_forgotten(self):
        k = Fake()
        k.images = {"a": Vector([1, 0]), "b": Vector([1, 0])}
        k.follow([person("a"), person("b")])
        k("a", "b")
        k.follow([person("a")])
        self.assertEqual(list(k.known), ["a"])


if __name__ == "__main__":
    unittest.main()
