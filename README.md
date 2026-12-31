# footprint-map

Shows on a plan of your grounds where the people filmed by your cameras are, follows them from one camera to the next, and estimates their way where no camera sees them. Outdoors only: for a building, it records the door a person went in by and the door they came out by.

It reads what [Frigate](https://frigate.video) already detects. It changes nothing in Frigate and stores no image. It can follow [cars](docs/design.md#cars) too.

**Status: early.** The site editor, the engine that follows people and the live watch exist. They were tried on real tracks of one site only: expect mistakes elsewhere, such as a visit cut in two or a wrong door. See the [design](docs/design.md) and its milestones.

## Draw your site

Python 3.11 or later, nothing to install.

```sh
python -m footprint_map edit my-site.json    # then open http://127.0.0.1:8377
python -m footprint_map check my-site.json   # says what is wrong with a site
```

The editor runs on your machine and listens to it only. It works in three screens:

1. **Plan**: over an aerial photo, draw the site as it is. For each thing, choose what it does to someone walking (an enclosed space, a line nobody crosses, an area to go around, a ground…) and how it looks. Put the openings and name the outdoor spaces.
2. **Walking**: see what the plan becomes, computed by the engine itself: where a person can walk, what is stepped over, what each camera sees, the ways between two points. Click an element to see why, and correct it if needed.
3. **Cameras**: place each camera, take one of its images, click a few straight things to measure the bend of its lens, then the same ground points on the image and on the plan to fit it. The plan is drawn over the image as the camera should see it: when the lines of the plan lie on the things of the image, the camera is right. Started with `--frigate=http://frigate:5000`, the editor takes the cameras and their images from Frigate.

The site file is the only file to change; everything else is computed from it. [`examples/site.json`](examples/site.json) is an invented site to try it on; the rules are in the [design](docs/design.md#from-the-plan-to-the-walking-model).

The image must have the framing and proportions of the stream Frigate detects on.

## Follow people

Give each camera of the site the name it has in Frigate: as its identifier, or as its `frigate` when the identifier is taken.

```sh
# Offline: an export of Frigate's tracked objects (its GET /api/events) becomes a journal of visits
python -m footprint_map replay my-site.json events.json visits.json

# Live, observing only: asks Frigate every second, writes live.json and the journal in a folder
python -m footprint_map watch my-site.json http://frigate:5000 ./state

# The same, with the live map at http://127.0.0.1:8380: the plan, and the people moving on it
python -m footprint_map watch my-site.json http://frigate:5000 ./state --map=8380

# With the cars too, when Frigate tracks them (label car): on the map, and in the past visits as they come in and leave
python -m footprint_map watch my-site.json http://frigate:5000 ./state --map=8380 --cars
```

`--picture=FILE` draws the map on a picture of the site seen from right above, made with any tool, instead of the shapes of the site file: [Live map](docs/design.md#live-map).

`--look=MODEL` also compares how two people look, when where they are does not tell who is who and when they pass one another; it needs the image tagged `-look`, whose model is `/model/person.xml`: [Who is who by how they look](docs/design.md#who-is-who-by-how-they-look).

`reread`, in the image tagged `-reread`, reads the recordings again after each passage to follow people better than live, and `--reread=FOLDER` shows that in the history: [Reading the recordings again](docs/design.md#reading-the-recordings-again).

```sh
# Without waiting for people: an export played look by look as if it happened now, then how good the map was
python -m footprint_map rehearse my-site.json events.json ./rehearsal
python -m footprint_map quality ./rehearsal
```

`watch` also keeps the whole boxes Frigate tells live (`boxes.jsonl`, places and times only): when the feet are under the image, the head says where the person is. Give them to `replay` or `rehearse` with `--boxes=./state/boxes.jsonl`.

The live map has no password. `--map=0.0.0.0:8380` shows it to every machine that can reach this one: put it behind what already protects your network.

To see it in a dashboard of Home Assistant, at home and away, behind its login: [In Home Assistant](docs/design.md#in-home-assistant).

A visit is one person from the first sighting to the last: the pieces of one camera joined, the cameras linked by a walkable way that fits the elapsed time, the doors gone in and out by. `--skip=NAME` leaves out what Frigate holds under that sub label, for a setup that marks false detections with one. Every delay, distance and speed is a setting of the site file, listed with its default in [`site.py`](footprint_map/site.py).

The same program runs from the image `ghcr.io/mtx26/footprint-map` (non-root, it writes only in the folder it is given):

```sh
docker run --rm --read-only -v ./my-site.json:/site.json:ro -v ./state:/state ghcr.io/mtx26/footprint-map:0.18.0 watch /site.json http://frigate:5000 /state
```

## Tests

```sh
python -m unittest
```
