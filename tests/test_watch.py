import contextlib
import copy
import io
import json
import math
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from footprint_map import site as sitefile
from footprint_map import watch
from footprint_map.ground import Ground
from tests.test_engine import G, H, HOME as HOME_SITE, SITE, event

WALK = [event("front", [(0, 14, 5), (3, 15, 7.3)]), event("back", [(6.5, 13, 15), (9, 15, 17.5)], name="Ada")]


class WatchTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.out = self.dir.name

    def read(self, name):
        with open(os.path.join(self.out, name), encoding="utf-8") as f:
            return f.read()

    def test_someone_on_the_site_is_in_the_live_state_with_a_growing_circle(self):
        written = set()
        (p,), ended = watch.cycle(G, WALK, 10, self.out, written)
        self.assertEqual((p["name"], p["camera"], ended), ("Ada", "back", []))
        self.assertAlmostEqual(p["x"], 15, delta=.6)
        later = watch.cycle(G, WALK, 60, self.out, written)[0][0]
        self.assertGreater(later["radius_m"], 5 * p["radius_m"])
        self.assertEqual(json.loads(self.read("live.json"))["people"][0]["id"], p["id"])
        self.assertFalse(os.path.exists(os.path.join(self.out, "journal.txt")))

    def test_someone_lost_at_the_door_of_a_home_is_no_longer_on_the_map(self):
        front, late = WALK[:1], 3 + G.set["indoors_seconds"] + 1  # ends at the front door of the house
        self.assertEqual(len(watch.cycle(H, front, late - 2, self.out, set())[0]), 1)
        self.assertEqual(watch.cycle(H, front, late, self.out, set()), ([], []))  # off the map; the visit is written when it ends
        self.assertEqual(len(watch.cycle(G, front, late, self.out, set())[0]), 1)  # a building that is not a home: still there, in a growing circle

    def test_someone_frigate_still_tracks_is_seen_even_when_standing_still(self):
        still = {**WALK[0], "end_time": None}  # at the door of the home, not moving: no new place, but still in the image
        (p,) = watch.cycle(H, [still], 3 + 4 * G.set["indoors_seconds"], self.out, set())[0]
        self.assertEqual(p["radius_m"], G.set["join_distance_m"])  # there, as nearly as a camera places a person who does not move
        people, ended = watch.cycle(H, [still], 3 + 2 * G.set["link_seconds"], self.out, set())
        self.assertEqual((len(people), ended), (1, []))  # nor is their visit over

    def test_someone_held_for_want_of_images_is_not_taken_for_standing_still(self):
        """A camera whose picture stalls: Frigate counts the images without a person, and holds the track while none comes."""
        held, now = {**WALK[0], "end_time": None}, 3 + 20
        look = lambda *a, **k: watch.cycle(G, [held], now, self.out, set(), *a, **k)[0][0]
        name = next(c.get("frigate", c["id"]) for c in SITE["cameras"] if c["id"] == "front")
        steady, stalled = look(), look(unsteady={name})
        self.assertEqual((steady["last_seen"], steady["radius_m"]), (now, G.set["join_distance_m"]))
        self.assertEqual(stalled["last_seen"], 3)  # where they were last placed, no longer seen there
        self.assertGreater(stalled["radius_m"], G.set["doubt_reach_m"])
        self.assertEqual(look(unsteady={"another"}), steady)
        early = watch.cycle(G, [held], 6, self.out, set(), unsteady={name})[0][0]
        self.assertEqual(early["last_seen"], 6)  # just placed: images do come

    def test_the_cameras_whose_picture_stalls_are_those_frigate_says(self):
        told = {"cameras": {"a": {"connection_quality": "unusable"}, "b": {"connection_quality": "fair"}, "c": {}, "d": {"connection_quality": "poor"}}}
        with mock.patch.object(watch.urllib.request, "urlopen", return_value=io.BytesIO(json.dumps(told).encode())):
            self.assertEqual(watch.unsteady("http://frigate/"), {"a", "d"})

    def test_the_doubt_starts_at_the_last_place_even_while_frigate_holds_the_track(self):
        held = {**WALK[0], "end_time": None}  # last placed at 3 s; Frigate keeps a track a few seconds after losing the person
        (at,), (soon,) = watch.cycle(G, [held], 3, self.out, set())[0], watch.cycle(G, [held], 7, self.out, set())[0]
        self.assertGreater(soon["radius_m"], at["radius_m"] + 4)  # four seconds: they can have walked on, out of the image
        self.assertEqual(soon["last_seen"], 7)                   # yet still tracked: seen
        # Held for long with places the engine left out (feet hidden): they move, where is not known.
        hidden = {**held, "data": {"path_data": held["data"]["path_data"] + [[[.5, 1.0], 20], [[.6, 1.0], 30]]}}
        (p,) = watch.cycle(G, [hidden], 31, self.out, set())[0]
        if [l for l in p["trail"] if l["kind"] == "seen"][-1]["points"][-1][0] < 20:  # those two were left out
            self.assertGreater(p["radius_m"], 5)
        # The circle grows fast at first, as fast as people leave the image, then slowly: they are seldom seen again far away.
        lost = {**WALK[0], "end_time": 3}
        radius = lambda s: watch.cycle(G, [lost], 3 + s, self.out, set())[0][0]["radius_m"]
        self.assertAlmostEqual(radius(2), 2 * G.set["drift_m_s"], delta=.5)
        self.assertLess(radius(60), G.set["doubt_reach_m"] + 60 * G.set["doubt_drift_m_s"] + .5)
        self.assertGreater(radius(60), radius(20))

    def test_unseen_someone_is_moved_along_the_way_most_often_taken_from_there(self):
        lost = [event("front", [(0, 21, 5.5), (2, 23, 5.5)])]
        way = {"kind": "estimated", "from": 0, "to": 20, "points": [[23.4, 5.2], [23.4, 15.2]]}
        visit = {"legs": [{"kind": "seen", "points": [[0, 23, 5]]}, way, {"kind": "seen", "points": [[20, 23, 15], [25, 5, 25]]}]}
        known = watch.learn({"ways": [], "ends": []}, [visit, visit])
        (p,) = watch.cycle(G, lost, 12, self.out, set(), known=known)[0]
        self.assertNotIn("supposed", p)  # taken twice only: not a habit yet
        self.assertGreater(p["radius_m"], 3)
        (p,) = watch.cycle(G, lost, 12, self.out, set(), known=watch.learn(known, [visit]))[0]
        self.assertEqual((p["supposed"]["times"], p["supposed"]["of"], p["x"]), (3, 3, 23.4))
        self.assertAlmostEqual(p["y"], 10.2, delta=.1)  # unseen for 10 s of the 20 s the way takes: half way
        self.assertGreater(p["radius_m"], 5)  # a guess: the doubt grows all the same
        late = 20 * G.set["habit_late"] + 1  # longer than this way ever took: they did not take it, nothing is supposed any more
        self.assertIn("supposed", watch.cycle(G, lost, 2 + late - 2, self.out, set(), known=known)[0][0])
        (p,) = watch.cycle(G, lost, 2 + late, self.out, set(), known=known)[0]
        self.assertNotIn("supposed", p)
        self.assertAlmostEqual(p["x"], 23, delta=.5)  # back where they were last seen, in a circle that grew all that time
        self.assertAlmostEqual(p["y"], 5.5, delta=.2)
        self.assertGreater(p["radius_m"], 8)
        away = [[30, 23, 5.4]] * 4  # more often, people lost there are not seen again: nothing is supposed
        for end in away:
            watch.learn(known, [{"legs": [{"kind": "seen", "points": [end]}]}])
        self.assertNotIn("supposed", watch.cycle(G, lost, 12, self.out, set(), known=known)[0][0])

    def test_the_journal_teaches_the_ways_at_the_next_start(self):
        watch.cycle(G, WALK, 500, self.out, set())
        known = watch.learned(self.out)
        self.assertEqual((len(known["ways"]), len(known["ends"])), (1, 1))

    def test_who_left_by_a_gate_to_a_space_marked_away_is_soon_off_the_map(self):
        s = copy.deepcopy(SITE)
        next(p for p in s["spaces"] if p["id"] == "street")["away"] = True  # beyond the gate, nobody is followed
        self.assertEqual(sitefile.errors(s), [])
        g, walk = Ground(s), [{**event("front", [(0, 15.5, 7), (1, 15.3, 6), (2, 15.1, 5)]), "end_time": 3}]  # walking to the gate
        (p,) = watch.cycle(g, walk, 4, self.out, set())[0]
        self.assertEqual([(d["door"], d["direction"], d["home"]) for d in p["doors"][-1:]], [("gate", "in", True)])
        self.assertEqual(watch.cycle(g, walk, 2 + g.set["indoors_seconds"] + 1, self.out, set())[0], [])
        self.assertEqual(len(watch.cycle(G, walk, 2 + G.set["indoors_seconds"] + 1, self.out, set())[0]), 1)  # an ordinary gate: they may come back
        self.assertTrue(sitefile.errors({**s, "spaces": [{**s["spaces"][0], "away": "yes"}] + s["spaces"][1:]}))

    def test_a_piece_cut_from_the_one_that_follows_does_not_stay_as_a_second_dot(self):
        # Two people lost together and found together cannot be told apart: four pieces. The two who are there now
        # are shown; the pieces they may be going on from are not kept beside them as two more people.
        a1 = event("front", [(i, 14 + .9 * i, 5.4) for i in range(5)], id="a1")
        b1 = event("front", [(i + .1, 14 + .9 * i, 6.3) for i in range(5)], id="b1")
        a2 = {**event("front", [(12 + i, 19.5 + .9 * i, 5.5) for i in range(4)], id="a2"), "end_time": None}
        b2 = {**event("front", [(12.1 + i, 19.5 + .9 * i, 6.2) for i in range(4)], id="b2"), "end_time": None}
        self.assertEqual(len(watch.cycle(G, [a1, b1], 8, self.out, set())[0]), 2)  # lost, not yet found: still on the map
        people = watch.cycle(G, [a1, b1, a2, b2], 16, self.out, set())[0]
        self.assertEqual(sorted(p["id"] for p in people), ["a2", "b2"])

    def test_lost_round_a_corner_from_a_door_of_a_home_is_soon_off_the_map(self):
        s = copy.deepcopy(SITE)  # a glazed porch whose door is on its far side: people are lost at the corner before it
        s["elements"].append({"id": "porch", "name": "Porch", "does": "enclosed", "look": "building", "home": True, "fix": {"see_through": True},
                              "shape": {"form": "rectangle", "x": 21, "y": 6, "length_m": 2, "width_m": 2, "angle_deg": 0}})
        s["openings"].append({"id": "porch-door", "name": "Porch door", "x": 22, "y": 6, "width_m": .9})
        g, walk = Ground(s), [{**event("front", [(1.6, 19.6, 4.6), (2, 19.6, 4.6)]), "end_time": 3}]
        (p,) = watch.cycle(g, walk, 4, self.out, set())[0]
        self.assertEqual([(d["door"], d["towards"]) for d in p["doors"][-1:]], [("porch-door", False)])  # likely, not sure
        self.assertEqual(watch.cycle(g, walk, 2 + g.set["indoors_seconds"] + 1, self.out, set())[0], [])
        # Next to a door in plain view and not walking to it: still outside, they stay on the map.
        busy = [{**event("front", [(0, 16.8, 7.2), (1, 16.9, 7.1), (2, 16.8, 7.2)]), "end_time": 3}]
        self.assertEqual(len(watch.cycle(H, busy, 2 + H.set["indoors_seconds"] + 1, self.out, set())[0]), 1)

    def test_who_left_with_a_car_is_soon_off_the_map(self):
        s = copy.deepcopy(SITE)
        s["elements"].append({"id": "cars", "name": "Cars", "does": "movable", "look": "gravel", "shape": {"form": "rectangle", "x": 20.5, "y": 6, "length_m": 4, "width_m": 2.4, "angle_deg": 0}})
        g, walk = Ground(s), [{**event("front", [(0, 15.2, 7), (2, 17.5, 6.6), (4, 19.6, 6.2)]), "end_time": 5}]
        self.assertEqual(len(watch.cycle(g, walk, 9, self.out, set())[0]), 1)
        self.assertEqual(watch.cycle(g, walk, 4 + g.set["indoors_seconds"] + 1, self.out, set())[0], [])
        self.assertEqual(watch.plan(g)["parked"]["cars"], "Cars")

    def test_a_way_drawn_never_goes_through_what_cannot_be_walked(self):
        s = copy.deepcopy(SITE)
        s["elements"].append({"id": "crate", "name": "Crate", "does": "closed", "look": "wood", "shape": {"form": "rectangle", "x": 14.6, "y": 5.6, "length_m": 1.2, "width_m": 2.6, "angle_deg": 0}})
        g = Ground(s)
        walked = lambda P: all(g.c[g.at(a[0] + (b[0] - a[0]) * i / 40, a[1] + (b[1] - a[1]) * i / 40)] < 2 for a, b in zip(P, P[1:]) for i in range(41))
        # Two sightings on either side of the crate: the line between them is drawn around it, with its times.
        leg = watch._leg(g, {"kind": "seen", "points": [[0, 13.4, 5.6], [4, 15.9, 5.6]]})
        self.assertGreater(len(leg["points"]), 2)
        self.assertTrue(walked([p[1:] for p in leg["points"]]))
        self.assertEqual([p[0] for p in leg["points"]], sorted(p[0] for p in leg["points"]))
        # Two pieces of one passage, joined across it: a way is drawn between them too.
        a, b = {"kind": "seen", "from": 0, "to": 1, "camera": "front", "points": [[0, 13.2, 5.6], [1, 13.4, 5.6]]}, {"kind": "seen", "from": 5, "to": 6, "camera": "front", "points": [[5, 15.9, 5.6], [6, 16.2, 5.6]]}
        trail = watch._trail(g, [a, b])
        self.assertEqual([l["kind"] for l in trail], ["seen", "estimated", "seen"])
        self.assertTrue(walked(trail[1]["points"]))
        before, dots, after = watch._trail(G, [a, b])  # nothing in the way: straight on, in dots, never a gap
        self.assertEqual((dots["kind"], dots["points"]), ("estimated", [before["points"][-1][1:], after["points"][0][1:]]))
        self.assertEqual((dots["from"], dots["to"]), (before["points"][-1][0], after["points"][0][0]))
        near = {"kind": "seen", "points": [[9, *before["points"][-1][1:]], [12, *b["points"][-1][1:]]]}
        self.assertEqual([l["kind"] for l in watch._trail(G, [a, near])], ["seen", "seen"])  # they touch already
        # Gone in by a door: the way drawn goes on to the door and touches it, in dots: no camera saw that stretch.
        went = {**event("front", [(0, 17.5, 5.5), (1, 16.7, 6.3), (2, 16.0, 7.0)]), "end_time": 2}
        (p,) = watch.cycle(H, [went], 3, self.out, set())[0]
        last = p["trail"][-1]
        self.assertEqual((last["kind"], last["from"]), ("estimated", 2))
        self.assertAlmostEqual(math.dist(last["points"][-1], (15, 8)), 0, delta=.5)
        self.assertEqual(p["trail"][-2]["points"][-1][0], 2)  # the places seen are left as they were
        self.assertAlmostEqual(p["x"], 16, delta=.5)          # and so is the place written for the measures

    def test_a_way_drawn_is_one_line_that_turns_where_they_turned(self):
        # Along the garden, then square to the left: what came after the corner is known, the line does not go on past it.
        walk = [[i, 18.5 + min(i, 4), 18 - max(0, i - 4)] for i in range(8)]
        points = watch._leg(G, {"kind": "seen", "points": walk})["points"]
        self.assertLess(max(p[1] for p in points), 22.5 + .15)
        self.assertEqual((points[0][0], points[-1][0]), (0, 7))
        self.assertEqual([p[0] for p in points], sorted(p[0] for p in points))
        turns = [math.degrees(abs(math.remainder(math.atan2(c[2] - b[2], c[1] - b[1]) - math.atan2(b[2] - a[2], b[1] - a[1]), 2 * math.pi))) for a, b, c in zip(points, points[1:], points[2:])]
        self.assertLess(max(turns), 60)  # a bend, not a corner of 90 degrees
        # A way estimated begins and ends where the lines drawn before and after it do, not at the places they were steadied from.
        a = {"kind": "seen", "points": [[0, 12.5, 5], [1, 13.5, 5], [2, 14.2, 5.7]]}
        b = {"kind": "seen", "points": [[8, 17.2, 4.3], [9, 18, 5], [10, 19, 5]]}
        way = {"kind": "estimated", "from": 2, "to": 8, "points": [[14.2, 5.7], [15.5, 5], [17.2, 4.3]]}
        before, dots, after = watch._trail(G, [a, way, b])
        self.assertEqual((dots["points"][0], dots["points"][-1]), (before["points"][-1][1:], after["points"][0][1:]))
        self.assertEqual(way["points"][0], [14.2, 5.7])  # a drawing only: the visit is left as it was

    def test_a_way_drawn_goes_around_a_parked_car(self):
        car = {"kind": "parked", "x": 22, "y": 6, "axis_deg": 90, "start": 0, "end": 100}
        on = lambda P: any(abs(a[0] + (b[0] - a[0]) * i / 40 - 22) < .8 and abs(a[1] + (b[1] - a[1]) * i / 40 - 6) < 2 for a, b in zip(P, P[1:]) for i in range(41))
        seen, guess = {"kind": "seen", "points": [[10, 20, 6], [16, 24, 6]]}, {"kind": "estimated", "from": 10, "to": 16, "points": [[20, 6], [22, 6.2], [24, 6]]}
        for leg in (seen, guess):
            before, after = ([p[-2:] for p in watch._drawn(G, [leg], (), cars)[0]["points"]] for cars in ((), [car]))
            self.assertTrue(on(before))
            self.assertFalse(on(after))
            self.assertEqual((after[0], after[-1]), (before[0], before[-1]))
        (leg,) = watch._drawn(G, [seen], (), [car])
        self.assertEqual([p[0] for p in leg["points"]], sorted(p[0] for p in leg["points"]))
        # Come later, or gone before: not in the way then.
        for start, end in ((20, None), (0, 9)):
            self.assertTrue(on([p[1:] for p in watch._drawn(G, [seen], (), [{**car, "start": start, "end": end}])[0]["points"]]))
        # Who gets in it is taken to it; a car across the whole garden leaves the way as it was.
        for leg, cars in (({"kind": "seen", "points": [[10, 20, 6], [16, 22, 6]]}, [car]), (seen, [{**car, "y": y} for y in (4, 8, 12, 16, 20)])):
            places = lambda *cars: [p for p in watch._drawn(G, [leg], (), *cars)[0]["points"] if len(p) == 2 or p[0] in {q[0] for q in leg["points"]}]
            self.assertEqual(places(cars), places())  # but for the bends between the places seen
        # Seen a little in its side, they are beside it.
        (leg,) = watch._drawn(G, [{"kind": "seen", "points": [[10, 20, 6], [16, 21.4, 6]]}], (), [car])
        self.assertAlmostEqual(leg["points"][-1][1], 21, delta=.15)

    def test_a_way_drawn_starts_at_the_door_they_came_out_of(self):
        out = {**event("front", [(0, 16.0, 7.0), (1, 16.7, 6.3), (2, 17.5, 5.5)]), "end_time": None}  # first seen 1.4 m from the door, walking away
        (p,) = watch.cycle(H, [out], 2, self.out, set())[0]
        first = p["trail"][0]
        self.assertEqual((first["kind"], first["to"]), ("estimated", 0))
        self.assertLess(first["from"], 0)  # before the first sighting: the dot, already farther, is not held back
        self.assertAlmostEqual(math.dist(first["points"][0], (15, 8)), 0, delta=.5)
        self.assertAlmostEqual(math.dist(first["points"][-1], p["trail"][1]["points"][0][1:]), 0, delta=.2)
        # Something closed between the door and the first place: around it.
        s = copy.deepcopy(HOME_SITE)
        s["elements"].append({"id": "crate", "name": "Crate", "does": "closed", "look": "wood", "shape": {"form": "rectangle", "x": 15.8, "y": 7.3, "length_m": .5, "width_m": .5, "angle_deg": 0}})
        g = Ground(s)
        (q,) = watch.cycle(g, [{**event("front", [(0, 16.8, 6.6), (1, 17.5, 6.0), (2, 18.2, 5.4)]), "end_time": None}], 2, self.out, set())[0]
        P = q["trail"][0]["points"]
        self.assertEqual(q["trail"][0]["kind"], "estimated")
        self.assertTrue(all(g.c[g.at(a[0] + (b[0] - a[0]) * i / 40, a[1] + (b[1] - a[1]) * i / 40)] < 2 for a, b in zip(P, P[1:]) for i in range(41)))
        # No door, or a door only next to them: nothing is added.
        (r,) = watch.cycle(H, [{**event("front", [(0, 20, 5.5), (1, 21, 5.5)]), "end_time": None}], 1, self.out, set())[0]
        self.assertEqual([l["kind"] for l in r["trail"]], ["seen"])

    def test_what_is_older_than_the_days_kept_is_forgotten(self):
        day, now = 86400, 200 * 86400
        with open(os.path.join(self.out, "journal.jsonl"), "w") as f:
            f.writelines(json.dumps({"id": n, "end": now - age * day}) + "\n" for n, age in (("old", 100), ("new", 10)))
        with open(os.path.join(self.out, "journal.txt"), "w") as f:
            f.writelines(time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - age * day)) + f"  {n}\n" for n, age in (("old", 100), ("new", 10)))
        with open(os.path.join(self.out, "shown.jsonl"), "w") as f:
            f.writelines(json.dumps({"time": now - age * day, "people": []}) + "\n" for age in (100, 10))
        watch.forget(self.out, G.set["keep_days"], now)
        self.assertEqual([json.loads(l)["id"] for l in self.read("journal.jsonl").splitlines()], ["new"])
        self.assertEqual([l[-3:] for l in self.read("journal.txt").splitlines()], ["new"])
        self.assertEqual(len(self.read("shown.jsonl").splitlines()), 1)
        # A line that cannot be dated (a name Frigate gave with a line break in it, a file cut short) must not stop it.
        with open(os.path.join(self.out, "journal.txt"), "a") as f:
            f.write("not a date\n")
        with open(os.path.join(self.out, "journal.jsonl"), "a") as f:
            f.write('{"id": "half"\n' + json.dumps({"id": "older", "end": now - 100 * day}) + "\n")
        watch.forget(self.out, G.set["keep_days"], now)
        self.assertEqual([l[-3:] for l in self.read("journal.txt").splitlines()], ["new"])
        self.assertEqual([json.loads(l)["id"] for l in self.read("journal.jsonl").splitlines()], ["new"])
        watch.forget(self.out, G.set["keep_days"], now)  # nothing to forget, no file yet: no harm
        os.remove(os.path.join(self.out, "shown.jsonl"))
        watch.forget(self.out, G.set["keep_days"], now)

    def test_a_person_placed_some_time_after_frigate_began_to_track_them_is_rehearsed_too(self):
        watch.rehearse(G, [{**event("front", [(3, 14, 5), (6, 15, 7.3)]), "start_time": 0, "end_time": 8}], self.out)
        self.assertEqual(len(self.read("journal.txt").splitlines()), 1)

    def test_what_the_map_showed_is_kept_and_judged_against_what_is_known_afterwards(self):
        watch.rehearse(G, WALK, self.out)  # the export, look by look, as if it happened now
        shown = [json.loads(l) for l in self.read("shown.jsonl").splitlines()]
        self.assertEqual(shown[0]["time"], 0)
        self.assertEqual(set(shown[0]["people"][0]), {"id", "x", "y", "radius_m", "unseen", "supposed"})
        self.assertEqual(len(self.read("journal.txt").splitlines()), 1)
        q = watch.quality(self.out)
        self.assertEqual((q["visits"], q["seen"]["looks"] > 0, q["unseen"]["looks"] > 0), (1, True, True))
        self.assertLess(q["seen"]["median_m"], 1)       # while a camera sees them, the dot is on them
        self.assertGreater(q["unseen"]["median_m"], 2)  # between the two cameras nothing is supposed here: the dot waits behind them
        self.assertGreater(q["after_seconds"], 60)      # and it stays until the visit is given up
        # Seen again by the other camera after 3.5 s: the dot had stayed where they were lost, in a circle too small.
        (back,) = [s for s in q["back"]["spans"] if s["times"]]
        self.assertEqual((back["from_s"], back["to_s"], back["times"], q["back"]["all"]["times"]), (3, 10, 1, 1))
        self.assertAlmostEqual(back["median_m"], math.dist((15, 7.3), (13, 15)), delta=.6)
        self.assertAlmostEqual(back["median_m"], back["stayed_median_m"], delta=.3)
        self.assertEqual((back["close"], back["in_circle"]), (0, 0))
        self.assertIn("not placed for 3 s to 10 s, 1 times", watch.report(q))
        self.assertEqual(watch.quality(self.out, {**G.set, "quality_gap_seconds": 4})["back"]["all"]["times"], 0)

    def test_a_visit_that_ended_is_written_once_even_after_a_restart(self):
        written = set()
        people, ended = watch.cycle(G, WALK, 500, self.out, written)
        self.assertEqual((people, len(ended)), ([], 1))
        watch.cycle(G, WALK, 510, self.out, written)
        watch.cycle(G, WALK, 520, self.out, watch.already(self.out))
        self.assertEqual(len(self.read("journal.txt").splitlines()), 1)
        self.assertEqual([json.loads(l)["name"] for l in self.read("journal.jsonl").splitlines()], ["Ada"])
        self.assertEqual(json.loads(self.read("live.json")), {"time": 520, "people": [], "cars": []})
        # Later its first track is too old to be read: what is left of the visit is not another visit.
        self.assertEqual(watch.cycle(G, WALK[1:], 530, self.out, written)[1], [])
        self.assertEqual(watch.cycle(G, WALK[1:], 540, self.out, watch.already(self.out))[1], [])
        self.assertEqual(len(self.read("journal.txt").splitlines()), 1)

    def test_past_visits_are_given_the_latest_first_and_by_parts_with_their_trail(self):
        legs = lambda t: [{"kind": "seen", "camera": "front", "from": t, "to": t + 3, "points": [[t, 14, 5], [t + 3, 15, 7.3]]}]
        door = {"door": "nowhere", "direction": "in", "time": 103, "place": None, "indoors": True, "home": True}  # as written before `towards` was
        with open(os.path.join(self.out, "journal.jsonl"), "w") as f:
            for t in (300, 100, 200):
                f.write(json.dumps({"id": str(t), "name": None, "start": t, "end": t + 3, "tracks": [], "cameras": ["front"], "legs": legs(t), "doors": [door] if t == 100 else []}) + "\n")
        g = copy.copy(G)
        g.set = {**G.set, "journal_visits": 2}
        first = watch.visits(g, self.out)
        self.assertEqual(([v["id"] for v in first["visits"]], first["more"]), (["300", "200"], True))
        self.assertEqual((first["visits"][0]["trail"][0]["points"][0][0], first["visits"][0]["trail"][-1]["points"][-1][0]), (300, 303))
        rest = watch.visits(g, self.out, first["visits"][-1]["start"])
        self.assertEqual(([v["id"] for v in rest["visits"]], rest["visits"][0]["doors"], rest["more"]), (["100"], [{"door": "nowhere", "direction": "in"}], False))

    def test_the_cars_come_with_the_visits_of_the_same_time(self):
        """Apart from the journal: the version before still reads it, and cars teach no way."""
        with open(os.path.join(self.out, "journal.jsonl"), "w") as f:
            for t in (100, 200, 300):
                f.write(json.dumps({"id": str(t), "name": None, "start": t, "end": t + 3, "tracks": [], "legs": [], "doors": []}) + "\n")
        car = lambda kind, start, end: {"kind": kind, "id": f"c{start}", "start": start, "end": end, "colour": None, "nose_deg": None}
        with open(os.path.join(self.out, "cars.jsonl"), "w") as f:
            f.writelines(json.dumps(c) + "\n" for c in (car("in", 50, 60), car("parked", 60, 250), car("out", 250, 260), car("in", 310, 320)))
        g = copy.copy(G)
        g.set = {**G.set, "journal_visits": 2}
        first = watch.visits(g, self.out)
        self.assertEqual(([c["start"] for c in first["cars"]], first["more"], first["more_cars"]), ([60, 250, 310], True, True))
        rest = watch.visits(g, self.out, 200)
        self.assertEqual(([c["start"] for c in rest["cars"]], rest["more"], rest["more_cars"]), ([50, 60], False, False))
        watch.forget(self.out, 1, 86400 + 100)
        with open(os.path.join(self.out, "cars.jsonl")) as f:
            self.assertEqual([json.loads(l)["start"] for l in f], [60, 250, 310])

    def visit(self, id, start, end, first=(14, 5), last=(14, 5), doors=()):
        return {"id": id, "name": None, "start": start, "end": end, "legs": [{"kind": "seen", "camera": "front", "points": [[start, *first], [end, *last]]}], "doors": list(doors)}

    def run_of(self, kind, start, end, at=(20.5, 6)):
        return {"kind": kind, "id": "c", "start": start, "end": end, "x": at[0], "y": at[1], "axis_deg": 0, "nose_deg": None, "colour": None, "people": [], "doors": [],
                "path": [[start, *((15, 4) if kind == "in" else at), 0], [end, *(at if kind == "in" else (15, 4)), 0]]}

    def together(self, V, runs, **set):
        g = copy.copy(G)
        g.set = {**G.set, **set}
        by = {}
        for key, (scene, _) in watch.scenes(g, V, runs).items():
            by.setdefault(scene, []).append(key.split()[0])
        return sorted(map(sorted, by.values()))

    def test_those_there_at_the_same_time_are_one_scene(self):
        self.assertEqual(self.together([self.visit("a", 0, 60), self.visit("b", 50, 90), self.visit("c", 80, 100), self.visit("d", 101, 120)], []), [["a", "b", "c"], ["d"]])

    def test_who_gets_out_of_a_car_is_with_it_and_who_only_passes_later_is_not(self):
        beside, away = (20.5, 7.5), (14, 5)
        came, left = self.run_of("in", 0, 7), self.run_of("out", 300, 308)
        V = [self.visit("out", 20, 40, first=beside), self.visit("by", 45, 60), self.visit("back", 250, 280, last=beside), self.visit("late", 500, 510, first=beside)]
        self.assertEqual(self.together(V, [came, left]), [["back", "out"], ["by"], ["in", "out"], ["late"]])
        self.assertEqual(self.together([self.visit("p", 20, 40, first=away)], [came]), [["in"], ["p"]])
        self.assertEqual(self.together([self.visit("p", 20, 40, first=beside)], [came], scene_seconds=10), [["in"], ["p"]])
        said = [{"door": "cars", "direction": "in", "vehicle": True}]
        self.assertEqual(self.together([self.visit("p", 250, 280, last=away, doors=said)], [left]), [["out", "p"]])  # the journal already says they went among the cars

    def test_a_car_that_left_tells_who_was_lost_beside_it(self):
        left = self.run_of("out", 300, 308)
        ada = {**self.visit("ada", 240, 262, last=(20.5, 7.5)), "name": "Ada"}  # 38 s before: getting in takes time
        self.assertEqual(self.together([ada], [left]), [["ada", "out"]])
        V = [ada, self.visit("by", 240, 262), self.visit("again", 340, 350)]
        self.assertEqual(watch.driving(G, V, left), ["Ada"])
        self.assertEqual(watch.driving(G, V[1:], {**left, "people": [None]}), [None])  # as it was told live

    def test_a_scene_is_not_an_hour_long(self):
        V = [self.visit(f"v{n:02}", 50 * n, 50 * n + 60) for n in range(60)]
        self.assertTrue(all(len(s) <= 12 for s in self.together(V, [])))
        self.assertEqual(self.together([self.visit("long", 0, 3000), self.visit("in", 100, 200)], []), [["in", "long"]])  # one visit that long still has its scene

    def test_a_scene_is_given_whole_with_the_car_that_came_before(self):
        V = [self.visit(*v) for v in (("a", 10, 60, (20.5, 7.5)), ("b", 50, 90), ("c", 80, 100), ("z", -500, -490))]
        with open(os.path.join(self.out, "journal.jsonl"), "w") as f:
            f.writelines(json.dumps({**v, "tracks": []}) + "\n" for v in V)
        with open(os.path.join(self.out, "cars.jsonl"), "w") as f:
            f.write(json.dumps(self.run_of("in", 0, 7)) + "\n")
        g = copy.copy(G)
        g.set = {**G.set, "journal_visits": 1}
        got = watch.visits(g, self.out)
        self.assertEqual(([v["id"] for v in got["visits"]], got["more"]), (["c", "b", "a"], True))
        self.assertEqual({v["scene"] for v in got["visits"]}, {got["cars"][0]["scene"]})

    def test_what_was_read_again_takes_the_place_of_what_was_seen_live(self):
        visit = lambda id, camera, a, b: {"id": id, "legs": [{"kind": "seen", "camera": camera, "points": [[a, 0, 0], [b, 0, 0]]}]}
        live = [visit("found", "front", 10, 20), visit("missed", "back", 12, 18), visit("later", "front", 500, 510)]
        got = watch.told_again(live, [visit("again", "front", 8, 25)], G.set)
        self.assertEqual([v["id"] for v in got], ["again", "missed", "later"])
        self.assertEqual(watch.told_again(live, [], G.set), live)

    def test_cameras_on_a_wall_are_all_drawn_against_it(self):
        front = next(c for c in SITE["cameras"] if c["id"] == "front")
        x, y = G._eye(front)
        away = [(v - w) / math.dist((x, y), (front["x"], front["y"])) for v, w in zip((x, y), (front["x"], front["y"]))]
        def drawn(m):  # the camera put this far out of its wall: where the map draws it, and where it looks from
            s = copy.deepcopy(SITE)
            next(c for c in s["cameras"] if c["id"] == "front").update(x=front["x"] + m * away[0], y=front["y"] + m * away[1])
            g = Ground(s)
            c = next(c for c in watch.plan(g)["cameras"] if c["id"] == "front")
            return (c["x"], c["y"]), g._eye(next(c for c in s["cameras"] if c["id"] == "front"))
        (on, _), (out, eye), (far, _) = drawn(0), drawn(.5), drawn(3)
        self.assertLess(math.dist(on, out), .05)  # in its wall or 0.5 m out of it: drawn at the same place
        self.assertGreater(math.dist(out, eye), .2)  # a drawing only: it looks from where it is
        self.assertLess(math.dist(far, (front["x"] + 3 * away[0], front["y"] + 3 * away[1])), .01)  # no wall close to it

    def test_a_scene_tells_which_cameras_saw_it_in_the_order_of_the_way(self):
        by = lambda camera, a, b: {"kind": "seen", "camera": camera, "points": [[a, 14, 5], [b, 14, 5]]}
        g = copy.copy(G)
        g.set = {**G.set, "clip_margin_seconds": 2, "clip_join_seconds": 10, "clip_seconds": 60}
        told = lambda *of: [(c["camera"], c["from"], c["to"]) for c in watch.clips(g, of)]
        ada = {"legs": [by("front", 100.5, 110), {"kind": "estimated", "from": 110, "to": 115, "points": []}, by("back", 115, 120), by("front", 160, 165)]}
        self.assertEqual(told(ada), [("front", 98, 112), ("back", 113, 122), ("front", 158, 167)])
        self.assertEqual(told(ada, {"legs": [by("front", 112, 155)]}), [("front", 98, 158), ("back", 113, 122), ("front", 158, 167)])  # two people, one recording: cut when too long
        self.assertEqual(told({"legs": [by("gone", 1, 2)]}), [])  # a camera the site no longer has
        (car,) = {c for c in ("front", "back") if c in G.seen.get(G.at(15, 4), ())}
        self.assertEqual({c for c, *_ in told(self.run_of("in", 200, 207))}, {car, *G.seen.get(G.at(20.5, 6), ())})  # no camera is noted for a car: those that see its way
        with open(os.path.join(self.out, "journal.jsonl"), "w") as f:
            f.write(json.dumps({**self.visit("a", 10, 20), "tracks": []}) + "\n")
        self.assertEqual(watch.visits(g, self.out)["clips"], {"a": [{"camera": "front", "from": 8, "to": 22}]})

    def test_a_past_visit_long_to_draw_does_not_hold_the_answer(self):
        """Home Assistant gives up after 10 s, and one visit can take longer to draw for the first time."""
        with open(os.path.join(self.out, "journal.jsonl"), "w") as f:
            for t in (300, 200):
                f.write(json.dumps({"id": str(t), "name": None, "start": t, "end": t + 3, "legs": [], "doors": []}) + "\n")
        g, drawn, asked = copy.copy(G), threading.Event(), []
        g.set = {**G.set, "journal_seconds": .05}
        self.addCleanup(drawn.set)

        def slow(*_):
            asked.append(1)
            drawn.wait(5)
            return []
        with mock.patch.object(watch, "_trail", slow):
            for _ in range(3):  # nothing in time: the page asks again, and the drawing goes on meanwhile, once
                self.assertEqual(watch.visits(g, self.out), {"visits": [], "more": True, "cars": [], "more_cars": False, "clips": {}})
            self.assertEqual(len(asked), 1)
            drawn.set()
            g.set = {**G.set, "journal_seconds": 5}
            got = watch.visits(g, self.out)
            self.assertEqual(([v["id"] for v in got["visits"]], got["more"]), (["300", "200"], False))

    def test_a_roof_is_told_to_the_map_and_changes_nothing_else(self):
        site, rect = copy.deepcopy(G.site), {"form": "rectangle", "x": 15, "y": 11, "length_m": 2, "width_m": 1, "angle_deg": 0}
        house = next(e for e in site["elements"] if e["does"] == "enclosed")
        house["roof"] = {"form": "gable", "cover": "slate", "panels": [rect]}
        self.assertEqual(sitefile.errors(site), [])
        g = Ground(site)
        (told,) = [e["roof"] for e in watch.plan(g)["elements"] if "roof" in e]
        self.assertEqual((told["form"], len(told["over"]), len(told["panels"][0])), ("gable", 4, 4))
        self.assertEqual((bytes(g.c), g.seen.keys()), (bytes(G.c), G.seen.keys()))
        for bad in ({"form": "dome"}, {"form": "flat", "cover": "gold"}, {"form": "flat", "panels": [{"x": 1}]}, {"form": "lean", "angle_deg": "up"}, "flat", {"form": "flat", "more": 1}):
            house["roof"] = bad
            self.assertEqual(len(sitefile.errors(site)), 1, bad)

    def test_the_view_leaves_out_the_street_beyond_a_gate(self):
        site = copy.deepcopy(G.site)
        site["spaces"][0]["away"] = True  # the street
        whole, grounds = watch.plan(G)["view"], watch.plan(Ground(site))["view"]
        self.assertLess(whole[1], grounds[1])
        self.assertEqual(whole[3], grounds[3])
        beyond = lambda s: [e["name"] for e in watch.plan(s)["elements"] if e["beyond"]]
        self.assertEqual((beyond(G), beyond(Ground(site))), ([], [e["name"] for e in site["elements"] if e["id"] == "road"]))

    def test_the_live_map_serves_the_plan_and_the_people_and_nothing_else(self):
        watch.cycle(G, WALK, 10, self.out, set())
        srv = watch.server(G, self.out, "127.0.0.1", 0, ["map.example"])
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        get = lambda path: urllib.request.urlopen(f"http://127.0.0.1:{srv.server_port}{path}").read()
        self.assertIn(b"<svg", get("/"))
        drawn = json.loads(get("/api/plan"))
        self.assertEqual((drawn["width_m"], len(drawn["elements"]) > 3, [c["id"] for c in drawn["cameras"]]), (G.site["extent"]["width_m"], True, ["front", "back"]))
        self.assertFalse(any(e["home"] for e in drawn["elements"]))
        self.assertEqual(sum(e["home"] for e in watch.plan(H)["elements"]), 1)
        (p,) = json.loads(get("/api/live"))["people"]
        self.assertEqual((p["name"], [l["kind"] for l in p["trail"]][-3:]), ("Ada", ["seen", "estimated", "seen"]))
        seen, way, _ = p["trail"][-3:]  # with their times: the page moves the dot along them, between two looks
        self.assertEqual(({len(q) for q in seen["points"]}, seen["points"][0][0], seen["points"][-1][0], way["from"], way["to"]), ({3}, 0, 3, 3, 6.5))
        self.assertEqual(json.loads(get("/api/journal")), {"visits": [], "more": False, "cars": [], "more_cars": False, "clips": {}})
        self.assertEqual({e["name"] for e in drawn["elements"]}, {e["name"] for e in G.site["elements"] if e["look"] != "invisible"})
        # A page of another site reaches this one through a name that resolves here: only an address or a name given is answered.
        ask = lambda host: urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{srv.server_port}/api/live", headers={"Host": host})).status
        with self.assertRaises(urllib.error.HTTPError):
            ask("evil.example")
        self.assertEqual((ask("localhost:1"), ask("192.168.1.10:8380"), ask("[::1]:8380"), ask("map.example")), (200, 200, 200, 200))
        for path in ("/api/journal?before=x", "/api/site", "/../site.json", "/live.json"):
            with self.assertRaises(urllib.error.HTTPError):
                get(path)

    def test_frigate_is_only_asked_for_its_list_of_people(self):
        asked = []

        class Frigate(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                asked.append(self.path)
                body = json.dumps(WALK[1:] if "in_progress" in self.path else WALK).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Frigate)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        got = watch.fetch(f"http://127.0.0.1:{srv.server_port}/", 123)
        self.assertEqual(sorted(e["id"] for e in got), sorted(e["id"] for e in WALK))
        self.assertTrue(all(p.startswith("/api/events?label=person&after=123&") for p in asked), asked)

    def frigate(self, *messages):
        """A stand-in for Frigate: the size of its images, and what it sends to who listens, then it hangs up."""
        told = {}

        class Frigate(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.path == "/api/config":
                    body = json.dumps({"cameras": {"front": {"detect": {"width": 1280, "height": 720}}}}).encode()
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    return self.wfile.write(body)
                told["asked"] = self.path, self.headers["Upgrade"]
                self.wfile.write(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n\r\n\x89\x02hi")  # with a ping
                told["pong"] = self.rfile.read(8)
                for m in messages:
                    m = m if isinstance(m, bytes) else json.dumps(m).encode()
                    half = len(m) // 2  # in two pieces, as a server may
                    for first, piece in ((0x01, m[:half]), (0x80, m[half:])):
                        self.wfile.write(bytes([first, 126]) + len(piece).to_bytes(2, "big") + piece)
                self.close_connection = True

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Frigate)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return f"http://127.0.0.1:{srv.server_port}/", told

    def test_the_whole_boxes_frigate_tells_as_it_goes_are_kept_places_and_times_only(self):
        tell = lambda **o: {"topic": "events", "payload": json.dumps({"after": {"id": "a", "camera": "front", "label": "person", "frame_time": 7.5, "box": [320, 180, 640, 720], "thumbnail": "an image", **o}})}
        address, told = self.frigate(tell(), tell(id="car", label="car"), {"topic": "stats", "payload": "{}"}, tell(camera="unknown"), b"not json", tell(frame_time=8))
        boxes = {}
        with self.assertRaises(OSError):  # it hung up
            watch.hear(address, self.out, boxes)
        self.assertEqual(told["asked"], ("/ws", "websocket"))
        self.assertEqual((told["pong"][0], told["pong"][1]), (0x8A, 0x82))  # answered, masked as a client must
        self.assertEqual(boxes, {"a": [[[.25, .25, .25, .75], 7.5], [[.25, .25, .25, .75], 8]]})
        self.assertEqual(json.loads(self.read("boxes.jsonl").splitlines()[0]), {"id": "a", "time": 7.5, "box": [.25, .25, .25, .75]})
        self.assertEqual(watch.heard(self.out), boxes)  # after a restart, or to replay an export
        self.assertEqual(watch.heard(self.out, since=8), {"a": boxes["a"][1:]})
        self.assertEqual(watch.boxed([{"id": "a", "data": {"x": 1}}, {"id": "b"}], boxes), [{"id": "a", "data": {"x": 1, "boxes": boxes["a"]}}, {"id": "b"}])
        # The same line tells of the cars, when they are followed: nothing of them is written.
        address, _ = self.frigate(tell(id="c", label="car", false_positive=False), tell(id="ghost", label="car", false_positive=True), tell(id="p"))
        cars, written = watch.Feed(60), self.read("boxes.jsonl")
        with self.assertRaises(OSError):
            watch.hear(address, self.out, {}, cars)
        self.assertEqual(cars.now(8)["c"]["boxes"], [[7.5, .25, .25, .5, 1]])
        self.assertEqual(list(cars.now(8)), ["c"])
        self.assertNotIn('"c"', self.read("boxes.jsonl")[len(written):])
        watch.forget(self.out, 1, 86400 + 7.8)
        self.assertEqual(len(self.read("boxes.jsonl").splitlines()), 1)

    def test_the_watch_listens_while_it_looks(self):
        address, _ = self.frigate({"topic": "events", "payload": json.dumps({"after": {"id": "a", "camera": "front", "label": "person", "frame_time": time.time(), "box": [320, 180, 640, 720]}})})
        g, asked, looks = Ground({**SITE, "settings": {"listen_again_seconds": 3600, "poll_seconds": .05}}), watch.fetch, []

        def fetch(*_):  # Frigate's list, until a look has the box; then the watch is stopped
            if len(looks) > 100 or any("boxes" in (e.get("data") or {}) for e in looks[-1:]):
                raise SystemExit
            return [{"id": "a", "camera": "front", "data": {}}]
        boxed = watch.boxed
        self.addCleanup(setattr, watch, "boxed", boxed)
        self.addCleanup(setattr, watch, "fetch", asked)
        watch.fetch, watch.boxed = fetch, lambda events, boxes: looks.extend(boxed(events, boxes)) or looks[-1:]
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
            watch.run(g, address, self.out)
        self.assertEqual([b[0] for b in looks[-1]["data"].get("boxes", [])], [[.25, .25, .25, .75]])

    def test_an_export_is_rehearsed_with_the_boxes_known_by_then(self):
        seen, run = [], watch.engine.run
        self.addCleanup(setattr, watch.engine, "run", run)
        watch.engine.run = lambda g, events, *more: seen.append([b[1] for e in events for b in e["data"]["boxes"]]) or run(g, events, *more)
        watch.rehearse(G, watch.boxed([event("front", [(0, 14, 5), (3, 15, 7.3)], id="a")], {"a": [[[.4, .1, .1, .5], 0], [[.4, .1, .1, .5], 3]]}), self.out)
        self.assertEqual((seen[0], seen[-1]), ([0], [0, 3]))

    def test_how_people_look_is_asked_of_those_followed_now(self):
        class Coats:
            followed = ()

            def follow(self, events, skip):
                self.followed = {e["id"] for e in events}
                return events

            def __call__(self, a, b):
                assert {a, b} <= self.followed
                return float(a[0] != b[0])
        two = [event("front", [(t + i, x + .9 * i, y) for i in range(n)], id=id) for id, t, x, y, n in
               (("a1", 0, 14, 5.4, 5), ("b1", .1, 14, 6.3, 5), ("a2", 12, 19.5, 5.5, 4), ("b2", 12.1, 19.5, 6.2, 4))]
        since = lambda look: sorted(round(p["since"]) for p in watch.cycle(G, two, 20, self.out, set(), look=look)[0])
        self.assertEqual((since(None), since(Coats())), ([12, 12], [0, 0]))  # cut, then followed from the start


if __name__ == "__main__":
    unittest.main()
