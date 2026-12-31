import math
import copy
import unittest

from footprint_map import cars as carlib
from footprint_map import engine
from footprint_map import site as sitefile
from footprint_map.camera import Camera
from footprint_map.ground import Ground

# The invented site, its cameras turned to see the front door and the back door.
SITE = sitefile.load("examples/site.json")
SITE["cameras"][0]["yaw_deg"], SITE["cameras"][1]["yaw_deg"] = 70, 240
G = Ground(SITE)
CAM = {c["id"]: Camera(c) for c in SITE["cameras"]}


def event(camera, walk, name=None, id=None):
    """A Frigate tracked object, as its API gives it: the feet of the person, 0 to 1 in the image, and the time."""
    c = CAM[camera]
    path = [[[u / c.W, v / c.H], t] for t, x, y in walk for u, v in [c.project(x, y)]]
    return {"id": id or f"{camera}-{walk[0][0]}", "camera": camera, "label": "person", "sub_label": name, "start_time": walk[0][0], "end_time": walk[-1][0] + 5, "data": {"path_data": path}}


# The same site, its house marked as a home: who goes in is no longer followed.
HOME = copy.deepcopy(SITE)
next(e for e in HOME["elements"] if e["id"] == "house")["home"] = True
H = Ground(HOME)


def run(*events):
    return engine.run(G, list(events))


