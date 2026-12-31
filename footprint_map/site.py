"""The site file: the plan of one site, drawn with the editor, and the only file to change. The walking model is computed from it (walk.py)."""
import json
import math

VERSION = 1
# What an element does to someone walking. Its look is only how it is drawn.
DOES = ("enclosed", "line", "closed", "go_around", "covered", "ground", "movable")
LOOKS = ("building", "wood", "mesh", "leaves", "grass", "gravel", "gravel_dark", "paving", "water", "earth",
         "asphalt", "concrete", "setts", "stone", "steps", "logs", "crops", "metal", "glass", "tarp", "invisible")
# What an area of its own is, when its material and its form do not tell it: the live map then draws that thing.
THINGS = ("table", "chair", "armchair", "bench", "swing_seat", "barbecue", "hot_tub", "chest", "compost", "cabinet", "mailbox", "shed", "tunnel", "statue", "conifer", "fruit_tree")
WALKS = ("closed", "step_over", "free")  # what a correction can say
SETTINGS = {
    "step_m": 0.1,              # size of a cell of the ground grid
    "person_radius_m": 0.2,     # half width of a person: closed things are widened by this much
    "stride_m": 0.8,            # an area to go around that is narrower than this is stepped over
    "step_over_cost": 6,        # a metre over something stepped over counts as this many: the path is preferred
    "seen_cost": 3,             # for a way estimated, a metre in view of a camera counts as this many: unseen, the person was hardly there
    "line_thickness_m": 0.1,    # thickness of a line, or of the outline of an enclosed space, that gives none
    "post_width_m": 0.12,       # side of the posts at the corners of a covered area
    "opening_reach_m": 0.5,     # an opening is set on the closest line, no farther than this
    "passage_depth_m": 0.55,    # how far on each side of an opening its line is opened
    "passage_side_m": 0.67,     # how far on each side of an opening the space it leads to is looked for
    "person_height_m": 1.65,    # how tall people are taken to be, to fit a camera on those it saw and to place by the head those whose feet are under the image
    "camera_move_m": 0.5,       # how far the fit may move a camera from where it was put on the plan (a soft hold)
    "walk_speed_m_s": 1.3,      # ordinary walk
    "max_speed_m_s": 5.0,       # above this, two sightings cannot be the same person
    "snap_reach_m": 3.0,        # a position off the ground is moved to the closest place its camera sees, no farther than this
    "correction_max_m": 2.0,    # the most the known points of a camera may move a person seen near them
    "correction_spread": 0.12,  # known points closer than this share of the image width are blended: each is only known to a few decimetres
    "height_closed_m": 1.0,     # how tall a thing one sees past is taken to be, unless it says its own height_m:
    "height_go_around_m": 0.3,  # it hides the feet of who stands behind, not the person
    "feet_edge_px": 10,         # a box this close to the bottom of the image has its feet below it; this close to the top, its head above it
    "head_seconds": 0.5,        # feet under the image: the head is read from the whole box closest in time, no farther from the sighting than this
    "join_seconds": 30,         # same camera: a track that starts this soon after another ended, and
    "join_distance_m": 3.0,     # this close to where it ended, is the same person
    "same_place_share": 0.03,   # two tracks of one camera placed at the same moments farther apart than this share of the image width are two people
    "look_margin": 0.2,         # with a model to compare how people look (`look.py`): two people together are told apart when one way to pair them is this much more alike than the other (0 the same, 1 nothing in common),
    "look_margin_cameras": 0.3,  # and from one camera to another, whose light and side differ, this much
    "cross_margin": 0.1,        # two people who passed one another: their tracks were exchanged when each is this much more like themselves with what follows swapped,
    "cross_apart": 0.55,        # and the two this unlike each other (0 the same, 1 nothing in common): less, they may be one person followed twice,
    "cross_images": 2,          # on this many images of each at least, before and after,
    "cross_most_images": 5,     # and the closest ones to the crossing, this many at most,
    "cross_odd_share": 0.2,     # of which this share at most says the contrary,
    "cross_seconds": 10,        # taken this soon before and after it,
    "cross_hidden_share": 0.5,   # with no more than this part of the person behind another one,
    "cross_name_seconds": 3,    # a name Frigate gives this soon after the exchange may have been read before it: it is nobody's,
    "cross_look_seconds": 0.45,  # live: a camera where someone is followed is looked at this often,
    "cross_box_seconds": 30,    # and a person where Frigate placed them last, told no longer ago than this: it tells little of who stands still
    "look_again_seconds": 10,   # live: the image of a person still tracked gets better: it is read again after this long, and so is one that was missing
    "overlap_seconds": 6,       # a track may start this long before the one it continues ends: Frigate keeps a lost track 5 s
    "overlap_distance_m": 6.0,  # two cameras seeing one person at once can disagree by this much
    "link_seconds": 120,        # a person unseen for longer than this is gone: the visit ends
    "stroll_speed_m_s": 0.6,    # lost next to a door of a home, a person seen again later than a walk this slow would take went in: another visit
    "idle_cost_m_s": 0.1,       # between two possible matches, a second of waiting counts as this many metres
    "door_cost_m": 3.0,         # and a door crossed as this many: a way through a building is chosen only when clearly shorter
    "door_reach_m": 3.0,        # lost or found within this distance of a door, along the ground: went in, or came out
    "door_behind_m": 9.0,       # a door whose way a camera sees no feet on (behind a fence) is thought of up to this far, when their walk tells it from the door in reach
    "place_doubt_deg": 0.5,     # how far off the sight of a camera may be: a door just at the limit of its reach is likely, never sure, within what this covers on the ground there
    "door_front_m": 1.5,        # lost this close to a door, straight to it: gone in by it, whatever their walk
    "detect_seconds": 1.5,      # a camera tells of a person this long after they came out, and loses them this long before they go in
    "vehicle_reach_m": 1.5,     # lost or found this close to a movable area (parked cars): left, or came, with what stands there
    "car_length_m": 4.2,        # a car is placed, and drawn, as a block of this size: an ordinary car
    "car_width_m": 1.8,
    "car_height_m": 1.5,
    "car_moved_m": 1.0,         # a parked car has moved off once it is farther than this, and than its unsteady boxes made it jump, from where it stood, at each of three looks
    "car_shake_seconds": 120,   # how long such a jump is remembered: someone who hides a car as they get in it must not hold it there
    "car_turn_m": 1.2,          # a moving car is turned the way it went over at least this distance
    "car_still_seconds": 10,    # a car that has not left a place for this long is parked there
    "car_clearer_px": 2,        # the place of a car found parked is taken again from an image its block fills this much better, each side of the box
    "car_same_m": 2.0,          # a car found this close to the middle of another one is that one: two cars do not stand in one another
    "car_alike_share": 0.7,     # two boxes of a camera that have this much of them in common are of one parked car, whatever track they are on
    "car_part_share": 0.8,      # a box in that of a parked car, smaller than this part of it, is what shows of it behind someone and does not move it,
    "car_edge_share": 0.05,     # when a side or the bottom is still where it was, to this part of its width
    "car_solid_share": 0.1,     # nor in a solid thing of the plan (`closed`): what is seen as a car with more than this part of its body in one is that thing
    "car_speed_m_s": 8.0,       # and so is one found where a car just lost, that had not parked, could be at this speed
    "car_side_m": 0.4,          # live map: someone placed no deeper than this in a parked car is beside it, and is drawn there; deeper, they sit in it
    "car_lost_seconds": 15,     # a car lost while it moved, or before it stood still, leaves the map after this,
    "car_unseen_seconds": 43200,  # a parked one after this: at night a dark car can go unseen for hours, and one that leaves is seen to
    "car_lamps_share": 0.01,    # red over this part of the end of a parked car turned to the camera: its rear lamps, its nose is at the other end; under a tenth of it: its front
    "car_colour_times": 3,      # the colour of a parked car is the middle one of this many images, a minute apart, with nobody in them
    "car_nose_times": 3,        # and the same answer from this many images, a minute apart, before the map shows the nose
    "car_gate_m": 4.0,          # past visits: a car first seen this close to a gate to a space marked away came in by it, last seen this close it left by it;
    "car_passage_m": 3.0,       # it goes this far at least: below, a parked car whose box changes did not move;
    "car_stop_seconds": 120,    # and a stop shorter than this on the way (a gate to open) does not cut its passage in two
    "car_stray_m": 0.5,         # its way as drawn: a place measured is most often this close to where it was; a way farther from it is hardly held back by it
    "car_radius_m": 5.0,        # it bends no tighter than this, at the middle of the car: an ordinary car turns within 10 to 11 m
    "car_back_m": 1.5,          # it backs, or goes on again, over this distance at least: less is a place badly measured
    "car_even_seconds": 3,      # and its pace is evened over this long
    "car_light": 60,            # its colour is read from an image at least this light (mean, out of 255)
    "sighting_noise_m": 0.5,    # how far a single sighting can be from the truth
    "drawn_noise_m": 0.1,       # live map: and from the others of the same camera, whose error is about the same from one to the next: how much the line drawn is steadied
    "drawn_step_m": 0.4,        # and one point this often along its bends
    "pace_change_m_s2": 1.0,    # how fast a walker changes pace or direction: the place and the pace of a person are told together
    "drift_m_s": 1.6,           # how fast the circle of uncertainty grows once a person is no longer placed: as fast as people leave an image,
    "doubt_reach_m": 7.0,       # up to this far: where they are seen again is seldom farther from where they were lost;
    "doubt_drift_m_s": 0.1,     # beyond, this fast
    "indoors_seconds": 10,      # live: lost next to a door of a home for this long, a person went in: the map no longer shows them
    "habit_reach_m": 2.0,       # live: a way taken before counts for a person lost within this distance of where it started
    "habit_arrival_m": 3.0,     # live: the ways that arrive within this distance of each other are the same habit
    "habit_late": 1.25,         # live: unseen for the longest that way ever took, times this, a person did not take it
    "habit_times": 3,           # live: taken this many times at least, it is the way an unseen person is supposed to take
    "habit_share": 0.6,         # live: and by this part of the people lost there; below, nothing is supposed and the circle grows
    "quality_gap_seconds": 3,   # judging the live map: a person not placed for this long between two sightings is a case to judge
    "quality_close_m": 3.0,     # and the dot was close when they were seen again within this distance of it
    "quality_short_seconds": 10,  # these cases are told apart by how long the person was not placed: up to this,
    "quality_long_seconds": 30,   # up to this, and longer
    "poll_seconds": 1,          # live: how often Frigate is asked for the people it tracks; the map is drawn this late
    "listen_again_seconds": 10,  # live: Frigate having hung up, or restarting, it is listened to again after this long
    "keep_days": 90,            # live: the journal, the cars that came and left, the boxes and what the map showed are kept this long, then forgotten
    "map_closest_m": 16,        # live map: it comes closer by itself to the people there, never to less than this across
    "replay_seconds": 20,       # live map: a past visit is played again in this long at most, a longer one faster
    "replay_car_times": 2,      # live map: but never faster than this many times the real pace while a car comes or leaves
    "journal_visits": 24,       # live map: how many past visits are given at once
    "reread_margin_seconds": 10,  # reread: the recordings are read from this long before Frigate found someone, to this long after
    "reread_every_seconds": 0.4,  # reread: an image this often
    "reread_glance_seconds": 3.2,  # reread: a camera is first looked at this often, and where someone may be (`reread_glance_score`; under it near someone, a second model is asked),
    "reread_glance_score": 0.5,  # every image is, from `reread_around_seconds` before to as long after
    "reread_around_seconds": 2,
    "reread_block_seconds": 60,  # reread: this much of a recording is kept in memory at once, about 3 MB a second
    "reread_still_light": 12,   # reread: a part of the image where nothing changed since it was looked at is not looked at again:
    "reread_still_share": 0.002,  # no more of it than this got lighter or darker by more than that, out of 255
    "reread_sure": 0.65,        # reread: a person found with this score starts a way
    "reread_maybe": 0.2,        # and one found with this score continues it
    "reread_times": 3,          # found for sure fewer times than this, it is nobody
    "reread_lost_seconds": 2,   # reread: someone not found for this long is lost; found again, they are another piece of way
    "reread_join_seconds": 6,   # and the pieces are joined over this long at most, knowing what comes next
    "reread_step": 0.35,        # reread: from one image to the next, the middle of a person moves by this part of their height at most
    "reread_pace": 0.4,         # and by this part more for each second between the two
    "reread_still_score": 0.8,  # reread: what never moves and never reaches this score is a thing
    "reread_glass_m": 0.5,      # reread: someone seen through more than this of a glazed building is inside it
    "reread_name_seconds": 2,   # reread: how far apart the clock of a recording and that of Frigate can be, when a name is given back
    "reread_look_seconds": 0.8,  # reread, with a model to compare how people look: each is looked at this often,
    "reread_look_apart": 0.6,   # and a way is cut where who goes on with it is more unlike than this (0 the same, 1 nothing in common),
    "reread_look_alone": 0.7,   # and two ways on one camera are never one person when more unlike than this,
    "reread_look_company": 0.5,  # or than this, on any camera, when someone else was seen at the same time as one of them
    "reread_look_times": 2,     # a way is cut in two on this many images of each at least,
    "reread_look_most": 4,      # and the closest ones to the cut, this many at most
    "reread_settle_seconds": 30,  # reread, for ever: a period is read this long after it ended, the recording being whole,
    "reread_wait_seconds": 600,  # someone still there making it wait this long at most
    "reread_poll_seconds": 20,  # and Frigate is asked this often
    "reread_stuck_seconds": 120,  # reread: a model that does not answer for this long has hung, with its graphics chip: the program stops, to be started again
    "scene_seconds": 30,        # past visits: someone first seen beside a car (`vehicle_reach_m`) this long after it stopped is shown with it, and came with it, or last seen there this long before it left, left with it, whatever door is there
    "scene_max_seconds": 600,   # and those there at the same time make one scene, unless it would last longer than this: then several, each still showing all who were there
    "journal_seconds": 2,       # live map: and the answer waits no longer than this for their drawing; the page asks for the rest. Above 0, and well under the 10 s after which Home Assistant gives up
    "clip_margin_seconds": 3,   # past visits: the recording of a camera is asked for this long before it saw someone, and after
    "clip_join_seconds": 10,    # and two of the same camera no farther apart than this are one
    "clip_seconds": 60,         # and one lasts this long at most (600: the card refuses more), then comes the next: a whole one is loaded by the screen that shows it
    "window_seconds": 7200,     # live: how far back they are read; a visit longer than this is cut in two
    "camera_reach_m": 0.5,      # a camera is set on the closest wall, no farther than this
    "camera_clearance_m": 0.1,  # and looks from this far in front of that wall
    "camera_drawn_reach_m": 0.8,  # live map: a camera is drawn against the closest wall, no farther than this
    "camera_drawn_out_m": 0.3,  # and this far in front of it: about half the drawing of a camera, so that it is not on the roof
}
EMPTY = {"version": VERSION, "extent": {"width_m": 40, "height_m": 30}, "settings": {}, "elements": [], "openings": [], "spaces": [], "cameras": []}

