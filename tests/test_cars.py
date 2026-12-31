import copy
import io
import json
import math
import os
import struct
import tempfile
import unittest
import zlib
from unittest import mock

from footprint_map import cars, feed, watch
from footprint_map.ground import Ground
from tests.test_engine import CAM, SITE, event

SITE = copy.deepcopy(SITE)
SITE["elements"].append({"id": "cars", "name": "Cars", "does": "movable", "look": "gravel", "shape": {"form": "rectangle", "x": 20.5, "y": 6, "length_m": 4.5, "width_m": 2.4, "angle_deg": 0}})
G = Ground(SITE)
SIZE = [G.set[k] for k in ("car_length_m", "car_width_m", "car_height_m")]


def share(box):
    """A box in pixels as a share of the image."""
    return [v / (1280, 720)[i % 2] for i, v in enumerate(box)]


def seen(id, places, camera="front", ended=False, frame=None):
    """A car as the feed keeps it: the box of a car of ordinary size at each [t, x, y, axis]."""
    return {"id": id, "camera": camera, "ended": ended, "boxes": [[t, *share(cars.block(CAM[camera], x, y, a, SIZE))] for t, x, y, a in places]}


class PlaceTest(unittest.TestCase):
    def test_a_car_is_placed_by_the_block_that_fills_its_box(self):
        for x, y, a in ((20.5, 6, 0), (18, 5.5, 90), (19, 6, 30)):
            box = cars.block(CAM["front"], x, y, a, SIZE)
            err, px, py, axis = cars.fit(CAM["front"], box, [a], SIZE)
            self.assertLess(math.dist((px, py), (x, y)), .25)
            low = CAM["front"].ground((box[0] + box[2]) / 2, box[3])
            self.assertGreater(math.dist(low[:2], (x, y)), .7)  # as people are placed, it would be well off its middle

    def test_a_car_has_round_corners(self):
        """Seen from a corner, the box of a real car ends before that of a plain block of its size: taken for one, it is put
        too far."""
        cam, (x, y, a), (length, width, _) = CAM["front"], (17, 7, 40), SIZE
        c, s = math.cos(math.radians(a)), math.sin(math.radians(a))
        corner = [cam.project(x + i * length / 2 * c - j * width / 2 * s, y + i * length / 2 * s + j * width / 2 * c, .15) for i in (-1, 1) for j in (-1, 1)]
        self.assertLess(cars.block(cam, x, y, a, SIZE)[3], max(v for _, v in corner) - 5)

    def test_feet_seen_just_over_a_parked_car_are_not_hidden(self):
        """The edge of a roof is lower than its top and the corners of a car are round: feet seen just over them, far behind, are in sight."""
        c = {"x": 0, "y": 0, "height_m": 2.6}
        hidden = lambda car, x, y: cars.hidden(G, c, (x, y, math.hypot(x, y)), [car])
        along = {"x": 4.5, "y": 0, "axis_deg": 0}
        self.assertIsNone(hidden(along, 13.6, 0))  # the line of sight leaves the roof 1.4 m above the ground
        self.assertIsNotNone(hidden(along, 11.5, 0))  # and here 1.2 m
        across = lambda u, v: {"x": 5 - (u + v) * math.sqrt(.5), "y": (u - v) * math.sqrt(.5), "axis_deg": -45}  # turned so that the sight crosses it at right angles to its corner, at (u, v) from its middle
        self.assertIsNone(hidden(across(-1.8, .775), 6.5, 0))
        self.assertIsNotNone(hidden(across(-1.5, .6), 6.5, 0))

    def test_a_box_inside_a_bigger_one_is_the_same_car(self):
        self.assertEqual(cars.outer({"a": [0, 0, 100, 100], "b": [10, 10, 50, 90], "c": [80, 0, 200, 100]}), {"a", "c"})


