"""Reading the recordings again: what is decided from the boxes found, on invented walks. The model itself is not tried here."""
import math
import unittest

from footprint_map import engine, reread
from footprint_map.site import SETTINGS as S
from tests.test_engine import G, event


def box(x, y=.5, h=.3):
    return [x - .05, y - h / 2, x + .05, y + h / 2]


def walk(x0, x1, times, score=.9):
    return {t: (score, box(x0 + (x1 - x0) * i / (len(times) - 1))) for i, t in enumerate(times)}


def images(*walks, every=.4, last=40):
    return [(round(k * every, 1), [w[k] for w in walks if k in w]) for k in range(last)]


class RereadTest(unittest.TestCase):
    def test_people_close_in_time_are_read_together(self):
        E = [{"start_time": 100, "end_time": 110}, {"start_time": 125, "end_time": 130}, {"start_time": 500, "end_time": None}]
        self.assertEqual(reread.periods(E, S), [[90, 140], [490, 510]])

    def test_a_person_cut_between_two_parts_of_the_image_is_one(self):
        whole, cut, other = [.3, .2, .5, .8], [.3, .2, .38, .8], [.6, .2, .8, .8]
        self.assertEqual(reread.once([(.95, cut, True), (.8, whole, False), (.7, other, False)]), [(.8, whole), (.7, other)])

    def test_a_faint_moment_and_a_hidden_one_do_not_cut_the_way(self):
        w = walk(.2, 1.2, range(5, 35))
        w[10] = (.25, w[10][1])
        for k in range(18, 26):  # 3.2 s behind something
            del w[k]
        (way,) = reread.follow(images(w), S)
        self.assertEqual((way[0][0], way[-1][0], len(way)), (2, 13.6, 22))

    def test_every_image_is_read_only_around_someone(self):
        looked = []

        def find(k):
            looked.append(k)
            return [(.9, box(.5))] if 30 <= k <= 50 else []
        got = reread.look([(k * .4, k) for k in range(101)], find, S)
        self.assertEqual([t for t, _ in got], sorted(t for t, _ in got))
        self.assertEqual(len(looked), len(set(looked)))
        self.assertLessEqual(set(range(25, 56)), set(looked))  # all of them, and a little before and after
        self.assertLess(len(looked), 45)
        looked.clear()
        reread.look([(k * .4, k) for k in range(101)], find, S, [(32, 34)])  # Frigate saw someone at the end too
        self.assertLessEqual(set(range(75, 91)), set(looked))

    def test_two_people_far_apart_are_two(self):
        self.assertEqual(len(reread.follow(images(walk(.2, .6, range(30)), walk(1.2, 1.6, range(30))), S)), 2)

    def test_a_thing_that_never_moves_is_nobody_unless_it_surely_is(self):
        still = lambda score: images({k: (score, box(.5)) for k in range(30)})
        self.assertEqual((len(reread.follow(still(.7), S)), len(reread.follow(still(.9), S))), (0, 1))
        self.assertEqual(reread.follow(images(walk(.2, .3, range(2))), S), [])  # seen twice only

    def test_what_is_found_reads_as_what_frigate_tells(self):
        e = event("front", [(0, 15.2, 7), (2, 17.5, 6.9), (4, 19.6, 7.3)])
        wide = 16 / 9
        way = [(t, [(x - .02) * wide, y - .3, (x + .02) * wide, y], .9) for (x, y), t in e["data"]["path_data"]]
        (f,) = reread.as_events("front", [way], wide)
        for p, q in zip(*(engine.run(G, [k])["visits"][0]["legs"][0]["points"] for k in (f, e)), strict=True):
            self.assertLess(math.dist(p, q), .3)  # the same way, to a cell of the plan
        named = lambda *E: [f["sub_label"] for f in reread.named([f], E, S)]
        late = {**e, "sub_label": "Ada", "data": {"path_data": [[p, t + 1] for p, t in e["data"]["path_data"]]}}
        self.assertEqual(named(late), ["Ada"])
        self.assertEqual(named(late, {**late, "sub_label": "Bob"}), [None])  # two names for one: not known
        self.assertEqual(named({**late, "camera": "back"}), [None])


if __name__ == "__main__":
    unittest.main()