ROOFS = ("flat", "lean", "gable", "hip")
COVERS = ("slate", "shingle", "glass", "sheet", "tarp")
_FIELDS = {"elements": (), "openings": ("x", "y", "width_m"), "spaces": ("x", "y"), "cameras": ("x", "y", "range_m")}
_OPTIONAL = {"elements": ("thickness_m",), "openings": ("angle_deg",), "spaces": (), "cameras": ("yaw_deg", "pitch_deg", "focal_px", "height_m", "roll_deg", "distortion")}
# Every key the file can hold: the editor draws what it reads, so nothing unknown gets in.
_TOP = ("version", "extent", "settings", "background", *_FIELDS)
_EXTRA = {"elements": ("does", "look", "thing", "crown", "shape", "fix", "home", "height_m", "roof"), "openings": (), "spaces": ("away",), "cameras": ("image", "points", "frigate", "lines", "lens", "along", "centre")}
_SHAPE = {"points": ("points",), "rectangle": ("x", "y", "length_m", "width_m", "angle_deg"), "ellipse": ("x", "y", "length_m", "width_m", "angle_deg")}
_POSITIVE = ("width_m", "length_m", "thickness_m", "range_m", "focal_px", "height_m")


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _point(v):
    return isinstance(v, list) and len(v) == 2 and all(map(_num, v))