class EngineTest(unittest.TestCase):
    def test_someone_who_stands_still_is_there_as_long_as_frigate_sees_them(self):
        """Frigate adds to the path of a person only when they move: its boxes tell the rest of the time."""
        e = event("front", [(10, 13, 5), (11, 13.6, 5)])
        box = lambda t: [[.4, .2, .1, .4], t]
        e["data"]["boxes"] = [box(4), box(10), box(11), box(40)]
        (v,) = run(e)["visits"]
        self.assertEqual((v["start"], v["end"]), (4, 40))
        seen = v["legs"][0]["points"]
        self.assertEqual([p[0] for p in seen], [4, 10, 11, 40])
        self.assertEqual((seen[0][1:], seen[-1][1:]), (seen[1][1:], seen[2][1:]))  # where they stood
        self.assertEqual((v["legs"][0]["from"], v["legs"][0]["to"]), (4, 40))

    def test_the_door_gone_in_by_is_told_at_the_end_of_the_stay(self):
        walk = [(10, 14, 5), (11, 13, 4.6), (12, 12, 4.4)]
        e = event("front", walk)
        (short,) = engine.run(H, [e])["visits"]
        e = copy.deepcopy(e)
        e["data"]["boxes"] = [[[.4, .2, .1, .4], 30]]
        (long,) = engine.run(H, [e])["visits"]
        strip = lambda v: [{k: x for k, x in d.items() if k != "time"} for d in v["doors"]]
        self.assertTrue(short["doors"])
        self.assertEqual(strip(long), strip(short))
        self.assertEqual([d["time"] for d in long["doors"] if d["direction"] == "in"], [30] * sum(d["direction"] == "in" for d in short["doors"]))

    def test_a_stay_is_not_told_after_a_last_sighting_that_was_left_out(self):
        """Last seen where nobody is followed: what Frigate saw of them since says nothing of the grounds."""
        e = event("front", [(10, 13, 5), (11, 13.6, 5)])
        e["data"]["path_data"].append([[.5, .001], 12])  # above the horizon: no place
        e["data"]["path_data"][-1][1] = 30
        e["data"]["boxes"] = [[[.4, .2, .1, .4], t] for t in (25, 40)]
        (v,) = run(e)["visits"]
        self.assertEqual(v["end"], 25)  # they stood there until they moved

    def test_feet_behind_a_thing_of_the_plan_or_under_the_image_are_not_used(self):
        s = copy.deepcopy(SITE)
        s["elements"].append({"id": "crate", "name": "Crate", "does": "closed", "look": "wood", "fix": {"see_through": True}, "shape": {"form": "rectangle", "x": 14.6, "y": 5.6, "length_m": 1.2, "width_m": .6, "angle_deg": 100}})
        g = Ground(s)
        ex, ey = g._eye(s["cameras"][0])
        d = math.hypot(14.6 - ex, 5.6 - ey)
        behind = (14.6 + (14.6 - ex) / d * .9, 5.6 + (5.6 - ey) / d * .9)
        # From the first sighting on, with no leap to tell: the plan says the feet cannot be seen there.
        (track,) = engine.tracks([event("front", [(0, *behind), (.5, *behind), (1, 13.6, 5), (1.5, 13.6, 4.6)])], g)
        self.assertEqual([p[0] for p in track["points"]], [1, 1.5])
        low = event("front", [(0, 14, 5), (.5, 14.3, 5.2)])
        low["data"]["path_data"][0][0][1] = 1.0  # the box touches the bottom of the image: the feet are below it,
        (cut,) = engine.tracks([low], G)         # somewhere between the camera and the lowest ground it sees
        cam = SITE["cameras"][0]
        lowest = CAM["front"].ground(low["data"]["path_data"][0][0][0] * 1280, 720)
        self.assertEqual([p[0] for p in cut["points"]], [0, .5])
        self.assertAlmostEqual(math.dist(cut["points"][0][1:], (cam["x"], cam["y"])), lowest[2] / 2, delta=.3)

    def test_feet_hidden_by_a_fence_do_not_put_someone_in_the_street_beyond_it(self):
        """Head and chest above the fence of the street: the bottom of their box is on it, and the ground seen there is the street."""
        s = copy.deepcopy(SITE)
        next(p for p in s["spaces"] if p["id"] == "street")["away"] = True
        s["cameras"][0].update(yaw_deg=20, pitch_deg=12)
        s["elements"].append({"id": "low", "name": "Low fence", "does": "line", "look": "wood", "height_m": 1.5, "shape": {"form": "points", "points": [[13.2, 6], [15.2, 6]]}})
        g, cam = Ground(s), Camera(s["cameras"][0])
        x, y = 14.0, 5.0  # in the garden, a metre behind that fence
        k = (cam.y - 6) / (cam.y - y)
        u, bottom = cam.project(cam.x + (x - cam.x) * k, 6, 1.5)  # where the fence cuts them
        top = cam.project(x, y, g.set["person_height_m"])[1]
        beyond = cam.ground(u, bottom)
        self.assertEqual(g.zone.get(g.at(*beyond[:2])), "street")
        e = {"id": "a", "camera": "front", "label": "person", "start_time": 0, "end_time": 9, "data": {
            "path_data": [[[u / cam.W, bottom / cam.H], t] for t in (0, .4)], "boxes": [[[u / cam.W - .02, top / cam.H, .04, (bottom - top) / cam.H], 0]]}}
        (track,) = engine.tracks([e], g)
        self.assertIsNone(track["left"])
        for p in track["points"]:
            self.assertLess(math.dist(p[1:], (x, y)), .8)
            self.assertIn(p[0], track["rough"])  # guessed: it does not choose a door by itself
        # Their feet seen nowhere: a place whose head no box tells is kept, as it is without the fence.
        v = cam.project(14.2, 5.4)
        self.assertTrue(g.hides(s["cameras"][0], 14.2, 5.4))
        later = {**e, "data": {**e["data"], "path_data": e["data"]["path_data"] + [[[v[0] / cam.W, v[1] / cam.H], 6]]}}
        self.assertEqual([p[0] for p in engine.tracks([later], g)[0]["points"]], [0, .4, 6])
        # Seen as far as the street by their head too: they are in the street, and nobody is followed there.
        far = cam.ground(u, bottom)
        e["data"]["boxes"] = [[[u / cam.W - .02, cam.project(*far[:2], g.set["person_height_m"])[1] / cam.H, .04, .1], 0]]
        self.assertEqual(engine.tracks([e], g), [])
        del e["data"]["boxes"]  # no whole box: nothing tells, as before
        self.assertEqual(engine.tracks([e], g), [])

    def cut(self, tall=1.65, far=1.8, late=0, **box):
        """Someone so close to the front camera that their feet are under its image, and how far from it they are placed."""
        cam = CAM["front"]
        x, y = cam.x + far * cam.fwd[0] / math.hypot(*cam.fwd[:2]), cam.y + far * cam.fwd[1] / math.hypot(*cam.fwd[:2])
        u, top = cam.project(x, y, tall)
        e = event("front", [(0, 14, 5), (.5, 14.3, 5.2)])
        e["data"]["path_data"][0][0] = [u / 1280, 1.0]
        e["data"]["boxes"] = [[[u / 1280 - .1, box.get("top", top / 720), .2, 1 - box.get("top", top / 720)], late]]
        (track,) = engine.tracks([e], G)
        return math.dist(track["points"][0][1:], (cam.x, cam.y)), cam.ground(u, 720)[2]

    def test_feet_under_the_image_are_placed_by_the_head(self):
        for far in (1.4, 1.8):
            self.assertAlmostEqual(self.cut(far=far)[0], far, delta=.15)

    def test_someone_taller_is_placed_no_farther_than_the_lowest_ground_seen(self):
        # Farther, their feet would be in the image.
        placed, lowest = self.cut(tall=2, far=1.9)
        self.assertAlmostEqual(placed, lowest, delta=.15)

    def test_someone_crouching_is_placed_too_close_to_the_camera_never_beyond_where_they_are(self):
        self.assertLess(self.cut(tall=.9, far=2)[0], 2)

    def test_with_no_head_in_the_image_at_that_moment_feet_under_it_are_placed_halfway(self):
        for case in ({"top": 0}, {"late": G.set["head_seconds"] + .1}):
            placed, lowest = self.cut(**case)
            self.assertAlmostEqual(placed, lowest / 2, delta=.15)

    def test_the_head_says_where_they_are_not_which_door_they_took(self):
        # The doors are those of the line of sight, up to the lowest ground seen, with the head as without it.
        cam = CAM["front"]
        doors = lambda e: [(d["door"], d["direction"], d["towards"]) for v in engine.run(H, [e])["visits"] for d in v["doors"]]
        for u, likely in ((.1, []), (.5, ["front-door"]), (.7, ["front-door"])):
            e = event("front", [(0, 14, 5)])
            e["data"]["path_data"] = [[[u, 1.0], 0]]
            low = cam.ground(u * 1280, 720)
            top = cam.project(cam.x + (low[0] - cam.x) * .9, cam.y + (low[1] - cam.y) * .9, 1.65)[1] / 720
            without = doors(copy.deepcopy(e))
            e["data"]["boxes"] = [[[u - .05, top, .1, 1 - top], 0]]
            self.assertEqual(doors(e), without)
            self.assertEqual(without, [(d, way, False) for d in likely for way in ("out", "in")])

    def test_the_head_does_not_change_who_is_linked_to_whom(self):
        # Seen again 3.2 m from halfway, 2.6 m from where the head is: the links are those made without the head.
        cam, d = CAM["front"], math.hypot(*CAM["front"].fwd[:2])
        on = lambda far: (cam.x + far * cam.fwd[0] / d, cam.y + far * cam.fwd[1] / d)
        lost = event("front", [(0, *on(5)), (2, *on(3))], id="a")
        lost["data"]["path_data"].append([[.5, 1.0], 3])
        found = event("front", [(9, *on(4.3)), (10, *on(5.3))], id="b")
        told = lambda: [(k, v[0], v[1]) for k, v in engine.candidates(engine.tracks([copy.deepcopy(lost), found], G), G).items()]
        without = told()
        top = cam.project(*on(1.7), 1.65)[1] / 720
        lost["data"]["boxes"] = [[[.45, top, .1, 1 - top], 3]]
        self.assertAlmostEqual(math.dist(engine.tracks([lost], G)[0]["points"][-1][1:], (cam.x, cam.y)), 1.7, delta=.15)
        self.assertEqual(told(), without)
        self.assertEqual([k for _, _, k in without], ["link"])
        # What is estimated starts where they are shown, not beside it.
        (v,) = engine.run(G, [lost, found])["visits"]
        seen, way = v["legs"][:2]
        self.assertEqual(way["points"][0], seen["points"][-1][1:])

    def test_the_box_of_the_snapshot_tells_the_head_too(self):
        e = event("front", [(0, 14, 5), (.5, 14.3, 5.2)])
        cam = CAM["front"]
        d = math.hypot(*cam.fwd[:2])
        u, top = cam.project(cam.x + 1.8 * cam.fwd[0] / d, cam.y + 1.8 * cam.fwd[1] / d, 1.65)
        e["data"]["path_data"][0][0] = [u / 1280, 1.0]
        e["data"].update(box=[u / 1280 - .1, top / 720, .2, 1 - top / 720], snapshot_frame_time=.1)
        (track,) = engine.tracks([e], G)
        self.assertAlmostEqual(math.dist(track["points"][0][1:], (cam.x, cam.y)), 1.8, delta=.15)

    def test_someone_seen_whole_is_placed_by_the_feet_whatever_their_box(self):
        e = event("front", [(0, 14, 5), (.5, 14.3, 5.2)])
        plain = engine.tracks([copy.deepcopy(e)], G)[0]["points"]
        e["data"]["boxes"] = [[[.4, .3, .2, .3], 0]]  # a child, a hat: the head says another place
        self.assertEqual(engine.tracks([e], G)[0]["points"], plain)

    def test_feet_behind_a_parked_car_are_not_on_the_ground_seen_over_it(self):
        # Behind a car 4 to 6 m from the camera, they are seen from 1.15 m up: read as feet, that is as far again behind it.
        cam, d = CAM["front"], math.hypot(*CAM["front"].fwd[:2])
        on = lambda far: (cam.x + far * cam.fwd[0] / d, cam.y + far * cam.fwd[1] / d)
        car = dict(zip("xy", on(5)), axis_deg=70, start=0, end=None)
        e, top = event("front", [(0, *on(6.8)), (1, *on(6.8))]), cam.project(*on(6.8), 1.65)[1] / 720
        low = cam.project(*on(6.8), 1.15)[1] / 720
        e["data"]["path_data"] = [[[.5, low], 0], [[.5, low], 1]]
        e["data"]["boxes"] = [[[.45, top, .1, low - top], 0], [[.45, top, .1, low - top], 1]]
        place = lambda e, *parked: math.dist(engine.run(G, [copy.deepcopy(e)], (), parked)["visits"][0]["legs"][-1]["points"][-1][1:], (cam.x, cam.y))
        self.assertGreater(place(e), 9)
        self.assertAlmostEqual(place(e, car), 6.8, delta=.3)
        self.assertGreater(place(e, {**car, "end": -1}), 9)  # it had left
        # Sitting in it, the head is so low that it would be in front of the car: they are in it.
        low, top = cam.project(*on(5.2), 1.0)[1] / 720, cam.project(*on(5.2), 1.25)[1] / 720 + .05
        sits = {**e, "data": {"path_data": [[[.5, low], 0], [[.5, low], 1]], "boxes": [[[.45, top + .15, .1, low - top], t] for t in (0, 1)]}}
        self.assertAlmostEqual(place(sits, car), 5, delta=.5)
        # Bent over the boot, the head reads as in the back of the car: they are behind it.
        near, far = carlib.hidden(G, SITE["cameras"][0], (*on(9), 0), [car])
        top = cam.project(*on(far - .2), G.set["person_height_m"])[1] / 720
        bent = {**e, "data": {**e["data"], "boxes": [[[.45, top, .1, e["data"]["path_data"][0][0][1] - top], t] for t in (0, 1)]}}
        self.assertAlmostEqual(place(bent, car), far + G.set["person_radius_m"], delta=.3)
        # The head says where, not who nor which door: those are decided as without the car.
        told = lambda *parked: [(v["tracks"], v["doors"]) for v in engine.run(G, [copy.deepcopy(e)], (), parked)["visits"]]
        self.assertEqual(told(car), told())
        # Someone in front of it, or beside it, stays where their feet are, whatever their box.
        for far in (2.9, 3.6):
            front = event("front", [(0, *on(far)), (1, *on(far))])
            front["data"]["boxes"] = [[[.45, .1, .1, .5], 1]]
            self.assertEqual(place(front, car), place(front))

    def test_the_known_points_of_a_camera_take_its_error_off_the_people_near_them(self):
        # A camera fitted a little wrong puts its own known points beside where they are: that error, known there,
        # is taken off a person seen near them.
        true = CAM["front"]
        spots = [(14, 5), (15, 6), (16, 5), (15, 4.5), (17, 6), (13.5, 6.5)]
        s = copy.deepcopy(SITE)
        s["cameras"][0].update(pitch_deg=s["cameras"][0]["pitch_deg"] + 4, points=[{"image": list(true.project(x, y)), "ground": [x, y]} for x, y in spots])
        g = Ground(s)
        walk = [(i / 2, 14.2 + .3 * i, 5.4) for i in range(6)]  # seen by the true camera, read by the one fitted wrong
        (corrected,) = engine.tracks([event("front", walk)], g)
        s["cameras"][0]["points"] = []
        (raw,) = engine.tracks([event("front", walk)], Ground(s))
        off = lambda t: max(((x - X) ** 2 + (y - Y) ** 2) ** .5 for (_, x, y), (_, X, Y) in zip(t["points"], walk))
        self.assertGreater(off(raw), .4)
        self.assertLess(off(corrected), .2)

    def test_feet_hidden_by_something_are_not_taken_for_a_leap_away(self):
        # Behind a parked car the bottom of the box sits on the car: the person seems to leap metres away along the
        # line of sight, then back. Nobody runs that fast: those places are left out.
        ex, ey = G._eye(SITE["cameras"][0])
        true = [(i / 2, 13.9 + .35 * i, 6) for i in range(9)]  # a sighting every half second, as Frigate gives them
        def away(x, y, m=5):
            d = ((x - ex) ** 2 + (y - ey) ** 2) ** .5
            return x + (x - ex) / d * m, y + (y - ey) / d * m
        seen = [(t, *(away(x, y) if 1.5 <= t <= 2.5 else (x, y))) for t, x, y in true]
        (track,) = engine.tracks([event("front", seen)], G)
        self.assertEqual([p[0] for p in track["points"]], [0, .5, 1, 3, 3.5, 4])
        for _, x, y in track["points"]:
            self.assertAlmostEqual(y, 6, delta=.2)
        # hidden from the first point on, then seen: the leap back says what came before was hidden
        (late,) = engine.tracks([event("front", [(t, *(away(x, y) if t < 1.5 else (x, y))) for t, x, y in true])], G)
        self.assertEqual([p[0] for p in late["points"]], [1.5, 2, 2.5, 3, 3.5, 4])
        # a real walk away from the camera is kept whole
        (walk,) = engine.tracks([event("front", [(i / 2, 13.5 + .3 * i, 6 - .5 * i) for i in range(6)])], G)
        self.assertEqual(len(walk["points"]), 6)

    def test_feet_in_the_image_become_a_place_on_the_plan(self):
        (t,) = engine.tracks([event("front", [(0, 14, 5), (2, 15, 6)])], G)
        self.assertEqual(t["camera"], "front")
        for (_, x, y), (X, Y) in zip(t["points"], ((14, 5), (15, 6))):
            self.assertAlmostEqual(x, X, delta=.15)
            self.assertAlmostEqual(y, Y, delta=.15)

    def test_who_goes_in_a_home_is_no_longer_followed(self):
        through = [event("front", [(0, 14, 5), (3, 15, 7.3)]), event("back", [(6.5, 13, 15), (9, 15, 17.5)])]
        self.assertEqual(len(engine.run(G, through)["visits"]), 1)  # an ordinary building: in by a door, out by another
        self.assertEqual(len(engine.run(H, through)["visits"]), 2)
        self.assertEqual(sitefile.errors(HOME), [])
        self.assertTrue(sitefile.errors({**HOME, "elements": [{**e, "home": True} for e in HOME["elements"]]}))  # only an enclosed space

    def test_lost_at_the_door_of_a_home_and_seen_again_is_the_same_person_only_at_a_walking_pace(self):
        at_door = [(0, 14, 5), (3, 15, 7.3)]
        on = lambda t: event("front", [(t, 21, 5.5), (t + 2, 23, 5.5)])  # 6 m from the door
        self.assertEqual(len(engine.run(H, [event("front", at_door), on(8)])["visits"]), 1)   # walked on past the door
        self.assertEqual(len(engine.run(H, [event("front", at_door), on(60)])["visits"]), 2)  # went in; someone else, or out again
        self.assertEqual(len(engine.run(G, [event("front", at_door), on(60)])["visits"]), 1)

    def test_busy_next_to_the_door_of_a_home_is_not_gone_in(self):
        busy = [(0, 16.5, 7.2), (2, 16.6, 7.1), (4, 16.5, 7.2)]  # 1.6 m from the door, never walking to it
        on = event("front", [(24, 20.5, 6.5), (26, 21.5, 6.5)])  # 4 m away, 20 s later: no slow walk takes that long
        self.assertEqual(len(engine.run(H, [event("front", busy), on])["visits"]), 1)
        to_door = [(0, 18.5, 6.2), (2, 17.3, 6.9), (4, 16.5, 7.2)]  # the same last place, reached walking to the door
        self.assertEqual(len(engine.run(H, [event("front", to_door), on])["visits"]), 2)

    def test_lost_among_what_is_parked_they_left_with_it(self):
        s = copy.deepcopy(SITE)
        s["elements"].append({"id": "cars", "name": "Cars", "does": "movable", "look": "gravel", "shape": {"form": "rectangle", "x": 20.5, "y": 6, "length_m": 4, "width_m": 2.4, "angle_deg": 0}})
        g = Ground(s)
        r = engine.run(g, [event("front", [(0, 15.2, 7), (2, 17.5, 6.6), (4, 19.6, 6.2)])])
        (v,) = r["visits"]
        self.assertEqual([(d["door"], d["direction"], d.get("vehicle")) for d in v["doors"]], [("front-door", "out", None), ("cars", "in", True)])
        self.assertIn("left by Cars", engine.journal(r["visits"], g)[0])

    def test_who_was_lost_beside_a_car_that_left_is_not_the_one_found_after(self):
        walks = [event("front", [(0, 15.2, 7), (2, 17.5, 6.9), (4, 19.6, 7.3)]), event("front", [(60, 17.5, 6.9), (62, 15.2, 7)])]
        car = {"x": 20.5, "y": 6, "axis_deg": 0, "start": -600, "end": 40}
        visits = lambda *parked: len(engine.run(G, copy.deepcopy(walks), (), parked)["visits"])
        self.assertEqual(visits({**car, "gone": 50}), 2)
        self.assertEqual(visits({**car, "gone": 65}), 1)  # found before the car was out: they stood behind it
        self.assertEqual(visits(car), 1)  # it only moved on the site
        self.assertEqual(visits({**car, "x": 26, "gone": 50}), 1)  # another car
        # Seen over the car, their feet are read metres behind it: their head tells that they are beside it.
        lost, found = {"points": [[4, 20.5, 1]], "heads": {4: (20.5, 4)}}, {"points": [[60, 17.5, 6.9]]}
        self.assertTrue(engine._drove_off(G, lost, found, [{**car, "gone": 50}]))
        self.assertFalse(engine._drove_off(G, {**lost, "heads": {}}, found, [{**car, "gone": 50}]))

    def test_the_cars_that_stood_there_tell_who_came_or_left_with_them(self):
        s = copy.deepcopy(SITE)
        s["elements"].append({"id": "cars", "name": "Cars", "does": "movable", "look": "gravel", "shape": {"form": "rectangle", "x": 18, "y": 5.5, "length_m": 1, "width_m": 1, "angle_deg": 0}})
        g = Ground(s)
        car = {"x": 18, "y": 5.5, "axis_deg": 0, "start": -600, "end": None}
        told = lambda way, walk, *parked: [d["door"] for d in engine.run(g, [event("front", walk)], (), parked or None)["visits"][0]["doors"] if d["direction"] == way]
        out, back = [(0, 15.6, 6.4), (2, 14.6, 5), (4, 13.6, 4)], [(0, 13.6, 4), (2, 14.6, 5), (4, 15.6, 6.4)]
        # Next to the front door and to a car: the door, unless the car had just stopped, or left just after.
        self.assertEqual(told("out", out, car), ["front-door"])
        self.assertEqual(told("out", out, {**car, "start": -6}), ["cars"])
        self.assertEqual(told("in", back, car), ["front-door"])
        self.assertEqual(told("in", back, {**car, "end": 12}), ["cars"])
        self.assertEqual(told("in", back, {**car, "end": 100}), ["front-door"])
        # No door in reach, beside a car that sticks out of the area drawn for them: the same, one that stays there tells nothing.
        beside = [(0, 20.6, 5.6), (2, 20.6, 4.4), (4, 20.6, 3.2)]
        self.assertEqual(told("out", beside, car), [])
        self.assertEqual(told("out", beside, {**car, "start": -6}), ["cars"])
        # In that area: when cars are followed, one of them must have moved a little before.
        among = [(0, 18, 5.5), (2, 18, 4.4), (4, 18, 3.2)]
        self.assertEqual(told("out", among), ["cars"])
        self.assertEqual(told("out", among, car), [])
        self.assertEqual(told("out", among, {**car, "start": -60}), ["cars"])

    def test_walking_to_a_door_under_the_camera_the_feet_cut_at_the_end(self):
        # The door of the home is nearly under the camera: the last sightings have the feet below the image, and are
        # all placed at the same rough spot. The walk is told by the sightings before, whose feet were seen.
        walk = event("front", [(0, 17.5, 5.5), (1, 16.7, 6.3), (2, 16.0, 7.0), (2.6, 15.6, 7.3), (3.2, 15.3, 7.6)])
        for sighting in walk["data"]["path_data"][-2:]:
            sighting[0][:] = [.78, 1.0]
        (v,) = engine.run(H, [walk])["visits"]
        self.assertEqual([(d["door"], d["direction"], d["towards"]) for d in v["doors"][-1:]], [("front-door", "in", True)])
        # Standing on the doorstep, however they came: within what is opened on each side of the door.
        (v,) = engine.run(H, [event("front", [(0, 15.2, 7.6), (2, 15.2, 7.7)])])["visits"]
        self.assertTrue(v["doors"][-1]["towards"])
        # Lost in front of a door, whatever their walk: gone in (the owner's rule).
        (v,) = engine.run(H, [event("front", [(0, 14.2, 6.9), (2, 15.9, 7.1)])])["visits"]  # walking past, 1.3 m from it
        self.assertEqual([(d["door"], d["towards"]) for d in v["doors"][-1:]], [("front-door", True)])
        # Cut in two by Frigate on the way: the walk of the first piece still tells where the second was going.
        first, then = event("front", [(0, 17.5, 5.5), (1, 16.7, 6.3), (2, 16.0, 7.0)], id="a"), event("front", [(2.5, 15.9, 6.9)], id="b")
        (v,) = engine.run(H, [first, then])["visits"]
        self.assertEqual([(d["door"], d["towards"]) for d in v["doors"][-1:]], [("front-door", True)])

    def test_seen_beyond_a_gate_in_a_space_marked_away_they_left_by_it(self):
        s = copy.deepcopy(SITE)
        next(p for p in s["spaces"] if p["id"] == "street")["away"] = True
        g = Ground(s)
        # Walking up to the gate, 3.5 m short of it, then seen twice in the street: no walk needs telling, they are out.
        (v,) = engine.run(g, [event("front", [(0, 15.2, 7.4), (1, 15.2, 7.0), (4, 15.1, 3.2), (5, 15.1, 2.6)])])["visits"]
        self.assertEqual([(d["door"], d["direction"], d["home"], d["towards"]) for d in v["doors"][-1:]], [("gate", "in", True, True)])
        self.assertEqual(max(p[2] for p in v["legs"][-1]["points"]) > 4, True)  # and nobody is followed in the street
        (v,) = engine.run(G, [event("front", [(0, 15.2, 7.4), (1, 15.2, 7.0), (4, 15.1, 3.2), (5, 15.1, 2.6)])])["visits"]
        self.assertGreater(len(v["legs"][-1]["points"]), 2)  # an ordinary street: followed there as anywhere
        # Coming in from the street is not leaving by the gate.
        (v,) = engine.run(g, [event("front", [(0, 15.1, 2.6), (1, 15.1, 3.2), (4, 15.2, 6.4), (5, 15.2, 7.0)])])["visits"]
        self.assertFalse([d for d in v["doors"] if d["direction"] == "in" and d["door"] == "gate"])

    def test_a_place_guessed_does_not_choose_a_door_by_itself(self):
        # Feet under the image: the person is somewhere on that line of sight. A door the line passes through is the
        # door, and they went through it; a door beside the line is not.
        through = engine._door(H, [[0, 15, 6.5]], "in", rough={0: (15, 6.5)}, eye=(15, 5.2, 2.5))
        self.assertEqual([(d["door"], d["towards"]) for d in through], [("front-door", True)])
        beside = engine._door(H, [[0, 16.4, 7.2]], "in", rough={0: (16.4, 7.2)}, eye=(16.4, 6.8, 2.5))  # the line passes 1.4 m beside the door:
        self.assertEqual([(d["door"], d["towards"]) for d in beside], [("front-door", False)])  # the likely door, not gone through for sure
        gate = engine._door(G, [[0, 15, 3.2]], "in", rough={0: (15, 3.2)}, eye=(15, .5, 2.5))  # two doors within reach of the line: the one it passes through
        self.assertEqual([(d["door"], d["towards"]) for d in gate], [("gate", True)])
        self.assertEqual([d["door"] for d in engine._door(H, [[0, 16.2, 6.5]], "in")], ["front-door"])  # seen for sure there: next to that door

    def test_a_door_they_walk_away_from_is_not_the_one_they_went_in_by(self):
        end = lambda walk: [d["door"] for d in engine.run(G, [event("front", walk)])["visits"][0]["doors"] if d["direction"] == "in"]
        self.assertEqual(end([(0, 16.0, 7.2), (1, 16.8, 7.0), (2, 17.6, 6.8)]), [])  # 2.9 m from the front door, walking away from it
        self.assertEqual(end([(0, 19.2, 6.4), (1, 18.4, 6.6), (2, 17.6, 6.8)]), ["front-door"])  # the same place, walking to it
        self.assertEqual(end([(0, 17.6, 6.8), (.4, 17.6, 6.8)]), ["front-door"])  # no walk to tell: the door in reach
        begin = lambda walk: [d["door"] for d in engine.run(G, [event("front", walk)])["visits"][0]["doors"] if d["direction"] == "out"]
        self.assertEqual(begin([(0, 17.6, 6.8), (1, 18.4, 6.6), (2, 19.2, 6.4)]), ["front-door"])
        self.assertEqual(begin([(0, 17.6, 6.8), (1, 16.8, 7.0), (2, 16.0, 7.2)]), [])  # first seen walking to it: they came from elsewhere

    def test_a_way_out_hidden_by_a_fence_is_told_apart_from_the_door_close_by(self):
        """A fence lower than people hides the way to a side gate: they are lost, and found, beside the front door."""
        s = copy.deepcopy(HOME)
        next(p for p in s["spaces"] if p["id"] == "street")["away"] = True
        next(o for o in s["openings"] if o["id"] == "gate")["x"] = 4
        s["openings"].append({"id": "side-gate", "name": "Side gate", "x": 21, "y": 4, "width_m": 1})
        fence = {"id": "low", "name": "Low fence", "does": "line", "look": "wood", "height_m": 1.5, "shape": {"form": "points", "points": [[16.6, 6.2], [23, 5.4]]}}
        s["elements"].append(fence)
        g = Ground(s)
        self.assertEqual(g.problems, [])
        told = lambda g, walk, way: [(d["door"], d["towards"]) for d in engine.run(g, [event("front", walk)])["visits"][0]["doors"] if d["direction"] == way]
        leaving = [(0, 15.4, 6.9), (.4, 16.0, 6.2), (.8, 16.6, 5.5)]  # tracked for less than a second
        back = lambda walk: [(1 - t, x, y) for t, x, y in reversed(walk)]
        self.assertEqual(told(g, leaving, "in"), [("side-gate", False)])  # likely, never sure: nobody was seen at it
        self.assertEqual(told(g, back(leaving), "out"), [("side-gate", False)])
        # Lost a while on the way, then seen once more: what they did meanwhile still tells.
        self.assertEqual(told(g, [(0, 15.4, 6.9), (9, 16.6, 5.5)], "in"), [("side-gate", False)])
        # The other way round: who really goes in by the door close by, or comes out of it, along the same way.
        self.assertEqual([d for d, _ in told(g, back(leaving), "in")], ["front-door"])
        self.assertEqual([d for d, _ in told(g, leaving, "out")], ["front-door"])
        # Standing there, nothing tells: the door in reach, as before.
        self.assertEqual([d for d, _ in told(g, [(0, 16.6, 5.8), (1, 16.6, 5.8)], "in")], ["front-door"])
        # With no fence they would have been seen going to the gate.
        s["elements"].remove(fence)
        self.assertNotIn("side-gate", [d for d, _ in told(Ground(s), leaving, "in")])

    def test_who_comes_out_of_a_home_is_not_the_one_lost_elsewhere(self):
        lost = event("front", [(0, 22, 5.5), (2, 23, 5.5)], id="a")  # lost in the garden, far from any door
        out = event("front", [(30, 15.2, 7.6), (31, 16.0, 6.9), (32, 16.8, 6.2)], id="b")  # half a minute later, someone walks out of the home
        self.assertEqual(len(engine.run(H, [lost, out])["visits"]), 2)  # 7 m in 28 s: no walk is that slow, they came out
        self.assertEqual(len(engine.run(G, [lost, out])["visits"]), 1)  # an ordinary building: as before
        soon = event("front", [(8, 15.2, 7.6), (9, 16.0, 6.9), (10, 16.8, 6.2)], id="b")  # there at a walking pace: the same person passing the door
        self.assertEqual(len(engine.run(H, [lost, soon])["visits"]), 1)
        away = event("front", [(30, 19, 5.0), (31, 19.8, 5.0), (32, 20.6, 5.0)], id="b")  # found away from any door: the same person
        self.assertEqual(len(engine.run(H, [lost, away])["visits"]), 1)

    def test_in_by_one_door_of_a_home_and_out_by_another_is_a_new_visit(self):
        gone = event("front", [(0, 14, 5), (3, 15, 7.3)], id="a")
        out = event("back", [(20, 13, 14.6), (21, 13, 15.6), (22, 13, 16.6)], id="b")  # time enough to have walked around the house
        self.assertEqual([len(engine.run(g, [gone, out])["visits"]) for g in (H, G)], [2, 1])

    def test_who_comes_out_along_the_wall_came_out_wherever_exactly_they_are_first_seen(self):
        # Out of the front door and briskly along the wall: a moment before the first sighting their walk is already on
        # the other side of the door, no closer to it. First seen just within `door_front_m` of it or just beyond.
        lost = event("front", [(0, 22, 5.5), (2, 23, 5.5)], id="a")
        for x in (16.0, 16.3):
            walk = [(30 + i, x + 1.6 * i, 6.9) for i in range(3)]
            self.assertEqual([(d["door"], d["towards"]) for d in engine._door(H, [list(p) for p in walk], "out")], [("front-door", True)], x)
            self.assertEqual(len(engine.run(H, [lost, event("front", walk, id="b")])["visits"]), 2, x)
        # Farther from the wall than `door_front_m` all along: only walking past it.
        past = [[30 + i, 16.3 + 1.6 * i, 6.0] for i in range(3)]
        self.assertFalse(any(d["towards"] for d in engine._door(H, past, "out")))

    def test_two_tracks_placed_at_once_at_two_places_are_two_people(self):
        # Two people reach a door together: two short tracks of one camera, seen at the same moments a metre apart.
        # Neither is the other going on, however short the time they share.
        one = event("front", [(0, 18.0, 5.4), (1, 17.2, 6.0), (2, 16.4, 6.6), (3, 15.7, 7.2)], id="a")
        other = event("front", [(2.2, 17.4, 5.6), (3.2, 16.6, 6.2), (4.2, 15.9, 6.8), (5.2, 15.4, 7.3)], id="b")
        r = engine.run(G, [one, other])
        self.assertEqual(sorted(len(v["tracks"]) for v in r["visits"]), [1, 1])
        # The same person given a second track at the very place of the first: one.
        again = event("front", [(2.2, 16.3, 6.7), (3.2, 15.7, 7.2), (4.2, 15.4, 7.5)], id="b")
        self.assertEqual(len(engine.run(G, [one, again])["visits"]), 1)
        # Not next to each other in the chain either: a third piece that was there while the first was is someone else.
        later = event("front", [(9, 15.4, 7.3), (10, 16.2, 6.6)], id="c")
        v = engine.run(G, [one, other, later])["visits"]
        self.assertFalse(any({"a", "b"} <= set(x["tracks"]) for x in v))

    def test_two_people_together_are_not_told_apart_by_guessing(self):
        # Two people walk side by side, are lost together, and two people are found together a little later: which
        # is which cannot be told from where they are. Better four pieces than two people swapped.
        a1 = event("front", [(i, 14 + .9 * i, 5.4) for i in range(5)], id="a1")
        b1 = event("front", [(i + .1, 14 + .9 * i, 6.3) for i in range(5)], id="b1")
        a2 = event("front", [(12 + i, 19.5 + .9 * i, 5.5) for i in range(4)], id="a2")
        b2 = event("front", [(12.1 + i, 19.5 + .9 * i, 6.2) for i in range(4)], id="b2")
        self.assertEqual(sorted(len(v["tracks"]) for v in engine.run(G, [a1, b1, a2, b2])["visits"]), [1, 1, 1, 1])
        # One person alone, lost and found: as before.
        self.assertEqual(sorted(len(v["tracks"]) for v in engine.run(G, [a1, a2])["visits"]), [2])

    def test_two_people_found_together_are_not_shared_out_by_chance(self):
        # Lost each on their own, by two cameras, then found together: when giving each the other's continuation costs
        # the same, a camera moved by a hair would swap them.
        line = lambda v: [(t, .1 * t, v) for t in range(5)]
        T = [{"camera": c, "path": p} for c, p in (("front", line(.1)), ("back", line(.1)), ("front", line(.2)), ("front", line(.5)))]
        left = lambda swapped: engine._told(T, {(0, 2): (32.3, "link", None), (0, 3): (33.1, "link", None), (1, 3): (31.7, "link", None), (1, 2): (swapped, "link", None)},
                                            {0: (2, "link", None), 1: (3, "link", None)}, G, {})
        self.assertEqual(left(30.9), {})
        self.assertEqual(sorted(left(35)), [0, 1])  # clearly dearer: they are told apart

    def test_a_door_round_a_glazed_corner_is_reached_over_ground_no_camera_sees_well(self):
        # A glazed porch whose door is on its far side: the camera sees the ground in front of that door through the
        # glass only, and loses people at the corner, farther from the door than door_reach_m.
        s = copy.deepcopy(SITE)
        s["elements"].append({"id": "porch", "name": "Porch", "does": "enclosed", "look": "building", "home": True, "fix": {"see_through": True},
                              "shape": {"form": "rectangle", "x": 21, "y": 6, "length_m": 2, "width_m": 2, "angle_deg": 0}})
        s["openings"].append({"id": "porch-door", "name": "Porch door", "x": 22, "y": 6, "width_m": .9})
        g = Ground(s)
        self.assertEqual(g.problems, [])
        for spot in ((22.4, 5.6), (22.3, 4.6)):  # seen through the porch, and through its very corner
            self.assertEqual((g.at(*spot) in g.seen, g.at(*spot) in g.clear), (True, False))
        self.assertTrue(g.at(19, 4.6) in g.clear)
        away = [d for d in g.lost((19.6, 4.6), 2) if d["id"] == "porch-door"][0]
        self.assertGreater(away["distance_m"], g.set["door_reach_m"])
        end = lambda g, walk: [d["door"] for d in engine.run(g, [event("front", walk)])["visits"][0]["doors"] if d["direction"] == "in"]
        self.assertEqual(end(g, [(0, 17.2, 5.6), (1, 18.4, 5.0), (2, 19.6, 4.6)]), ["porch-door"])
        # The same distance over ground the camera sees well: they would have been seen going there. No door.
        s["openings"][-1].update(x=20, y=6)  # the door on the near side, in plain view
        far = Ground(s)
        spot = next((x / 10, 5.2) for x in range(190, 140, -1) if 3.3 < next(d["distance_m"] for d in far.lost((x / 10, 5.2), 2) if d["id"] == "porch-door") < 4.5)
        self.assertNotIn("porch-door", end(far, [(0, spot[0], 6.4), (1, spot[0], 5.8), (2, *spot)]))

    def test_a_door_round_a_corner_does_not_hang_on_a_few_centimetres(self):
        # How much of the way is seen well moves by decimetres with the camera: just over the reach, the door is still
        # told far from the camera, where a place is that much in doubt. Close to it the limit stays.
        door = {"id": "front-door", "to": "house", "distance_m": 4.0, "door_m": 4.1, "hidden": True}
        g = copy.copy(H)
        for clear, far, near in ((2.9, True, True), (3.3, True, False), (4.5, False, False)):
            g._cache, g.lost = {}, lambda spot, seconds: [{**door, "clear_m": clear}]
            told = lambda d: bool(engine._door(g, [[0, 15, 5.2]], "in", eye=(15 - d, 5.2, 2.5)))
            self.assertEqual((told(11), told(2)), (far, near), clear)

    def test_a_walk_that_leads_just_within_reach_of_a_door_is_not_gone_through_it_for_sure(self):
        # The door is out of reach of the last place, and 2.9 m from where the walk leads: far from the camera, in doubt.
        g = copy.copy(H)
        g._cache = {}
        g.lost = lambda spot, seconds: [{"id": "front-door", "to": "house", "distance_m": 4.4 if spot == (15, 5.2) else 2.9, "door_m": 4.0, "clear_m": 2.9, "hidden": False}]
        for d, sure in ((11, False), (2, True)):
            self.assertEqual([(q["door"], q["towards"]) for q in engine._door(g, [[0, 13, 5.2], [2, 15, 5.2]], "in", eye=(15 - d, 5.2, 2.5))], [("front-door", sure)], d)

    def test_how_they_look_tells_who_is_who_only_where_places_do_not(self):
        a1 = event("front", [(i, 14 + .9 * i, 5.4) for i in range(5)], id="a1")  # two people side by side, lost then found together
        b1 = event("front", [(i + .1, 14 + .9 * i, 6.3) for i in range(5)], id="b1")
        a2 = event("front", [(12 + i, 19.5 + .9 * i, 5.5) for i in range(4)], id="a2")
        b2 = event("front", [(12.1 + i, 19.5 + .9 * i, 6.2) for i in range(4)], id="b2")
        E, asked = [a1, b1, a2, b2], []

        def pieces(coats, E=E):
            def look(a, b):
                asked.append((a, b))
                return None if None in (coats[a], coats[b]) else abs(coats[a] - coats[b])
            return sorted(sorted(v["tracks"]) for v in engine.run(G, E, look=look)["visits"])
        self.assertEqual(pieces({"a1": 0, "b1": .8, "a2": 0, "b2": .8}), [["a1", "a2"], ["b1", "b2"]])
        self.assertEqual(pieces({"a1": 0, "b1": .8, "a2": .8, "b2": 0}), [["a1", "b2"], ["a2", "b1"]])  # they changed sides meanwhile
        for unclear in ({"a1": 0, "b1": .1, "a2": 0, "b2": .1}, {"a1": 0, "b1": .8, "a2": 0, "b2": None}):  # dressed alike, or one not seen
            self.assertEqual(len(pieces(unclear)), 4, unclear)
        asked.clear()
        self.assertEqual(pieces({"a1": 0, "a2": 1}, [a1, a2]), [["a1", "a2"]])  # one person alone: how they look is not asked
        self.assertEqual(asked, [])

    def test_how_they_look_counts_less_from_one_camera_to_another(self):
        T = [{"id": "a", "camera": "front"}, {"id": "b", "camera": "front"}, {"id": "c", "camera": "front"}, {"id": "d", "camera": "yard"}]
        look = lambda a, b: {"b": .5, "c": .75, "d": .75}[b]
        self.assertEqual([engine._like(T, [(0, 1)], [(0, j)], G.set, look) for j in (2, 3)], [1, 0])

    def test_a_visit_cut_in_doubt_tells_no_door_where_it_is_cut(self):
        a1 = event("front", [(i, 11.6 + .9 * i, 5.4) for i in range(2, 5)], id="a1")  # two people side by side, lost near the front door
        b1 = event("front", [(i + .1, 11.6 + .9 * i, 6.3) for i in range(2, 5)], id="b1")
        a2 = event("front", [(9 + i, 17.4 + .9 * i, 5.5) for i in range(4)], id="a2")
        b2 = event("front", [(9.1 + i, 17.4 + .9 * i, 6.2) for i in range(4)], id="b2")
        V = {v["id"]: v for v in engine.run(G, [a1, b1, a2, b2])["visits"]}
        self.assertEqual(sorted(V), ["a1", "a2", "b1", "b2"])  # not told apart: cut
        for i in ("a1", "b1"):  # they went on, as one of the two found after: not by a door
            self.assertEqual([d for d in V[i]["doors"] if d["direction"] == "in"], [])
        for i in ("a2", "b2"):
            self.assertEqual([d for d in V[i]["doors"] if d["direction"] == "out"], [])
        # Unless they were seen right in front of a door: that one they did come out of, or go in by.
        T, at = [{"id": n, "camera": "front", "name": None, "points": P, "rough": {}, "heads": {}, "also": []} for n, P in (("a", [[0, 17.5, 5.5], [2, 15.3, 7.2]]), ("b", [[0, 20, 5.5], [2, 17.6, 6.8]]))], G
        told = {v["id"]: [d["door"] for d in v["doors"] if d["direction"] == "in"] for v in engine.visits(T, {}, at, {0: 1, 1: 0}, ({0, 1}, set()))}
        self.assertEqual(told, {"a": ["front-door"], "b": []})

    def test_who_left_by_the_street_is_not_followed_on(self):
        s = copy.deepcopy(SITE)
        next(p for p in s["spaces"] if p["id"] == "street")["away"] = True
        g = Ground(s)
        gone = event("front", [(0, 15.2, 7.0), (1, 15.2, 6.2), (4, 15.1, 3.2), (5, 15.1, 2.6)], id="a")  # out by the gate, seen in the street
        then = event("front", [(12, 15.3, 5.6), (13, 15.6, 6.4)], id="b")  # someone near the gate a little later
        self.assertEqual(len(engine.run(g, [gone, then])["visits"]), 2)
        self.assertEqual(len(engine.run(G, [gone, then])["visits"]), 1)  # an ordinary street: one may come back
        # A camera that sees no gate to that space cannot tell: a place it puts out there is a place put wrong.
        far = event("back", [(0, 13, 15), (1, 13.5, 15.5), (2, 14, 16)], id="c")
        far["data"]["path_data"].append([[.5, .02], 3])  # far off, near the horizon: somewhere beyond the grounds
        (v,) = engine.run(g, [far])["visits"]
        self.assertFalse([d for d in v["doors"] if d["door"] == "gate"])

    def test_two_people_walking_side_by_side_are_two(self):
        one = event("front", [(i, 14 + .9 * i, 5.5) for i in range(11)], id="a")
        other = event("front", [(i + .2, 14 + .9 * i, 6.4) for i in range(1, 10)], id="b")  # a metre beside, for eight seconds
        self.assertEqual(len(engine.run(G, [one, other])["visits"]), 2)
        twice = event("front", [(4.2, 17.8, 5.6), (5.2, 18.6, 5.6), (6.2, 19.5, 5.5)], id="b")  # the same person given a second track for two seconds
        self.assertEqual(len(engine.run(G, [one, twice])["visits"]), 1)

    def test_a_way_between_two_tracks_is_searched_once(self):
        g, walk = Ground(SITE), [event("front", [(0, 14, 5), (3, 15, 7.3)]), event("back", [(6.5, 13, 15), (9, 15, 17.5)])]
        first, asked, between = engine.run(g, walk), [], g.between
        g.between = lambda *a: asked.append(a) or between(*a)  # live, the same tracks are looked at again every few seconds
        lost = g.lost
        g.lost = lambda *a: asked.append(a) or lost(*a)  # nor are the doors around looked for again
        self.assertEqual(engine.run(g, walk), first)
        self.assertEqual(asked, [])

    def test_a_camera_can_have_another_name_in_frigate(self):
        s = copy.deepcopy(SITE)
        s["cameras"][0]["frigate"] = "garden"  # the name of a space of this site: it cannot be the camera's id
        self.assertEqual(sitefile.errors(s), [])
        e = {**event("front", [(0, 14, 5)]), "camera": "garden"}
        self.assertEqual([t["camera"] for t in engine.tracks([e], Ground(s))], ["front"])
        s["cameras"][0]["frigate"] = ""
        self.assertTrue(sitefile.errors(s))

    def test_a_place_in_a_wall_or_too_far_is_moved_or_left_out(self):
        (t,) = engine.tracks([event("front", [(0, 15, 8.05), (1, 29, 6.5)])], G)  # in the house wall; beyond the range of the camera
        self.assertEqual(len(t["points"]), 1)
        self.assertEqual(G.zone[G.at(*t["points"][0][1:])], "garden")
        marked = [event("front", [(0, 14, 5)], name="wrong"), {**event("front", [(0, 14, 5)]), "false_positive": True}]
        self.assertEqual(engine.tracks(marked, G, skip=["wrong"]), [])
        self.assertEqual(engine.tracks([{"id": "x", "camera": "nowhere", "label": "person", "data": {"path_data": [[[.5, .5], 0]]}}, {"id": "y", "camera": "front", "label": "person", "data": {}}], G), [])

    def test_pieces_of_one_camera_are_joined(self):
        r = run(event("front", [(0, 14, 5), (4, 15, 6)]), event("front", [(16, 15.5, 6.5), (20, 17, 6.5)]), event("front", [(200, 14, 5), (204, 15, 6)]))
        self.assertEqual([len(v["tracks"]) for v in r["visits"]], [2, 1])
        self.assertEqual([l["kind"] for l in r["visits"][0]["legs"]], ["seen", "seen"])

    def test_a_track_born_inside_another_one_at_the_same_place_is_the_same_person(self):
        r = run(event("front", [(0, 14, 5), (4, 15, 6), (8, 16, 6)]), event("front", [(3, 14.8, 5.9), (5, 15.2, 6.1)]))
        self.assertEqual(len(r["visits"]), 1)
        r = run(event("front", [(0, 14, 5), (4, 15, 6), (8, 16, 6)]), event("front", [(3, 19, 6.5), (5, 19.5, 6.5)]))
        self.assertEqual(len(r["visits"]), 2)  # somewhere else: someone else

    def test_from_one_camera_to_the_other_by_the_ground(self):
        r = run(event("front", [(0, 18.5, 5.5), (4, 19.5, 6.5)]), event("back", [(18, 14, 17), (20, 15, 17.5)]))
        (v,) = r["visits"]
        self.assertEqual([l["kind"] for l in v["legs"]], ["seen", "estimated", "seen"])
        way = v["legs"][1]
        self.assertEqual(way["passages"], [])
        self.assertGreater(max(x for x, _ in way["points"]), 20)  # round the open side of the house
        self.assertEqual(v["doors"], [])

    def test_two_cameras_seeing_one_person_at_once_make_one_visit(self):
        s = copy.deepcopy(SITE)
        s["cameras"].append({**s["cameras"][0], "id": "side", "name": "Side camera", "x": 22, "y": 4.2, "yaw_deg": 250})
        g = Ground(s)
        cam = Camera(s["cameras"][2])
        seen = lambda walk, id: {"id": id, "camera": "side", "label": "person", "data": {"path_data": [[[u / cam.W, v / cam.H], t] for t, x, y in walk for u, v in [cam.project(x, y)]]}}
        walk = [(t, 15 + t / 4, 6) for t in range(0, 21, 2)]
        r = engine.run(g, [event("front", walk, id="f"), seen([(8, 18, 7), (30, 20, 6.5)], "s"), seen([(4, 16.5, 6.5), (6, 17, 6.5)], "inside")])
        (v,) = r["visits"]
        self.assertEqual((v["tracks"], v["cameras"], [l["kind"] for l in v["legs"]]), (["f", "inside", "s"], ["front", "side"], ["seen", "seen"]))

    def test_too_fast_is_someone_else(self):
        r = run(event("front", [(0, 17, 6), (4, 19, 6.5)]), event("back", [(5, 15, 17), (7, 14, 17)]))
        self.assertEqual(len(r["visits"]), 2)

    def test_through_the_building_when_nothing_else_fits_the_time(self):
        r = run(event("front", [(0, 14, 5), (3, 15, 7.3)]), event("back", [(6.5, 13, 15), (9, 15, 17.5)]))
        (v,) = r["visits"]
        self.assertEqual([(d["door"], d["direction"]) for d in v["doors"]], [("gate", "out"), ("front-door", "in"), ("back-door", "out")])
        self.assertEqual(v["legs"][1]["passages"], ["front-door", "back-door"])

    def test_lost_at_a_door_went_in_and_found_at_a_door_came_out(self):
        r = run(event("front", [(0, 14, 5), (3, 15, 7.3)]), event("back", [(900, 13, 15), (903, 15, 17.5)], name="Ada"))
        self.assertEqual([[(d["door"], d["direction"], d["place"]) for d in v["doors"]] for v in r["visits"]],
                         [[("gate", "out", "street"), ("front-door", "in", "house")], [("back-door", "out", "house")]])
        self.assertEqual([v["name"] for v in r["visits"]], [None, "Ada"])
        r = run(event("front", [(0, 18.5, 5.5), (4, 20, 6)]))
        self.assertEqual(r["visits"][0]["doors"], [])

    def test_two_people_are_paired_together_not_one_after_the_other(self):
        # The first lost is closest to the second found; taking it would leave the other with a worse match.
        r = run(event("front", [(0, 14, 6), (4, 15, 6)], id="a1"), event("front", [(0.5, 18.5, 6), (4, 17.5, 6)], id="a2"),
                event("front", [(12, 16.4, 6), (14, 16.4, 5)], id="b2"), event("front", [(12.5, 13.2, 6.3), (14, 14, 5.2)], id="b1"))
        self.assertEqual(sorted(v["tracks"] for v in r["visits"]), [["a1", "b1"], ["a2", "b2"]])

    def test_best_overall_match(self):
        self.assertEqual(engine.assign([[1, 2, None], [1, 9, None], [None, None, None]]), {0: 1, 1: 0})
        self.assertEqual(engine.assign([[4, 1, 3], [2, 0, 5], [3, 2, 2]]), {0: 1, 1: 0, 2: 2})
        self.assertEqual(engine.assign([]), {})

    def test_the_circle_shrinks_when_seen_again_and_grows_when_not(self):
        s = engine.smooth([(0, 10, 10), (1, 10.4, 10), (2, 9.8, 10)], G.set)
        self.assertLess(s[-1][3], s[0][3])
        self.assertAlmostEqual(s[-1][1], 10, delta=.4)
        self.assertGreater(engine.radius(s[-1], 20, G.set), 3 * s[-1][3])
        # As a navigator does: place and pace are told together, so the dot is not left behind a walker.
        walk = engine.smooth([(i, 10 + 1.3 * i, 10) for i in range(8)], G.set)
        self.assertAlmostEqual(walk[-1][1], 10 + 1.3 * 7, delta=.2)
        self.assertAlmostEqual(walk[-1][4], 1.3, delta=.2)
        self.assertAlmostEqual(walk[-1][5], 0, delta=.1)

    def test_a_door_is_found_along_the_walk_since_a_camera_tells_of_a_person_late(self):
        # First seen 3.6 m from the front door, beyond its reach, walking straight away from it: came out by it.
        (v,) = run(event("front", [(0, 18.4, 6.8), (.5, 19.0, 6.6), (1, 19.6, 6.4)]))["visits"]
        self.assertEqual([(d["door"], d["direction"]) for d in v["doors"]], [("front-door", "out")])
        # The same way back: found far from any door, lost walking to that one.
        (v,) = run(event("front", [(0, 19.6, 6.4), (.5, 19.0, 6.6), (1, 18.4, 6.8)]))["visits"]
        self.assertEqual([(d["door"], d["direction"]) for d in v["doors"]], [("front-door", "in")])
        # Standing there, they came from nowhere known.
        (v,) = run(event("front", [(0, 18.4, 6.8), (1, 18.4, 6.8)]))["visits"]
        self.assertEqual(v["doors"], [])

    def test_feet_hidden_once_do_not_end_the_passage(self):
        s = G.set
        seen = lambda d: [t for t, _ in engine._feet_seen([(t, (0, 0, x)) for t, x in d], s["max_speed_m_s"], s["walk_speed_m_s"], 2 * s["sighting_noise_m"])]
        # One wild sighting that comes back in two small steps: no leap back ever closes it.
        d = [(0, 12), (.1, 12), (.2, 13.1), (.3, 12.55), (.4, 12.0)] + [(.5 + i * .5, 12 - i * .3) for i in range(1, 40)]
        self.assertGreater(len(seen(d)), 40)
        # Hidden while walking away: when the feet show again they are where a walk leads, with no leap back.
        d = [(0, 5), (.5, 5.5), (1, 8.6), (1.5, 9.0)] + [(2 + i * .5, 9.2 + i * .5) for i in range(20)]
        self.assertEqual(seen(d)[-1], 11.5)
        self.assertNotIn(1, seen(d))

    def test_a_leap_back_takes_away_only_what_a_walk_cannot_explain(self):
        s = G.set
        seen = lambda d: [t for t, _ in engine._feet_seen([(t, (0, 0, x)) for t, x in d], s["max_speed_m_s"], s["walk_speed_m_s"], 2 * s["sighting_noise_m"])]
        # A minute seen at 6 m, then the box of someone bending wobbles 2 m away and back in a blink: the minute stays.
        d = [(i, 6) for i in range(60)] + [(59.6, 8), (59.8, 6)]
        self.assertEqual(seen(sorted(d)), [*range(60), 59.8])
        # Found with the feet hidden, they show a second later: what a walk could not have led from goes.
        d = [(0, 9), (.3, 9.2), (.6, 9.1), (.9, 9), (1.2, 5), (2, 5.2)]
        self.assertEqual(seen(d), [1.2, 2])

    def test_the_walk_of_a_person_does_not_lead_through_a_wall_to_a_door(self):
        # Walking fast to the door of a home, lost 3.4 m from it: gone in there, not into the garden from inside.
        (v,) = engine.run(H, [event("front", [(0, 19.7, 4.7), (1, 18.2, 6.2)])])["visits"]
        self.assertEqual([(d["door"], d["place"], d["home"]) for d in v["doors"]], [("front-door", "house", True)])
        # Walking to a wall with no door, 5 m of ground from the back door: no door.
        self.assertEqual(engine._door(G, [[0, 6.65, 12.65], [1, 7.95, 12.65], [2, 9.25, 12.65]], "in"), [])

    def test_two_people_lost_at_the_same_place_are_not_given_the_same_answer(self):
        tr = lambda id, pts: {"id": id, "camera": "front", "name": None, "points": pts, "rough": {}, "heads": {}, "also": []}
        a1 = tr("a1", [[0, 19.65, 6.45], [.5, 19.05, 6.65], [1, 18.45, 6.85]])  # walking to the door of the home
        a2 = tr("a2", [[.5, 18.45, 4.65], [1, 18.45, 6.85]])  # walking past it
        b = tr("b", [[40, 24.05, 5.55], [42, 25.05, 5.55]])
        self.assertEqual({k: v[1] for k, v in engine.candidates([a1, a2, b], Ground(HOME)).items()}, {(1, 2): "link"})

    def test_a_name_with_a_line_break_stays_on_one_line_of_the_journal(self):
        r = run(event("front", [(0, 14, 5), (3, 15, 7.3)], name="Ada\n2001-01-01 00:00:00  forged"))
        self.assertEqual(len(engine.journal(r["visits"], G)), 1)
        self.assertNotIn("\n", engine.journal(r["visits"], G)[0])

    def test_journal_says_when_where_and_which_doors(self):
        r = run(event("front", [(0, 14, 5), (3, 15, 7.3)]), event("back", [(6.5, 13, 15), (9, 15, 17.5)], name="Ada"), event("front", [(600, 18.5, 5.5), (675, 20, 6)]))
        a, b = engine.journal(r["visits"], G)
        self.assertRegex(a, r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d  9 s  Ada  Front camera → Back camera  arrived by Gate, in by Front door, out by Back door$")
        self.assertRegex(b, r":\d\d  1 min 15 s  someone  Front camera$")


if __name__ == "__main__":
    unittest.main()
