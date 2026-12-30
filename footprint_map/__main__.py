"""footprint-map

  python -m footprint_map edit SITE.json [PORT] [--frigate=URL]
                                                  opens the site editor on this machine (default port 8377); with the
                                                  address of Frigate, it takes the cameras and their images from it
  python -m footprint_map check SITE.json         says what is wrong with a site
  python -m footprint_map replay SITE.json EVENTS.json [VISITS.json] [--skip=NAME] [--boxes=FILE]
                                                  follows the people of an export of Frigate's tracked objects (its /api/events):
                                                  prints the journal, writes the visits; --skip leaves out the tracked
                                                  objects Frigate holds under this sub label (a mark for false detections);
                                                  --boxes gives the whole boxes a watch kept (its boxes.jsonl): people
                                                  whose feet are under the image are then placed by the head
  python -m footprint_map watch SITE.json FRIGATE_URL FOLDER [--skip=NAME] [--map=[HOST:]PORT] [--map-name=NAME] [--cars] [--look=MODEL] [--picture=FILE] [--reread=FOLDER]
                                                  live, observing only: reads the people Frigate tracks and writes
                                                  live.json, journal.jsonl, journal.txt and boxes.jsonl in the folder;
                                                  --map serves the live map, on this machine only unless a host is given
                                                  (it has no password: 0.0.0.0 shows it to the whole network);
                                                  it answers when asked by an address, or by a name given with --map-name
                                                  (the name a reverse proxy in front of it is reached by);
                                                  --cars follows the cars too, when Frigate tracks them (label car);
                                                  --look compares how two people look when where they are does not tell
                                                  who is who: the model file (.xml), in the image `-look`;
                                                  --picture draws the map on a picture of the site seen from right above
                                                  (.webp, .png, .jpg) that covers its extent, instead of its shapes;
                                                  --reread shows the past visits as `reread` told them in its folder,
                                                  in the place of the live ones it found again
  python -m footprint_map rehearse SITE.json EVENTS.json FOLDER [--skip=NAME] [--boxes=FILE]
                                                  the export, look by look, as if it happened now: writes in the folder
                                                  what `watch` would have written, and what the map would have shown
  python -m footprint_map reread SITE.json FRIGATE_URL WATCH_FOLDER FOLDER --model=[CAMERA:]FILE [--look=FILE] [--since=TIME --until=TIME] [--skip=NAME]
                                                  reads the recordings again around who Frigate found, between two times
                                                  (seconds since 1970) or, without them, after each passage, for ever;
                                                  writes in FOLDER the journal it gives; that of `watch` is only read;
                                                  --model finds the people, and can be told apart for a camera of Frigate;
                                                  --look compares how they look
  python -m footprint_map quality FOLDER [SITE.json]
                                                  how good the live map was, judged afterwards: how far each dot was
                                                  from where the journal now says the person was
"""
import json
import sys
import time

from . import engine, watch
from . import site as sitefile
from .editor import server
from .ground import Ground


def main(argv):
    if len(argv) >= 2 and argv[0] == "edit":
        frigate = [a[10:] for a in argv if a.startswith("--frigate=")]
        argv = [a for a in argv if not a.startswith("--frigate=")]
        s = server(argv[1], int(argv[2]) if len(argv) > 2 else 8377, frigate[0] if frigate else None)
        print(f"Site editor: http://127.0.0.1:{s.server_port}  (Ctrl+C to stop)")
        try:
            s.serve_forever()
        except KeyboardInterrupt:
            pass
        return 0
    if len(argv) == 2 and argv[0] == "check":
        problems = Ground(sitefile.load(argv[1])).problems
        print("\n".join(p["en"] for p in problems) or "nothing wrong")
        return bool(problems)
    skip = [a[7:] for a in argv if a.startswith("--skip=")]  # names that mark false detections
    boxes = [a[8:] for a in argv if a.startswith("--boxes=")]
    argv = [a for a in argv if not a.startswith(("--skip=", "--boxes="))]
    boxes = watch.heard(boxes[0]) if boxes else {}
    if len(argv) in (3, 4) and argv[0] == "replay":
        g = Ground(sitefile.load(argv[1]))
        with open(argv[2], encoding="utf-8") as f:
            result = engine.run(g, watch.boxed(json.load(f), boxes), skip)
        print("\n".join(engine.journal(result["visits"], g)))
        print(result["counts"], file=sys.stderr)
        if len(argv) == 4:
            with open(argv[3], "w", encoding="utf-8") as f:
                json.dump(result, f, ensure_ascii=False)
        return 0
    if len(argv) == 4 and argv[0] == "rehearse":
        g = Ground(sitefile.load(argv[1]))
        with open(argv[2], encoding="utf-8") as f:
            watch.rehearse(g, watch.boxed(json.load(f), boxes), argv[3], skip)
        print(watch.report(watch.quality(argv[3], g.set)))
        return 0
    if argv[:1] == ["reread"]:
        from . import reread  # not the standard library alone: only for who asks
        told = dict(a[2:].split("=", 1) for a in argv if a.startswith(("--look=", "--since=", "--until=")))
        g = Ground(sitefile.load(argv[1])) if len(argv) > 1 else None
        names = {c.get("frigate", c["id"]) for c in g.site["cameras"]} if g else ()
        models = {}
        for m in (a[8:] for a in argv if a.startswith("--model=")):
            camera, _, file = m.partition(":")
            models.update({camera: file} if camera in names else {None: m})
        argv = [a for a in argv if not a.startswith("--")]
        if len(argv) == 5 and None in models and ("since" in told) == ("until" in told):
            reread.run(g, *argv[2:], models, *(float(told[k]) if k in told else None for k in ("since", "until")), skip, told.get("look"))
            return 0
    if len(argv) in (2, 3) and argv[0] == "quality":
        print(watch.report(watch.quality(argv[1], *([Ground(sitefile.load(argv[2])).set] if len(argv) == 3 else []))))
        return 0
    listen = [a[6:].rpartition(":") for a in argv if a.startswith("--map=")]
    names = [a[11:].lower() for a in argv if a.startswith("--map-name=")]
    cars = "--cars" in argv
    model = [a[7:] for a in argv if a.startswith("--look=")]
    picture = [a[10:] for a in argv if a.startswith("--picture=")]
    again = [a[9:] for a in argv if a.startswith("--reread=")]
    argv = [a for a in argv if not a.startswith(("--map", "--look=", "--picture=", "--reread=")) and a != "--cars"]
    if len(argv) == 4 and argv[0] == "watch":
        g = Ground(sitefile.load(argv[1]))
        look = None
        if model:
            from .look import Look  # not the standard library alone: only for who asks
            look = Look(argv[2], model[0], g.set)
        watch.run(g, argv[2], argv[3], skip, listen and (listen[0][0] or "127.0.0.1", int(listen[0][2])), names, cars, look, picture[0] if picture else None, again[0] if again else None)
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