def _numbers(o, fields, optional=()):
    return [f"{f} is missing, not a number or not above 0" for f in (*fields, *optional)
            if (f in o or f in fields) and not (_num(o.get(f)) and (f not in _POSITIVE or o[f] > 0))]


def _roof(r):
    if not isinstance(r, dict) or set(r) - {"form", "cover", "angle_deg", "over", "panels"} or r.get("form") not in ROOFS or r.get("cover", COVERS[0]) not in COVERS or not _num(r.get("angle_deg", 0)):
        return [f"roof needs a form ({', '.join(ROOFS)}) and can hold cover ({', '.join(COVERS)}), angle_deg, over and panels"]
    P = r.get("panels", [])
    if not isinstance(P, list) or any(not isinstance(p, dict) or set(p) != {"form", *_SHAPE["rectangle"]} or p["form"] != "rectangle" or _numbers(p, _SHAPE["rectangle"]) for p in [*P, *([r["over"]] if "over" in r else [])]):
        return ["the over and the panels of a roof are rectangles"]
    return []


def _shape(s, line=False):
    if not isinstance(s, dict) or s.get("form") not in ("points", "rectangle", "ellipse"):
        return ["shape needs a form: points, rectangle or ellipse"]
    if set(s) - {"form", *_SHAPE[s["form"]]}:
        return ["shape holds something unknown"]
    if s["form"] == "points":
        P = s.get("points")
        return [] if isinstance(P, list) and len(P) >= (2 if line else 3) and all(map(_point, P)) else ["not enough points, or a point that is not [x, y]"]
    return ["a line is made of points"] if line else _numbers(s, ("x", "y", "length_m", "width_m", "angle_deg"))


