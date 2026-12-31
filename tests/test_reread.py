"""Reading the recordings again: what is decided from the boxes found, on invented walks. The model itself is not tried here."""
import copy
import math
import tempfile
import time
import types
import unittest

from footprint_map import engine, reread
from footprint_map.ground import Ground
from footprint_map.site import SETTINGS as S
from tests.test_engine import CAM, G, SITE, event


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

    def test_a_video_that_goes_back_shows_nobody_twice(self):
        image = lambda t, k: (t, types.SimpleNamespace(planes=[bytes([k])]))
        told = lambda *ks: [t for t, _ in reread.anew(image(t, k) for t, k in enumerate(ks))]
        self.assertEqual(told(1, 2, 3, 2, 3, 3, 4), [0, 1, 2, 6])
        self.assertEqual(told(1, 2, 2, 2, 3), [0, 1, 2, 3, 4])  # a video that stops: whoever is there stays

    def test_who_comes_back_while_a_way_is_lost_is_not_a_second_person(self):
        """They leave fast, and are found again where they were lost: their way must not go on around the one they made meanwhile."""
        w, out = walk(.2, .4, range(10)), walk(1.2, 1.6, range(12, 17))
        back = {k + 19: v for k, v in walk(.4, .2, range(10)).items()}
        ways = reread.follow(images({**w, **back}, out), S)
        self.assertEqual(sorted((round(v[0][0] / .4), round(v[-1][0] / .4)) for v in ways), [(0, 9), (12, 16), (19, 28)])

    def test_a_way_left_on_a_thing_ends_where_the_person_was_last_sure(self):
        """They pass a post: the faint boxes stay on it, while they walk on, seen for sure, further than a step away."""
        w, on = walk(.2, .6, range(10)), walk(.95, 1.8, range(11, 30))
        post = {k: (.35, box(.6)) for k in range(10, 25)}
        ways = reread.follow(images({**w, **post}, on), S)
        self.assertEqual([(v[0][0], v[-1][0]) for v in ways], [(0, 3.6), (4.4, 11.6)])
        (alone,) = reread.follow(images({**w, **post}), S)  # nobody else: they may be standing there, half hidden
        self.assertEqual(alone[-1][0], 9.6)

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

    def test_a_second_opinion_is_asked_only_where_the_first_is_not_sure(self):
        score = lambda k: .9 if k in (30, 33) else .4 if k == 31 else 0
        here, there, asked = box(.5), box(1.5), []
        ask = lambda first, second: reread.look([(k * .4, k) for k in range(60)], first, S, [(0, 24)], second)
        got = ask(lambda k: [(score(k), here)] if score(k) else [], lambda k, around: asked.append(k) or [(.9, there)])
        self.assertEqual(asked, [25, 26, 27, 28, 29, 31, 32, 34, 35, 36, 37, 38])
        self.assertEqual([[b for _, b in found] for _, found in got[30:34]], [[here], [there, here], [there], [here]])
        statues = lambda k: [(.95, here if k % 9 else box(.65))]  # two of them, side by side
        self.assertEqual(reread.follow(ask(lambda k: [(.5 if k % 5 == 0 else .3, here)], lambda k, around: statues(k)), S), [])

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

    def test_two_people_seen_at_once_do_not_share_a_name(self):
        """Frigate went from one to the other: who was seen with the name longer keeps it."""
        long, short = (event("front", [(t, x, y) for t in range(n)], id=f"e{n}") for n, x, y in ((8, 15.2, 7), (3, 17.5, 6.9)))
        E = [{**e, "sub_label": "Ada"} for e in (long, short)]
        found = [{**e, "id": f"f{k}", "data": {**e["data"], "boxes": [[[x - .02, y - .3, .04, .3], t] for (x, y), t in e["data"]["path_data"]]}} for k, e in enumerate((long, short))]
        self.assertEqual([f["sub_label"] for f in reread.named(found, E, S)], ["Ada", None])
        found[1]["start_time"], found[1]["end_time"] = 60, 63  # one after the other, it can be them again
        self.assertEqual([f["sub_label"] for f in reread.named(found, E, S)], ["Ada", "Ada"])

    def test_someone_seen_in_turns_as_two_is_one(self):
        """Bent down, their box leaps, and starts a second way while the first goes on."""
        ada = lambda *W: {(round(k * .4, 1), tuple(b)): [1, 0] for w in W for k, (_, b) in w.items()}
        up, down = ({k: (.9, box(x, y)) for k in times} for x, y, times in ((.5, .5, [*range(6), 12, 13]), (.62, .56, range(6, 12))))
        both = {k: (.9, box(.62, .56)) for k in (4, 5)}
        two = [[(round(k * .4, 1), b, p) for k, (p, b) in sorted(w.items())] for w in (up, {**both, **down})]
        (one,) = reread._whole(two, ada(up, both, down), S)
        self.assertEqual([t for t, *_ in one], [round(k * .4, 1) for k in range(14)])
        away = [[(t, box(1.5), p) for t, _, p in two[1]]]  # as alike, elsewhere: someone else
        self.assertEqual(len(reread._whole(two[:1] + away, {**ada(up), **{(t, tuple(b)): [1, 0] for t, b, _ in away[0]}}, S)), 2)
        self.assertEqual(len(reread._whole(two, {}, S)), 2)  # how they look is not known: nothing tells

    def test_who_sits_in_a_parked_car_is_nobody_more(self):
        """Seen through the windscreen: their box ends on the car, and their head is too low for someone standing behind."""
        cam, d = CAM["front"], math.hypot(*CAM["front"].fwd[:2])
        on = lambda far: (cam.x + far * cam.fwd[0] / d, cam.y + far * cam.fwd[1] / d)
        car = dict(zip("xy", on(5)), axis_deg=70, start=0, end=60)

        def seen(t, far, low, high):  # someone that far, from one height to another
            top, bottom = (cam.project(*on(far), z)[1] / cam.H for z in (high, low))
            return [[.48, top, .04, bottom - top], t]
        of = lambda *B: {"id": "e", "camera": "front", "label": "person", "sub_label": None, "start_time": B[0][1], "end_time": B[-1][1],
                         "data": {"path_data": [[[b[0] + b[2] / 2, min(1, b[1] + b[3])], t] for b, t in B], "boxes": list(B)}}
        sits, walks = [seen(t, 5, .95, 1.2) for t in (1, 2, 3, 4)], [seen(t, 2.9, 0, 1.7) for t in (5, 6)]
        self.assertEqual(reread.got_out(G, [of(*sits)], [car]), [])
        self.assertEqual(reread.got_out(G, [of(*sits)], []), [of(*sits)])
        (out,) = reread.got_out(G, [of(*sits, *walks)], [car])
        self.assertEqual([t for _, t in out["data"]["path_data"]], [5, 6])
        behind = of(*(seen(t, 6.8, 1.15, 1.7) for t in (1, 2, 3)))
        self.assertEqual(reread.got_out(G, [behind], [car]), [behind])

    def test_a_way_two_people_share_is_cut_and_not_joined_again(self):
        """Someone passes in front of another one, whose way goes on with them."""
        w = walk(.2, 1.2, range(40))
        ada, bob = [1, 0, 0], [0, 1, 0]
        seen = lambda who: {(round(k * .4, 1), tuple(w[k][1])): who(k) for k in range(0, 40, 2)}
        ways = reread.follow(images(w), S, seen(lambda k: ada if k < 20 else bob))
        self.assertEqual([(v[0][0], v[-1][0]) for v in ways], [(0, 7.6), (8, 15.6)])
        self.assertEqual(len(reread.follow(images(w), S, seen(lambda k: ada))), 1)
        self.assertEqual(len(reread.follow(images(w), S, seen(lambda k: bob if k == 20 else ada))), 1)  # one odd image says nothing

    def test_who_looks_unlike_is_not_who_was_lost(self):
        a, b = {**event("front", [(0, 15.2, 7), (2, 17.5, 6.9)]), "end_time": 2}, {**event("front", [(6, 18.5, 7), (8, 19.6, 7.3)]), "end_time": 8}
        visits = lambda looks: len(engine.run(G, [a, b], apart=reread.others(found, looks, S))["visits"])
        found = [a, b]
        self.assertEqual((visits({}), visits({a["id"]: [1, 0], b["id"]: [1, 0]}), visits({a["id"]: [1, 0], b["id"]: [0, 1]})), (1, 1, 2))
        shade = {a["id"]: [1, 0], b["id"]: [.4, .917]}  # out of the sun, someone looks quite unlike themselves
        self.assertEqual(visits(shade), 1)
        found.append({**event("back", [(1, 13, 14.6), (3, 13, 15.6)]), "id": "z"})  # but with company, it may be the other one
        self.assertEqual(visits(shade), 2)

    def test_who_looks_unlike_from_another_camera_is_still_them(self):
        """Alone, from a bright garden to a dark garage, a coat has another colour: where they are tells better."""
        a, b, c = ({"id": i, "camera": k, "start_time": t, "end_time": t + 2} for i, k, t in (("a", "front", 0), ("b", "back", 5), ("c", "front", 6)))
        looks = {"a": [1, 0], "b": [0, 1], "c": [0, 1]}
        self.assertFalse(reread.others([a, b], looks, S)("a", "b"))
        self.assertTrue(reread.others([a, c], looks, S)("a", "c"))
        self.assertTrue(reread.others([a, b, c], looks, S)("a", "b"))  # with company, it may be the other one

    def test_who_is_seen_through_a_glazed_building_is_inside(self):
        """Its sill hides their feet: they would be placed on the ground far behind it."""
        site = copy.deepcopy(SITE)
        site["elements"].append({"id": "glass", "name": "Glass", "does": "enclosed", "look": "building", "fix": {"see_through": True},
                                 "shape": {"form": "rectangle", "x": 19, "y": 5.5, "length_m": 1.6, "width_m": 1.6, "angle_deg": 0}})
        g = Ground(site)
        out, through = [(0, 15.2, 7), (2, 17.5, 6.9)], [(4, 22, 4.5), (6, 22.2, 4.4)]
        both, inside = event("front", out + through), event("front", through)
        (e,) = reread.outside(g, [both, inside])
        self.assertEqual([t for _, t in e["data"]["path_data"]], [0, 2])
        self.assertEqual(reread.outside(G, [both, inside]), [both, inside])

    def test_only_who_is_behind_someone_is_not_looked_at(self):
        there, behind, away = (.2, .2, .4, .8), (.22, .2, .4, .7), (1, .2, 1.2, .8)
        asked = []
        got = reread.worn([(0, "x"), (.4, "y"), (.8, "z")], [(t, [(.9, list(b)) for b in (there, behind, away)]) for t in (0, .4, .8)],
                          lambda frame, boxes: asked.append(frame) or [[1, 0]] * len(boxes), S)
        self.assertEqual((asked, {b for _, b in got}), (["x", "z"], {away}))

    def test_a_passage_is_read_once_it_is_over(self):
        e = lambda a, b: {"start_time": a, "end_time": b}
        self.assertEqual(reread.due([e(100, 120)], [], 140, S), [])  # the recording may not be whole
        self.assertEqual(reread.due([e(100, 120)], [], 170, S), [[90, 130]])
        self.assertEqual(reread.due([e(100, 120)], [[90, 130]], 170, S), [])
        self.assertEqual(reread.due([e(100, 120), e(150, None)], [], 170, S), [])  # someone still there may be the same
        self.assertEqual(reread.due([e(100, 120), e(150, None)], [], 170 + S["reread_wait_seconds"], S), [[90, 130]])
        self.assertEqual(reread.due([e(100, 120), e(125, 200)], [[90, 130]], 300, S), [[90, 210]])  # longer: read again whole

    def test_what_was_read_before_is_kept(self):
        now = time.time()
        at = lambda t, *P: {**(e := event("front", P)), "id": str(t), "start_time": now + t, "end_time": now + t + P[-1][0], "data": {"boxes": [], "path_data": [[p, now + t + k] for p, k in e["data"]["path_data"]]}}
        with tempfile.TemporaryDirectory() as out:
            one, two, next_ = (at(t, (0, 15.2, 7), (2, 17.5, 6.9)) for t in (-5000, -1000, -990))
            state = reread.again(G, ([], [], []), [now - 5010, now - 4980], [one], {}, out)
            state = reread.again(G, state, [now - 1010, now - 980], [two], {}, out)
            self.assertEqual([len(k) for k in state], [2, 2, 2])
            reread.write(G, out, *state)
            state = reread.again(G, reread.kept(out), [now - 1010, now - 970], [two, next_], {}, out)  # the same, read longer
            self.assertEqual([len(v["tracks"]) for v in state[1]], [1, 2])
            self.assertEqual((len(state[0]), len(state[2])), (3, 2))


if __name__ == "__main__":
    unittest.main()
