import unittest

from footprint_map import cross
from footprint_map.site import SETTINGS

RED, BLUE, PINK = (1, 0, 0), (0, 1, 0), (.9, .19 ** .5, 0)


def track(id, coat, after=None, first=0, x=.25, **more):
    """Someone followed 20 s, whose track is on another one from 10 s on: the event, and how they look twice a second."""
    T = [t / 2 for t in range(2 * first, 40)]
    e = {"id": id, "camera": "front", "start_time": first, "end_time": 20 + x, "data": {"path_data": [[[x if t < 10 or not after else 1 - x, .5], t] for t in T], "box": [0, 0, 1, 1]}, **more}
    return e, [(t, after if after and t >= 10 else coat, .1 if 9 < t < 11 else 0, id) for t in T]


def untangled(*L, **settings):
    out, mixed = cross.untangle([e for e, _ in L], {e["id"]: seen for e, seen in L}, {**SETTINGS, **settings})
    return {e["id"]: e for e in out}, mixed


class CrossTest(unittest.TestCase):
    def test_two_people_whose_tracks_were_exchanged(self):
        """Each keeps to their side; the detector exchanged them at 10 s."""
        E, mixed = untangled(track("a", RED, BLUE), track("b", BLUE, RED, x=.75))
        self.assertEqual({i: {q[0][0] for q in e["data"]["path_data"]} for i, e in E.items()}, {"a": {.25}, "b": {.75}})
        self.assertEqual((mixed, E["a"]["end_time"], E["b"]["end_time"]), ({"a", "b"}, 20.75, 20.25))
        self.assertNotIn("box", E["a"]["data"])  # of a moment not known: of either

    def test_two_people_who_only_passed_one_another(self):
        L = track("a", RED), track("b", BLUE, x=.75)
        self.assertEqual(untangled(*L), ({"a": L[0][0], "b": L[1][0]}, set()))

    def test_someone_first_found_when_the_track_beside_goes_to_them(self):
        """The track of the red one goes on on the blue one, and a new one begins on the red one."""
        E, _ = untangled(track("a", RED, BLUE), track("b", RED, first=10, x=.25))
        self.assertEqual({i: {q[0][0] for q in e["data"]["path_data"]} for i, e in E.items()}, {"a": {.25}, "b": {.75}})

    def test_a_track_ends_when_the_one_beside_goes_to_its_person(self):
        """The track of the red one goes on on the blue one, whose own track stops there."""
        b, seen = track("b", BLUE, x=.75)
        b["data"]["path_data"], b["end_time"] = [q for q in b["data"]["path_data"] if q[1] < 10], 10
        E, _ = untangled(track("a", RED, BLUE), (b, [q for q in seen if q[0] < 10]))
        self.assertEqual([({q[0][0] for q in e["data"]["path_data"]}, e["data"]["path_data"][-1][1], e["end_time"]) for e in E.values()], [({.25}, 9.5, 10), ({.75}, 19.5, 20.25)])

    def test_a_track_that_goes_back_and_forth_is_left_as_it_is(self):
        (a, A), (b, B) = track("a", RED), track("b", BLUE, x=.75)
        torn = [(t, RED if t >= 10 and int(t) % 2 else v, h, i) for t, v, h, i in B]
        self.assertEqual(untangled((a, [q for q in A if q[0] < 10]), (b, torn))[1], set())

    def test_one_person_followed_twice_is_not_exchanged(self):
        self.assertEqual(untangled(track("a", RED, PINK), track("b", PINK, RED), cross_margin=.05)[1], set())

    def test_too_few_images_or_hidden_ones_tell_nothing(self):
        a, b = track("a", RED, BLUE), track("b", BLUE, RED)
        few = [(e, [q for q in L if q[0] <= 10]) for e, L in (a, b)]
        hidden = [(e, [q if q[0] < 10 else (*q[:2], .9, q[3]) for q in L]) for e, L in (a, b)]
        self.assertEqual((untangled(*few)[1], untangled(*hidden)[1]), (set(), set()))

    def test_two_people_apart_all_along_are_not_exchanged(self):
        """The light changed, or an image was poor: a detector exchanges only people who touch in the image."""
        apart = [(e, [(*q[:2], 0, q[3]) for q in L]) for e, L in (track("a", RED, BLUE), track("b", BLUE, RED))]
        self.assertEqual(untangled(*apart)[1], set())

    def test_two_cameras_exchange_nothing(self):
        self.assertEqual(untangled(track("a", RED, BLUE), track("b", BLUE, RED, camera="back"))[1], set())

    def test_exchanged_twice(self):
        a, b = track("a", RED, BLUE), track("b", BLUE, RED, x=.75)
        back = [(e, [(t, v if t < 15 else first, h, i) for t, v, h, i in L]) for (e, L), first in ((a, RED), (b, BLUE))]  # they are together from 9 to 11 s, close enough to 15 s
        E, _ = untangled(*back)
        self.assertEqual([q[0][0] for q in E["a"]["data"]["path_data"] if q[1] in (5, 12, 18)], [.25, .25, .75])

    def test_a_name_goes_with_whom_it_was_read_on(self):
        name = lambda at_a, at_b: [e["sub_label"] for e in untangled(track("a", RED, BLUE, sub_label="Ann", named_at=at_a), track("b", BLUE, RED, sub_label="Bob", named_at=at_b))[0].values()]
        self.assertEqual(name(5, 5), ["Ann", "Bob"])
        self.assertEqual(name(15, 15), ["Bob", "Ann"])  # read after the exchange, on the other one
        self.assertEqual(name(None, 11), [None, None])  # not known when, or read too close to it


if __name__ == "__main__":
    unittest.main()