def _element(e):
    out = [f"{k} must be one of {', '.join(known)}" for k, known in (("does", DOES), ("look", LOOKS)) if e.get(k) not in known]
    out += _shape(e.get("shape"), e.get("does") == "line")
    if "home" in e and (e["home"] is not True or e.get("does") != "enclosed"):
        out.append("home can only be true, on an enclosed space")
    if "height_m" in e and not (_num(e["height_m"]) and 0 <= e["height_m"] <= 50):
        out.append("height_m is how tall the thing is, in metres, 0 for flat")
    if "roof" in e:
        out += _roof(e["roof"]) if e.get("does") == "enclosed" else ["roof goes on an enclosed space"]
    if "thing" in e and (e["thing"] not in THINGS or e.get("does") not in ("closed", "go_around")):
        out.append(f"thing can only be one of {', '.join(THINGS)}, on an area nobody crosses or to go around")
    if "crown" in e:
        out += [f"crown: {m}" for m in _shape(e["crown"])]
        if e.get("look") != "leaves" or e.get("does") not in ("closed", "go_around"):
            out.append("crown goes on leaves nobody crosses or to go around")
    fix = e.get("fix", {})
    if not isinstance(fix, dict) or set(fix) - {"walk", "see_through"} or fix.get("walk", "free") not in WALKS or not isinstance(fix.get("see_through", True), bool):
        out.append(f"fix can hold walk ({', '.join(WALKS)}) and see_through (true or false)")
    return out