class FollowTest(unittest.TestCase):
    def look(self, state, objects, now):
        return cars.look(G, {o["id"]: o for o in objects}, now, state)

    def test_a_parked_car_stands_along_its_area_and_does_not_shake(self):
        state = []
        boxes = seen("p", [(t, 20.5, 6, 0) for t in range(6)])
        boxes["boxes"][2][1] += 90 / 1280  # one box cut short: a night image
        (car,) = self.look(state, [boxes], 5)
        self.assertLess(math.dist((car["x"], car["y"]), (20.5, 6)), .3)
        self.assertEqual((car["axis_deg"], car["moving"]), (0, False))

    def test_a_car_that_moves_is_turned_the_way_it_goes(self):
        state, way = [], [(t, 20.5 - .8 * t, 6 - .15 * t, 10) for t in range(8)]
        for n in range(1, 9):
            (car,) = self.look(state, [seen("m", way[:n])], n - 1)
        self.assertTrue(car["moving"])
        self.assertAlmostEqual(car["axis_deg"], math.degrees(math.atan2(.15, .8)), delta=8)
        self.assertLess(math.dist((car["x"], car["y"]), way[-1][1:3]), .6)

    def test_a_car_frigate_drops_and_finds_again_is_the_same(self):
        state = []
        for now in range(12):
            (a,) = self.look(state, [seen("one", [(t, 20.5, 6, 0) for t in range(now + 1)])], now)
        (b,) = self.look(state, [seen("two", [(t, 20.4, 6, 0) for t in range(60, 65)])], 65)
        self.assertEqual(a["id"], b["id"])

    def test_a_car_lost_for_a_blink_while_it_drives_in_leaves_no_ghost(self):
        state = []
        self.look(state, [seen("one", [(0, 16, 5.5, 0)])], 0)  # just come in: it has not stood there
        (car,) = self.look(state, [seen("one", [(0, 16, 5.5, 0)], ended=True), seen("two", [(3, 20.5, 6, 0)])], 3)  # another track, farther on
        self.assertLess(math.dist((car["x"], car["y"]), (20.5, 6)), .3)
        self.assertEqual(self.look([], [], 3), [])
        alone = []
        self.look(alone, [seen("one", [(0, 16, 5.5, 0)])], 0)
        self.assertEqual(self.look(alone, [], G.set["car_lost_seconds"] + 1), [])  # never seen again: gone soon, not in ten minutes

    def test_two_cars_do_not_stand_in_one_another(self):
        state = []
        two = [seen("whole", [(t, 20.5, 6, 0) for t in range(5)]), seen("part", [(t, 20.5, 4.2, 0) for t in range(5)])]  # at night, two boxes of one car
        self.assertEqual(len(self.look(state, two, 5)), 1)

    def cut(self, o, part=.45):
        """The boxes of a car of which the detector sees now the whole, now the front only: one look in two."""
        for n, b in enumerate(o["boxes"]):
            if n % 2:
                b[1], b[2] = b[3] - part * (b[3] - b[1]), b[4] - part * (b[4] - b[2])
        return o

    def test_a_box_that_changes_at_each_look_does_not_move_a_car(self):
        for first in (0, 1):  # whole or cut, the first box
            state = []
            for now in range(first, 60):
                o = self.cut(seen("p", [(t, 20.5, 6, 0) for t in range(60)]))
                o["boxes"] = o["boxes"][first:now + 1]
                got = self.look(state, [o], now)
            (car,) = got
            self.assertEqual((car["moving"], car["axis_deg"]), (False, 0))
            self.assertLess(math.dist((car["x"], car["y"]), (20.5, 6)), .8)

    def test_a_box_that_changes_tells_no_heading(self):
        """First seen by a part of it alone, a parked car seems to go to where it stands: it is not turned that way."""
        state = []
        for now in range(60):
            (car,) = self.look(state, [seen("p", [(t, *((20.5, 6) if t > 5 else (20.5, 3.6 + .4 * t)), 0) for t in range(now + 1)])], now)
        self.assertEqual((car["moving"], car["axis_deg"], car["guessed"]), (False, 0, True))
        self.assertLess(math.dist((car["x"], car["y"]), (20.5, 6)), .3)

    def test_on_a_parking_area_a_car_stands_along_a_side_of_it(self):
        """Its first boxes, clear, were read beside the area, where any heading goes."""
        state, o = [], seen("p", [(t, 18.5, 4, 60) for t in range(3)] + [(t, 19.2, 6, 0) for t in range(3, 14)])
        for b in o["boxes"][3:]:
            b[3] += 25 / 720  # none as clear as the first ones
        for now in range(14):
            (car,) = self.look(state, [{**o, "boxes": o["boxes"][:now + 1]}], now)
        self.assertEqual(car["axis_deg"], 0)

    def test_two_cars_seen_together_are_never_one(self):
        """The first has not stood long when the second is told of; both go on being seen."""
        state = []
        for now in range(40):
            a, b = seen("a", [(t, 20.4, 6, 0) for t in range(0, now + 1, 4)]), seen("b", [(t, 15.4, 6, 0) for t in range(3, now + 1)])
            got = self.look(state, [a, b] if now >= 3 else [a], now)  # `a` is told of now and then: silent long enough to have driven there
        self.assertEqual(sorted((round(c["x"]), c["moving"], c["axis_deg"] % 180) for c in got), [(15, False, 0), (20, False, 0)])

    def test_a_track_of_a_part_of_a_car_is_that_car(self):
        state = []
        for now in range(12):
            self.look(state, [seen("one", [(t, 20.5, 6, 0) for t in range(now + 1)])], now)
        part = self.cut(seen("two", [(t, 20.5, 6, 0) for t in range(29, 31)]), .3)
        part["boxes"] = part["boxes"][1:]
        (car,) = self.look(state, [part], 30)
        self.assertEqual(car["id"], "one")

    def test_a_car_found_parked_is_turned_again_by_a_clearer_image(self):
        """Away from any parking area, where a guest stands."""
        state, o = [], seen("g", [(t, 15.5, 5.5, 60) for t in range(40)])
        for b in o["boxes"][:15]:
            b[1] = b[3] - .4 * (b[3] - b[1])
        for now in range(40):
            (car,) = self.look(state, [{**o, "boxes": o["boxes"][:now + 1]}], now)
        self.assertLessEqual(abs((car["axis_deg"] - 60 + 90) % 180 - 90), 15)
        self.assertFalse(car["moving"])

    def two(self, a, b):
        """Two parked cars, each on its track, for 20 s."""
        self.A, self.B, state = a, b, []
        for now in range(20):
            self.look(state, [seen(i, [(t, *p) for t in range(now + 1)]) for i, p in (("a", self.A), ("b", self.B))], now)
        self.assertEqual([c["stood"] for c in state], [True, True])
        return state

    def test_a_track_handed_from_a_parked_car_to_the_next_moves_no_car(self):
        """At night a detector hands the track of one car to the other, for hours: the first is still there, and there is no third one."""
        state = self.two((20.5, 6, 0), (15.5, 5.5, 0))
        for now in range(20, 60):
            self.look(state, [seen("a", [(t, *(self.A if t < 20 else self.B)) for t in range(now + 1)])], now)
        b, a = sorted(state, key=lambda c: c["x"])
        for car, place in ((a, self.A), (b, self.B)):
            self.assertLess(math.dist((car["x"], car["y"]), place[:2]), .4)
        self.assertFalse(any(c["moving"] for c in state))
        self.assertEqual(a["tracks"], [])  # the track is that of the car whose box it has

    def test_a_car_someone_hid_in_part_is_still_seen_to_leave(self):
        """They stand before it, then get in: for ten seconds only its roof shows. It drives off right after."""
        o, state = seen("c", [(t, 20.5, 6, 0) for t in range(26)] + [(26 + i, 20.5 - .5 * (i + 1), 6, 0) for i in range(8)]), []
        for b in o["boxes"][15:25]:
            b[4] = b[2] + .35 * (b[4] - b[2])
        for now in range(34):
            (car,) = self.look(state, [{**o, "boxes": o["boxes"][:now + 1]}], now)
            if now < 26:
                self.assertEqual((car["moving"], math.dist((car["x"], car["y"]), (20.5, 6)) < .4), (False, True), now)
        self.assertTrue(car["moving"])

    def test_one_box_around_two_parked_cars_moves_neither(self):
        """Someone unloads between them: for a while a detector draws both as one, on the track of the first."""
        state = self.two((20.5, 5, 0), (20.5, 7.2, 0))
        o, b = (seen("a", [(t, *p) for t in range(40)]) for p in (self.A, self.B))
        for x, y in zip(o["boxes"][20:35], b["boxes"][20:35]):
            x[1:] = [min(x[1], y[1]), min(x[2], y[2]), max(x[3], y[3]), max(x[4], y[4])]
        for now in range(20, 40):
            self.look(state, [{**o, "boxes": o["boxes"][:now + 1]}], now)
        for car, place in zip(sorted(state, key=lambda c: c["y"]), (self.A, self.B), strict=True):
            self.assertLess(math.dist((car["x"], car["y"]), place[:2]), .4)

    def test_how_unsteady_a_box_was_is_forgotten(self):
        """A box around a car and who loads it, twice: minutes later the car leaves all the same."""
        far, wait = [(12, 17.5, 6, 0), (13, 17.4, 6, 0)], G.set["car_shake_seconds"] + 20
        places = [(t, 20.5, 6, 0) for t in range(12)] + far + [(t, 20.5, 6, 0) for t in range(14, 14 + int(wait))]
        end = places[-1][0]
        o, state = seen("c", places + [(end + 1 + i, 20.5 - .5 * (i + 1), 6, 0) for i in range(6)]), []
        for now in range(int(end) + 7):
            self.look(state, [{**o, "boxes": o["boxes"][:now + 1]}], now)
        self.assertTrue(state[0]["moving"])

    def test_one_box_across_two_parked_cars_moves_neither(self):
        """The same with a tailgate open: the box holds neither of them whole, for over a minute."""
        state = self.two((20.5, 5, 0), (20.5, 7.2, 0))
        o, b = (seen("a", [(t, *p) for t in range(120)]) for p in (self.A, self.B))
        for x, y in zip(o["boxes"][20:100], b["boxes"][20:100]):
            both = [min(x[1], y[1]), min(x[2], y[2]), max(x[3], y[3]), max(x[4], y[4])]
            cut = .12 * (both[2] - both[0])
            x[1:] = [both[0] + cut, both[1], both[2] - cut, both[3]]
        for now in range(20, 120):
            self.look(state, [{**o, "boxes": o["boxes"][:now + 1]}], now)
            self.assertEqual(len(state), 2, now)
            for car, place in zip(sorted(state, key=lambda c: c["y"]), (self.A, self.B), strict=True):
                self.assertLess(math.dist((car["x"], car["y"]), place[:2]), .4, now)

    def test_a_car_no_longer_seen_leaves_the_map_after_a_while(self):
        state, o = [], seen("p", [(t, 20.5, 6, 0) for t in range(5)], ended=True)
        for now in range(12):
            self.look(state, [seen("p", [(t, 20.5, 6, 0) for t in range(now + 1)])], now)
        self.assertEqual(len(self.look(state, [o], 11 + G.set["car_unseen_seconds"] - 5)), 1)
        self.assertEqual(self.look(state, [o], 11 + G.set["car_unseen_seconds"] + 1), [])

    def test_a_solid_thing_of_the_plan_is_not_a_car(self):
        """A woodpile under a sheet has the box of a car. A real one stands against it, its place being some decimetres off."""
        s = copy.deepcopy(SITE)
        s["elements"].append({"id": "logs", "name": "Logs", "does": "closed", "look": "logs", "shape": {"form": "rectangle", "x": 16, "y": 5.5, "length_m": 2.2, "width_m": 1.2, "angle_deg": 0}})
        g, new, state = Ground(s), [], []
        on, beside = (lambda t: {"o": seen("o", [(q, 16, 5.5, 0) for q in range(t + 1)])}), (lambda t: {"b": seen("b", [(q, 19.1, 5.5, 0) for q in range(t + 1)])})
        for now in range(12):
            self.assertEqual(cars.look(g, on(now), now, new), [])
            cars.look(G, on(now), now, state)  # kept by a version that did not know
        self.assertEqual(len(state), 1)
        self.assertEqual(cars.look(g, on(12), 12, state), [])
        for now in range(12):
            (car,) = cars.look(g, beside(now), now, state)
        self.assertLess(math.dist((car["x"], car["y"]), (19.1, 5.5)), .3)

    def test_an_open_tailgate_is_not_another_car(self):
        """It shows over the roof of the parked car: taken as standing on the ground, it would be far behind it."""
        state, body = [], cars.block(CAM["front"], 17, 6, 0, SIZE)
        x, top = (body[0] + body[2]) / 2, body[1]
        hatch = lambda now: {"id": "hatch", "camera": "front", "ended": False, "boxes": [[t, *share([x - 45, top - 30, x + 45, top + 15])] for t in range(20, now + 1)]}
        for now in range(40):
            got = self.look(state, [seen("p", [(t, 17, 6, 0) for t in range(now + 1)])] + ([hatch(now)] if now >= 20 else []), now)
        self.assertEqual([c["id"] for c in got], ["p"])
        # A car behind the parked one, its wheels in sight, is there.
        got = self.look(state, [seen("p", [(t, 17, 6, 0) for t in range(41)]), seen("b", [(40, 24, 8.3, 0)])], 40)
        self.assertEqual({c["id"] for c in got}, {"p", "b"})

    def test_a_car_beyond_the_gate_is_not_on_the_site(self):
        s = copy.deepcopy(SITE)
        s["spaces"][0]["away"] = True
        s["cameras"][0]["yaw_deg"] = 40
        g, cam = Ground(s), cars.Camera(s["cameras"][0])
        box = [0, *share(cars.block(cam, 16, 2, 0, SIZE))]
        self.assertEqual(cars.look(g, {"s": {"id": "s", "camera": "front", "ended": False, "boxes": [box]}}, 0, []), [])


