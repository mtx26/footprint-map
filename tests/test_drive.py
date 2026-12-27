import math
import random
import unittest

from footprint_map import drive
from footprint_map.site import SETTINGS as S


def driven(*stretches):
    """The places of a car at each second: (metres a second, bend, seconds), backing when the speed is below 0."""
    x = y = a = 0
    out = [(x, y)]
    for v, bend, seconds in stretches:
        for _ in range(10 * seconds):
            a += abs(v) / 10 * bend
            x, y = x + v / 10 * math.cos(a), y + v / 10 * math.sin(a)
            if _ % 10 == 9:
                out.append((x, y))
    return out


def measured(places, off=.3, seed=1):
    r = random.Random(seed)
    return [[t, x + r.gauss(0, off), y + r.gauss(0, off), 0] for t, (x, y) in enumerate(places)]


def bends(way):
    """How much it turns in all, in degrees, and its tightest radius."""
    T = [(math.dist(a[1:3], b[1:3]), abs((b[3] - a[3] + 90) % 180 - 90)) for a, b in zip(way, way[1:])]
    return sum(t for _, t in T), min((d / math.radians(t) for d, t in T if t > 1), default=math.inf)


class DriveTest(unittest.TestCase):
    def near(self, way, places, off):
        for p in places:
            self.assertLess(min(math.dist(p, q[1:3]) for q in way), off)

    def test_places_that_tremble_along_a_line_make_a_straight_way_at_an_even_pace(self):
        for seed in range(5):
            true = driven((1.5, 0, 12))
            way = drive.way(measured(true, seed=seed), S)
            self.assertLess(bends(way)[0], 40)
            self.near(way, true[1:-1], 1)
            pace = [math.dist(a[1:3], b[1:3]) / (b[0] - a[0]) for a, b in zip(way, way[1:])]
            self.assertGreater(min(pace), .5)
            self.assertLess(max(pace), 3)
            self.assertEqual((way[0][0], way[-1][0]), (0, 12))  # its times are those measured

    def test_one_place_badly_measured_makes_no_hook(self):
        places = measured(driven((1.5, 0, 12)), .05)
        places[6][2] += 2.5
        self.assertLess(max(abs(q[2]) for q in drive.way(places, S)), .7)

    def test_it_bends_no_tighter_than_a_car_can(self):
        corner = [(i, 0) for i in range(9)] + [(8, i) for i in range(1, 9)]
        way = drive.way(measured(corner, .1), S)
        self.assertGreater(bends(way)[1], .8 * S["car_radius_m"])
        self.near(way, corner[:6] + corner[-6:], 1)

    def test_a_car_that_turns_right_round_is_followed(self):
        true = driven((1, 0, 8), (1, 1 / 5.5, 17), (1, 0, 8))
        self.near(drive.way(measured(true), S), true[1:-1], 1)

    def test_a_car_that_backs_then_goes_on_is_seen_to_back(self):
        true = driven((-1, 0, 6), (-1, 1 / 6, 8), (1, 1 / 8, 4), (1, 0, 8))
        way = drive.way(measured(true, .2), S)
        self.near(way, true, 1)
        far = min(way, key=lambda q: q[2])  # where it turns back
        self.assertAlmostEqual(far[0], 14, delta=2.5)

    def test_a_car_that_backs_the_way_it_came_does(self):
        true = driven((1, 0, 9)) + [(9, 0)] * 4 + [(9 - i, 0) for i in range(1, 9)]
        way = drive.way(measured(true, .2), S)
        self.assertAlmostEqual(max(q[1] for q in way), 9, delta=1)
        self.assertLess(way[-1][1], 2.5)

    def test_a_car_that_waits_stays_there(self):
        way = drive.way(measured([(0, 0)] * 100 + driven((1, 0, 12))), S)
        self.assertLess(max(math.hypot(*q[1:3]) for q in way if q[0] < 95), 1)
        self.assertAlmostEqual(way[-1][1], 12, delta=1)

    def test_it_starts_and_ends_right_where_the_car_stood(self):
        places = measured(driven((1.5, 0, 10)))
        out = drive.way(places, S, start=[.4, -.3, 10])
        self.assertEqual(out[0], [0, .4, -.3, 10])
        came = drive.way(places, S, end=[15.2, .4, 170])
        self.assertEqual(came[-1], [10, 15.2, .4, 170])
        self.assertEqual(came[0][0], 0)

    def test_a_heading_guessed_wrong_does_not_make_it_leave_sideways(self):
        way = drive.way(measured(driven((1.5, 0, 10))), S, start=[0, 0, 90])
        self.assertLess(min(way[4][3], 180 - way[4][3]), 20)

    def test_a_car_that_did_not_move_or_was_seen_once_has_no_way_to_draw(self):
        self.assertEqual(drive.way([], S), [])
        self.assertEqual(drive.way([[3, 1, 2, 45]], S), [[3, 1, 2, 45]])
        still = [[t, 1 + .1 * (t % 2), 2, 45] for t in range(5)]
        self.assertEqual(drive.way(still, S), still)


if __name__ == "__main__":
    unittest.main()