def _camera(c):
    out = []
    if not (isinstance(c.get("frigate", "x"), str) and c.get("frigate", "x")):
        out.append("frigate must be the name of this camera in Frigate, or left out when it is the id")
    if not (_point(c.get("image")) and min(c["image"]) > 0):
        out.append("image must be [width, height] in pixels")
    P = c.get("points", [])
    if not isinstance(P, list) or not all(isinstance(p, dict) and _point(p.get("image")) and _point(p.get("ground")) for p in P):
        out.append("a clicked point needs image [u, v] and ground [x, y]")
    A = c.get("along", [])
    if not isinstance(A, list) or not all(isinstance(p, dict) and _point(p.get("image")) and isinstance(p.get("line"), list) and len(p["line"]) >= 2 and all(map(_point, p["line"])) for p in A):
        out.append("a point along a line needs image [u, v] and line: two points [x, y] of the plan or more")
    if c.get("lens", "cylinder") not in ("cylinder", "fisheye"):
        out.append("lens is cylinder or fisheye, for a camera that draws its image that way, or left out")
    if "centre" in c and not _point(c["centre"]):
        out.append("centre is the pixel [u, v] behind the middle of the lens, for an image cropped to one side, or left out")
    L = c.get("lines", [])
    if not isinstance(L, list) or not all(isinstance(l, list) and len(l) >= 3 and all(map(_point, l)) for l in L):
        out.append("a line is three points [u, v] or more, clicked along something straight")
    return out