class PeopleTest(unittest.TestCase):
    """The owner's rule: lost next to a parked car, a person stays there, and becomes the car when it moves off."""
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.out = d.name
        self.walk = [{**event("front", [(0, 15.2, 7), (2, 17.5, 6.9), (4, 19.6, 7.3)], name="Ada"), "end_time": 5}]
        self.parked = [(t, 20.5, 6, 0) for t in range(0, 40)]
        self.state = []

    def look(self, now, way, events=None):
        cars_now = cars.look(G, {"c": seen("c", [w for w in way if w[0] <= now])}, now, self.state)
        people = watch.cycle(G, self.walk if events is None else events, now, self.out, set(), cars=cars_now)[0]
        return people, cars_now

    def test_they_stay_by_the_car_until_it_moves_then_are_in_it(self):
        way = self.parked + [(40 + i, 20.5 - .8 * i, 6, 0) for i in range(1, 5)]
        for now in range(0, 40):
            people, (car,) = self.look(now, way)
        self.assertEqual((len(people), car["people"]), (1, []))  # 36 s later, longer than indoors_seconds: still there
        for now in range(40, 45):
            people, (car,) = self.look(now, way)
        self.assertEqual((people, [p["name"] for p in car["people"]]), ([], ["Ada"]))
        with open(os.path.join(self.out, "live.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["cars"][0]["people"][0]["name"], "Ada")

    def test_who_is_still_seen_when_the_car_leaves_is_not_in_it(self):
        way = self.parked[:6] + [(6 + i, 20.5 - .8 * i, 6, 0) for i in range(1, 5)]
        still = [{**self.walk[0], "end_time": None}]
        for now in range(0, 11):
            people, (car,) = self.look(now, way, still)
        self.assertEqual((len(people), car["people"]), (1, []))

    def test_who_gets_out_leaves_the_car(self):
        self.state.append({"id": "c", "camera": "front", "x": 20.5, "y": 6, "axis_deg": 0, "moving": False, "stood": True, "since": 0, "last_seen": 100, "path": [[100, 20.5, 6, 0]], "tracks": ["c"], "people": [{"id": "old", "name": "Ada"}], "colour": None, "home": [20.5, 6]})
        out = [{**event("front", [(101, 19.6, 7.3), (103, 17.5, 6.9)]), "end_time": None}]
        now_cars = cars.look(G, {"c": seen("c", [(t, 20.5, 6, 0) for t in range(98, 104)])}, 103, self.state)
        (p,) = watch.cycle(G, out, 103, self.out, set(), cars=now_cars)[0]
        self.assertEqual((now_cars[0]["people"], p["from_car"], p["name"]), ([], "c", None))  # which of those in it got out is not known: no name is lent

    def test_the_state_is_read_again_after_a_restart(self):
        self.look(5, self.parked)
        cars.keep(self.out, self.state)
        self.assertEqual(cars.kept(self.out), json.loads(json.dumps(self.state)))
        self.assertEqual(cars.kept(os.path.join(self.out, "none")), [])


class HistoryTest(unittest.TestCase):
    """The cars that come in and leave, for the past visits. The gate is at (15, 4), the street beyond it marked away."""
    COME = [(t, 16 + .75 * t, 5 + t / 6, 12) for t in range(7)]
    LEAVE = [(t, 20.5 - .75 * t, 6 - t / 6, 12) for t in range(7)] + [(7, 15, 3.4, 90), (8, 15, 2, 90)]

    @classmethod
    def setUpClass(cls):
        site = copy.deepcopy(SITE)
        site["spaces"][0]["away"] = True
        cls.g = Ground(site)

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.out, self.state = d.name, []

    def watch(self, tracks, now, until):
        """Look by look, what `run` does: tracks, {id: (places, seconds after which Frigate no longer tells of it)}."""
        whole = {i: seen(i, places)["boxes"] for i, (places, _) in tracks.items()}
        while now <= until:
            told = {}
            for i, (_, end) in tracks.items():
                known = [b for b in whole[i] if b[0] <= now]
                if known and now <= end + 60:
                    told[i] = {"id": i, "camera": "front", "ended": now > end, "boxes": known}
            before = self.state[:]
            cars.look(self.g, told, now, self.state)
            cars.write(self.out, cars.history(self.g, before, self.state, now))
            cars.keep(self.out, self.state)
            now = min([now + 10, *(q[0] for places, _ in tracks.values() for q in places if q[0] > now)])  # nothing new told: a look every 10 s is enough

    def past(self, since=-math.inf, before=math.inf, now=0):
        R, older = cars.past(self.g, self.out, since, before, now)
        return sorted(R, key=lambda r: r["start"]), older

    def still(self, start, end, every=5):
        return [(t, 20.5, 6, 0) for t in range(start, end, every)]

    def at(self, start, way):
        return [(start + t, x, y, a) for t, x, y, a in way]

    def test_a_car_that_comes_in_stands_there_and_leaves_makes_two_passages(self):
        way = self.COME + self.still(7, 400) + self.at(400, self.LEAVE)
        self.watch({"c": (way, 408)}, 0, 300)
        (came, parked), _ = self.past(now=300)
        self.assertEqual((came["kind"], came["start"] <= 2, parked["kind"], parked["end"]), ("in", True, "parked", None))
        self.assertAlmostEqual(came["end"], 6, delta=2)  # when it stopped, not when that was sure
        self.assertEqual(came["doors"], [{"door": "gate", "direction": "in"}])
        self.assertLess(math.dist((parked["x"], parked["y"]), (20.5, 6)), .5)
        self.watch({"c": (way, 408)}, 301, 450)
        R, older = self.past(now=450)
        self.assertEqual([r["kind"] for r in R], ["in", "parked", "out"])
        self.assertAlmostEqual(R[2]["start"], 401, delta=2)
        self.assertEqual(R[1]["end"], R[2]["start"])  # played again, it is never missing in between
        self.assertFalse(older)
        self.assertEqual(self.past(since=420)[1], True)  # there are older ones, to ask for

    def test_a_passage_is_told_on_the_way_it_drove_and_kept_as_measured(self):
        """From where the car stood, to where it parked, without a leap at either end."""
        way = self.COME + self.still(7, 400) + self.at(400, self.LEAVE)
        self.watch({"c": (way, 408)}, 0, 450)
        (came, parked, left), _ = self.past(now=450)
        self.assertEqual(came["path"][-1], [came["end"], came["x"], came["y"], came["axis_deg"]])
        self.assertEqual(left["path"][0], [parked["end"], parked["x"], parked["y"], parked["axis_deg"]])
        with open(os.path.join(self.out, "cars.jsonl"), encoding="utf-8") as f:
            kept = [json.loads(l) for l in f]
        self.assertLess(len(kept[0]["path"]), len(came["path"]))
        self.assertIn(kept[0]["path"][1][0], [t for t, *_ in self.COME])

    def test_live_a_car_that_moves_is_shown_on_the_way_it_drives(self):
        way = self.still(0, 200, 1) + self.at(200, self.LEAVE)
        self.watch({"c": (way, 208)}, 0, 205)
        (car,) = cars.shown(self.g, self.state)
        self.assertTrue(car["moving"])
        self.assertEqual((car["path"][0][1:3], car["path"][-1][0]), ([self.state[0]["stay"]["x"], self.state[0]["stay"]["y"]], 205))
        self.assertGreater(len(car["path"]), len(self.state[0]["way"]))

    def test_a_car_that_left_does_not_come_back_where_it_drove(self):
        """Frigate still tracks it a few seconds in the street: that track is no new car, put at the middle of its way."""
        way = self.still(0, 100, 1) + self.at(100, self.LEAVE) + [(t, 15, 2, 90) for t in (109, 110)]
        for now in range(0, 116):
            self.watch({"c": (way, 112)}, now, now)
            if now >= 109:
                self.assertEqual(self.state, [], now)

    def test_a_car_that_stops_on_its_way_makes_one_passage(self):
        """A gate to open, or to close behind it."""
        come = [(t, 16, 5, 12) for t in range(0, 40)] + self.at(40, self.COME)
        self.watch({"c": (come + self.still(47, 300), 300)}, 0, 300)
        self.assertEqual([(r["kind"], r["start"] >= 38) for r in self.past()[0]], [("in", True), ("parked", True)])

    def test_a_short_stop_is_told_once(self):
        """Someone dropped off: in and out within two minutes."""
        self.watch({"c": (self.COME + self.still(7, 60) + self.at(60, self.LEAVE), 68)}, 0, 100)
        (r,), _ = self.past()
        self.assertEqual((r["kind"], [d["direction"] for d in r["doors"]]), ("by", ["in", "out"]))

    def test_a_car_already_there_is_no_arrival(self):
        self.watch({"c": (self.still(0, 300), 300)}, 0, 300)
        self.assertEqual([r["kind"] for r in self.past(now=300)[0]], ["parked"])

    def test_boxes_that_change_and_tracks_that_follow_one_another_make_no_passage(self):
        """A night: Frigate finds the whole of the car, then its front, and starts a new track every 25 s."""
        tracks = {}
        for n in range(12):
            o = [(t, 20.5 - (1.4 if (t // 3 + n) % 2 else 0), 6 - (.8 if (t + n) % 3 == 0 else 0), 0) for t in range(25 * n, 25 * n + 20)]
            tracks[f"n{n}"] = (o, 25 * n + 20)
        self.watch(tracks, 0, 300)
        self.assertEqual({r["kind"] for r in self.past(now=300)[0]}, {"parked"})

    def test_a_car_hidden_for_long_neither_left_nor_came_back(self):
        end = 200 + G.set["car_unseen_seconds"] + 100
        self.watch({"a": (self.still(0, 200), 200), "b": (self.still(end, end + 200), end + 200)}, 0, end + 200)
        self.assertEqual([r["kind"] for r in self.past(now=end + 200)[0]], ["parked", "parked"])

    def test_a_car_lost_on_the_site_did_not_leave(self):
        way = self.still(0, 200) + self.at(200, self.LEAVE[:3])
        self.watch({"c": (way, 203)}, 0, 260)
        self.assertEqual([r["kind"] for r in self.past()[0]], ["parked"])

    def test_a_car_last_seen_waiting_at_the_gate_left(self):
        """It waits for the gate to close, or the closed gate is taken for it a while: it is not parked there."""
        out = self.at(200, self.LEAVE[:7])
        for wait in (20, 60):
            with self.subTest(wait=wait):
                self.out, self.state = tempfile.mkdtemp(dir=self.out), []
                self.watch({"c": (self.still(0, 200) + out + [(t, 16, 5, 12) for t in range(207, 207 + wait)], 207 + wait)}, 0, 300 + G.set["car_unseen_seconds"])
                self.assertEqual([(r["kind"], r["end"] <= 208) for r in self.past()[0]], [("parked", True), ("out", True)])

    def test_a_car_last_seen_waiting_at_the_gate_leaves_the_map(self):
        """A parked car stays for hours without being seen, one that waited at the gate does not."""
        self.watch({"c": (self.still(0, 200) + self.at(200, self.LEAVE[:7]) + [(t, 16, 5, 12) for t in range(207, 247)], 247)}, 0, 250)
        self.assertEqual(len(self.state), 1)
        self.assertEqual(cars.look(self.g, {}, 250 + G.set["car_stop_seconds"], self.state), [])

    def test_a_restart_cuts_and_adds_no_passage(self):
        tracks = {"c": (self.COME + self.still(7, 200) + self.at(200, self.LEAVE), 208)}
        for now in [*range(0, 12, 3), *range(12, 192, 30), *range(192, 240, 3)]:  # stopped and started again every 3 s, the arrival and the departure included
            self.watch(tracks, now, now + (29 if 12 <= now < 192 else 2))
            self.state = cars.kept(self.out)
        self.assertEqual([r["kind"] for r in self.past()[0]], ["in", "parked", "out"])

    def test_written_twice_a_passage_is_told_once_with_the_colour_known_since(self):
        r = {"kind": "in", "id": "c", "start": 5, "end": 9, "x": 1, "y": 1, "axis_deg": 0, "nose_deg": None, "colour": None, "path": [], "doors": [], "people": []}
        cars.write(self.out, [r, r, {"kind": "parked", "id": "c", "start": 9, "end": 50, "x": 1, "y": 1, "axis_deg": 0, "nose_deg": None, "colour": [1, 2, 3]}])
        self.assertEqual([(q["kind"], q["colour"]) for q in self.past()[0]], [("in", [1, 2, 3]), ("parked", [1, 2, 3])])

    def test_the_cars_kept_by_the_version_before_are_read(self):
        self.watch({"c": (self.still(0, 200), 200)}, 0, 200)
        for k in ("stay", "way", "stopped"):
            del self.state[0][k]
        cars.keep(self.out, self.state)
        self.assertEqual(self.past(now=200), ([], False))
        self.watch({"c": (self.still(0, 210), 210)}, 201, 205)
        self.assertEqual([r["kind"] for r in self.past(now=205)[0]], ["parked"])

    def test_who_is_in_the_car_leaves_with_it(self):
        way = self.still(0, 200, 1) + self.at(200, self.LEAVE)
        self.watch({"c": (way, 208)}, 0, 199)
        self.state[0]["people"] = [{"id": "v", "name": "Ada"}]
        self.watch({"c": (way, 208)}, 200, 230)
        self.assertEqual([(r["kind"], r.get("people")) for r in self.past()[0]], [("parked", None), ("out", ["Ada"])])
        parked, left = self.past()[0]
        self.assertEqual(parked["gone"], left["end"])


def png(rows):
    """An image as Frigate serves it, each line written with another filter."""
    out, before = b"", bytes(len(rows[0]) * 3)
    for n, row in enumerate(rows):
        line, f = bytes(v for p in row for v in p), n % 5
        left = lambda i: line[i - 3] if i > 2 else 0
        corner = lambda i: before[i - 3] if i > 2 else 0
        guess = (lambda i: 0, left, lambda i: before[i], lambda i: (left(i) + before[i]) // 2, lambda i: min((left(i), before[i], corner(i)), key=lambda v: abs(left(i) + before[i] - corner(i) - v)))[f]
        out, before = out + bytes([f]) + bytes((v - guess(i)) % 256 for i, v in enumerate(line)), line
    part = lambda k, d: struct.pack(">I", len(d)) + k + d + struct.pack(">I", zlib.crc32(k + d))
    return b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", len(rows[0]), len(rows), 8, 2, 0, 0, 0)) + part(b"IDAT", zlib.compress(out)) + part(b"IEND", b"")


class ColourTest(unittest.TestCase):
    ROWS = [[(180, 20 + x, 30) if 4 <= x < 16 and 3 <= y < 9 else (90, 120, 60) for x in range(20)] for y in range(12)]

    def test_an_image_is_read_without_a_library(self):
        self.assertEqual(cars.pixels(png(self.ROWS)), self.ROWS)

    def test_the_colour_is_that_of_the_middle_of_the_box(self):
        r, g, b = cars.colour(self.ROWS, [.2, .25, .8, .75])
        self.assertEqual((r, b), (180, 30))

    def test_no_colour_from_an_image_without_any(self):
        self.assertIsNone(cars.colour([[(v, v, v) for v in range(100, 120)] for _ in range(12)], [.2, .25, .8, .75]))  # infrared


    def test_neither_the_glass_nor_the_lamps_are_the_colour_of_a_car(self):
        """A white car seen from behind: a dark window above, two red lamps at its sides."""
        rows = [[(90, 120, 60)] * 60 for _ in range(60)]
        for y in range(40):
            for x in range(40):
                rows[y + 10][x + 10] = (25, 25, 30) if 8 <= y < 20 and 8 <= x < 32 else (190, 20, 25) if 18 <= y < 26 and (x < 8 or x >= 32) else (200, 200, 195)
        self.assertEqual(cars.colour(rows, [1 / 6, 1 / 6, 5 / 6, 5 / 6]), [200, 200, 195])


class NoseTest(unittest.TestCase):
    """The nose of a parked car, from the red lamps at the end turned to the camera."""
    def car(self, **more):
        return {"camera": "front", "x": 17.5, "y": 6.5, "axis_deg": 0, "box": cars.block(CAM["front"], 17.5, 6.5, 0, SIZE), "moving": False, "stood": True, "colour": None, "nose_deg": None, "noses": [], **more}

    def image(self, car, lamps=0, light=1, body=(60, 80, 120)):
        """lamps: the part of the width of the end that is red, at each side."""
        rows, (_, (x0, y0, x1, y1)) = [[(90, 130, 60)] * 320 for _ in range(180)], cars.end_seen(G, car)
        for y in range(int(y0 * 180), int(y1 * 180) + 1):
            for x in range(int(x0 * 320), int(x1 * 320) + 1):
                side = min(x - x0 * 320, x1 * 320 - x) / ((x1 - x0) * 320)
                rows[y][x] = (200, 30, 30) if lamps and side < lamps else body
        return [[tuple(int(v * light) for v in p) for p in r] for r in rows]

    def read(self, car, *images):
        for rows in images:
            cars.told(G, car, rows)
        return car["nose_deg"]

    def test_red_lamps_at_the_near_end_tell_the_nose_is_at_the_other(self):
        c = self.car()  # the camera is at x = 12: the end at 180 degrees is turned to it
        self.assertEqual(self.read(c, *[self.image(c, .1)] * 3), 0)
        c = self.car()
        self.assertEqual(self.read(c, *[self.image(c)] * 3), 180)

    def test_a_nose_is_told_only_when_sure(self):
        c = self.car()
        yes, no = self.image(c, .1), self.image(c)
        self.assertIsNone(self.read(c, yes, no, yes))  # someone in front of a lamp, once
        few, (_, (x0, y0, x1, y1)) = self.image(c), cars.end_seen(G, c)
        for y in range(int(y0 * 180), int((y0 + .06 * (y1 - y0)) * 180) + 1):
            few[y][int(x0 * 320):int((x0 + .06 * (x1 - x0)) * 320) + 1] = [(200, 30, 30)] * (int((x0 + .06 * (x1 - x0)) * 320) + 1 - int(x0 * 320))
        self.assertIsNone(self.read(self.car(), few, few, few))  # hardly any red
        self.assertIsNone(self.read(self.car(), *[self.image(c, 0, 1, (170, 30, 30))] * 3))  # a red car
        self.assertIsNone(self.read(self.car(), *[self.image(c, .1, .2)] * 3))  # night
        self.assertIsNone(cars.end_seen(G, self.car(axis_deg=80)))  # seen from the side

    def test_the_nose_is_kept_as_the_car_turns_and_backs(self):
        c = self.car(nose_deg=180, moving=True)
        for axis in (20, 50, 85, 130, 170, 10):  # the axis is between 0 and 180: past it, it starts again
            c["axis_deg"] = axis
            cars._keep_nose(c)
        self.assertEqual(c["nose_deg"], 10)  # half a turn
        c["axis_deg"] = 100  # an axis that leaps was wrong
        cars._keep_nose(c)
        self.assertIsNone(c["nose_deg"])

    def test_the_nose_is_told_to_the_map_and_to_the_history(self):
        state = [{**self.car(nose_deg=180), "id": "c", "since": 0, "last_seen": 5, "people": [], "path": []}]
        self.assertEqual(cars.shown(G, state)[0]["nose_deg"], 180)
        with tempfile.TemporaryDirectory() as out:
            r = {"id": "c", "x": 1, "y": 1, "axis_deg": 0, "colour": None}
            cars.write(out, [{**r, "kind": "in", "start": 0, "end": 5, "nose_deg": None}, {**r, "kind": "parked", "start": 5, "end": 9, "nose_deg": 180}])
            self.assertEqual([q["nose_deg"] for q in cars.past(G, out, 0, 99, 99)[0]], [180, 180])  # came by night, read by day

    def test_one_small_image_is_asked_for_and_none_once_all_is_known(self):
        c = self.car(id="c", last_seen=100)
        asked = []

        def get(url, timeout):
            asked.append(url)
            return io.BytesIO(png(self.image(c, .1)))
        with mock.patch.object(watch.urllib.request, "urlopen", get):
            for now in range(100, 700, 50):
                c["last_seen"] = now
                watch.tint(G, "http://frigate", [c], now)
        self.assertEqual((asked, c["colour"], c["nose_deg"]), (["http://frigate/api/front/latest.png?height=180"] * 3, [60, 80, 120], 0))


    def test_a_colour_is_not_read_while_someone_may_stand_before_the_car(self):
        c, asked = self.car(id="c", last_seen=100), []

        def get(url, timeout):
            asked.append(url)
            return io.BytesIO(png(self.image(c, .1)))
        with mock.patch.object(watch.urllib.request, "urlopen", get):
            watch.tint(G, "http://frigate", [c], 100, [{"camera": "front", "last_seen": 100}])
            self.assertEqual((asked, c["colour"]), ([], None))
            watch.tint(G, "http://frigate", [c], 100, [{"camera": "back", "last_seen": 100}, {"camera": "front", "last_seen": 50}])
        self.assertEqual((len(asked), c["colour"]), (1, [60, 80, 120]))

    def test_one_odd_image_does_not_make_the_colour(self):
        c = self.car(id="c")
        with mock.patch.object(cars, "colour", side_effect=[[180, 150, 110], [200, 202, 205], [205, 204, 203], [0, 0, 0]]):
            for _ in range(4):
                cars.told(G, c, self.image(c, .1))
        self.assertEqual(c["colour"], [200, 202, 203])  # yellowed once by a lamp


class FeedTest(unittest.TestCase):
    def test_the_boxes_of_the_cars_are_kept_as_they_come(self):
        f = feed.Feed(60)
        for t in (10, 10, 11):  # the same frame twice
            f.take("a", "front", t, [.1, .2, .3, .4], False)
        self.assertEqual([b[0] for b in f.now(12)["a"]["boxes"]], [10, 11])
        self.assertEqual([round(v, 6) for v in f.now(12)["a"]["boxes"][0][1:]], [.1, .2, .4, .6])
        f.take("a", "front", 12, [.1, .2, .3, .4], True)
        self.assertTrue(f.now(12)["a"]["ended"])
        self.assertEqual(f.now(12 + 61), {})  # an ended one is forgotten

    def test_a_car_still_tracked_is_not_forgotten_until_the_line_is_cut(self):
        f = feed.Feed(60)
        f.take("a", "front", 10, [.1, .2, .3, .4], False)
        self.assertEqual(len(f.now(10 + 3600)["a"]["boxes"]), 1)
        f.cut()
        self.assertEqual(f.now(10 + 3600), {})


if __name__ == "__main__":
    unittest.main()