def errors(site):
    """What stops the engine from reading this site, in words a person can act on. Empty when it is readable.

    The editor writes these values into its page: anything that is not what it should be stops here.
    """
    if not isinstance(site, dict):
        return ["the site is not an object"]
    out = [f"{k}: unknown" for k in site if k not in _TOP]
    if site.get("version") != VERSION:
        out.append(f"version must be {VERSION}")
    e = site.get("extent")
    if not (isinstance(e, dict) and all(_num(e.get(k)) and 1 <= e[k] <= 500 for k in ("width_m", "height_m"))):
        out.append("extent needs width_m and height_m, between 1 and 500 metres")
    g = site.get("background")
    if g is not None and not (isinstance(g, dict) and not set(g) - {"x", "y", "width_m", "height_m", "name"} and not _numbers(g, ("x", "y", "width_m", "height_m")) and isinstance(g.get("name", ""), str)):
        out.append("background needs numbers for x, y, width_m and height_m")
    settings = site.get("settings", {})
    if not isinstance(settings, dict):
        out.append("settings must be an object")
    else:
        out += [f"setting {k}: unknown or not a positive number" for k, v in settings.items() if k not in SETTINGS or not _num(v) or v <= 0]
    seen = set()
    for part, fields in _FIELDS.items():
        if not isinstance(site.get(part), list):
            out.append(f"{part} must be a list")
            continue
        for n, o in enumerate(site[part]):
            w = f"{part} {o.get('id', n + 1) if isinstance(o, dict) else n + 1}"
            if not isinstance(o, dict) or not isinstance(o.get("id"), str) or not o["id"] or not isinstance(o.get("name"), str):
                out.append(f"{w}: needs an id and a name")
                continue
            if o["id"] in seen:
                out.append(f"{w}: this id is used twice")
            seen.add(o["id"])
            if part == "spaces" and o.get("away", True) is not True:
                out.append(f"{part} {o.get('id')}: away can only be true, for a space beyond the grounds: who goes there is no longer followed")
            if unknown := set(o) - {"id", "name", *fields, *_OPTIONAL[part], *_EXTRA[part]}:
                out.append(f"{w}: unknown {', '.join(sorted(map(str, unknown)))}")
            own = _numbers(o, fields, _OPTIONAL[part]) + (_element(o) if part == "elements" else _camera(o) if part == "cameras" else [])
            out += [f"{w}: {m}" for m in own]
    return out


def fitted(camera):
    """A camera can place people once its direction, tilt, focal length, height and roll are known."""
    return all(_num(camera.get(k)) for k in ("yaw_deg", "pitch_deg", "focal_px", "height_m", "roll_deg"))


def text(site):
    """The file as it is written: one element per line, easy to read and to compare."""
    one = lambda v: json.dumps(v, ensure_ascii=False)
    return "{\n" + ",\n".join(f' "{k}": ' + ("[\n  " + ",\n  ".join(map(one, v)) + "\n ]" if isinstance(v, list) and v else one(v)) for k, v in site.items()) + "\n}\n"


def load(path):
    with open(path, encoding="utf-8") as f:
        site = json.load(f)
    if e := errors(site):
        raise ValueError(f"{path}: " + "; ".join(e))
    return site


def save(path, site):
    if e := errors(site):
        raise ValueError("; ".join(e))
    with open(path, "w", encoding="utf-8") as f:
        f.write(text(site))
