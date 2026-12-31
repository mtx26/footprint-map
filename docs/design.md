# Design

## Goal

On a plan of the grounds, live:

- one dot per person, moving; a solid line where a camera sees them, a dotted line where the way is estimated;
- a circle that grows as the position gets less certain;
- the same person kept from one camera to the next, with a name when Frigate recognised the face.

Then, on the same base: a journal of the day's visits, and later one alert per visit.

## Scope

| In | Out |
|---|---|
| Outdoors, on the ground the cameras see and between them | The way inside a building: only the door in and the door out are recorded |
| People detected by Frigate; cars too, when it tracks them | Detection itself, recording, face recognition: Frigate's |
| Positions and times | Images: none is stored. A few are read for the colour of a parked car, of which three numbers are kept, and, only when asked for, those of people followed, to tell them apart |
| Recognising a person by time, place and walking speed; between two people together, by [how they look](#who-is-who-by-how-they-look), when asked for | Knowing someone again by appearance, from one visit to another |

## What a trial on real tracks showed

Ten days of recorded tracks from three cameras, replayed offline. These figures size the design; they are one site's, not a promise.

| Finding | Consequence |
|---|---|
| 85 to 97 % of positions fall on walkable ground the camera sees; the rest is 0.2 to 1.4 m away | Positions are usable; a position off the ground is moved to the closest place the camera really sees |
| A third of the tracks restart at the same place within 30 s: Frigate drops a track after 5 s without detection | Joining the pieces within one camera comes before linking cameras |
| Half of the tracks overlap another one in time | Several people at once is the ordinary case |
| Extending the last speed is worse than "has not moved" after 2 s | No straight-line prediction: the estimated way follows the walkable ground |
| Two cameras seeing one person agree on the direction (2°) and disagree on the distance (6 m) beyond 15 m | When two cameras see a person, the closest one gives the position |
| A way between two cameras was found for every real chain; two thirds at walking pace | The ground model works on real tracks; the rest needs ground truth to judge |
| Finding a way takes over a second | Too slow for live use as it is: see [Open points](#open-points) |

## Pipeline

```mermaid
flowchart LR
    F[Frigate<br>tracked objects] --> P[Position<br>feet in the image → plan]
    S[(Site file<br>ground, doors, cameras)] --> P
    P --> M[Smooth<br>position + uncertainty]
    M --> J[Join<br>pieces of one camera]
    J --> L[Link<br>camera to camera]
    S --> L
    L --> D[Doors<br>in and out of buildings]
    D --> V[Visits]
    V --> O1[Journal]
    V --> O2[Live state<br>→ Home Assistant]
```

| Stage | Does | Method | Settings (default) |
|---|---|---|---|
| Position | Bottom centre of the box → point of the plan, moved to the closest walkable place this camera sees | Pinhole model per camera; ground grid | farthest distance trusted per camera |
| Smooth | Steady position, pace and a radius of uncertainty | Constant-velocity Kalman filter, as a navigator's: place and pace told together, then a pass back from the last sighting (Rauch, Tung and Striebel); a few lines, no dependency | measurement noise (`sighting_noise_m`), how fast a walker changes pace (`pace_change_m_s2`) |
| Join | Same camera: a track that starts near where another ended, shortly after, is the same person | Time and distance gate; best overall match when several fit | 30 s, 3 m |
| Link | Other camera: possible if a walkable way fits the elapsed time | Shortest way on the ground grid; speed gate; best overall match | walk 1.3 m/s, never above 5 m/s, 120 s |
| Doors | A person lost within reach of a door went in; one who appears at a door came out | Distance along the ground to each door | 3 m |
| Visits | Tracks, estimated ways and doors of one person, from first to last sighting, standing still too: a path in Frigate grows only when someone moves, the boxes tell how long they stood | — | end after 120 s unseen outdoors |

As built: `engine.py` (position, join, link, doors, visits, journal, the filter) and `watch.py` (live). Differences from the table above, found on real tracks:

- **Join and link are one choice.** Every way a track can continue another (same camera within the join gates, another camera by a walkable way, two cameras at once) is a candidate with a cost in metres; the pairs are chosen together.
- **Gone away.** A space marked `away` (the street beyond a gate) is as a home for this: who walks to a gate that leads there, or is lost in front of it, left; the live map takes them off after `indoors_seconds` and who comes later is another visit. An unmarked space keeps a gate ordinary: who is lost there may come back. Seen in such a space after their last place on the grounds (also too far to be placed), a person left by the gate to it closest to that place; nobody is followed there.
- **Come out of a home.** A track that starts coming out of a home (at its door, sure) is someone new, unless the one lost before can have walked there: at a walking pace (`stroll_speed_m_s`), or with somewhere on the way to wait unseen (ground no camera sees, or the shed at whose door they were lost). A way all in view, walked slower than a slow walk, was not walked: a camera would have seen them standing. Not so when they were lost at that very door: busy there, lost and found again. Someone lost going in by one door of a home and someone found coming out by another are two visits, however long the walk between the doors.
- **Gone in a home.** An enclosed space marked `home` ends the following of who goes in: no way is estimated through it, and a person lost walking to one of its doors (their walk leads closer to it by more than a sighting can err, or they are lost in front of it, within `door_front_m`, whatever their walk; busy farther from a door is not through it. The walk is told by the sightings whose feet were seen, over the pieces Frigate cut it into: a place guessed under the image tells no direction) is the same as one seen again elsewhere only if they are seen no later than a slow walk there takes (`stroll_speed_m_s`): they walked on past the door. Later, they went in, and who is seen is another visit. Another enclosed space (a shed, a greenhouse) is gone through: in by a door, out by a door, one visit.
- **Tracked twice.** A track that lives inside another one at the same place is the same person: Frigate starts a new track before dropping the lost one, and two cameras can see one person at once. One camera gives one person a second track at the place of the first: two tracks of one camera placed at the same moments at two places of its image (`same_place_share` of its width apart, at the median) are two people, however close on the ground and however short the time they share. They are neither merged, nor joined, nor left in one visit by way of a third. And a track last seen beyond a gate, in a space marked `away`, is not followed on: nobody after is them. Two people seen at once when they are lost, or when they are found, cannot always be told apart by where they are: when giving each the continuation of the other would cost about the same (within twice `sighting_noise_m`), or when one of them has none and could as well take it, the links are taken away. Better a visit cut than two people swapped. How they look can settle it: see [Who is who by how they look](#who-is-who-by-how-they-look).
- **A way through a building** is chosen only when clearly shorter (`door_cost_m` per door), or when no outdoor way fits the time.
- **Seen through a window**: a position inside a building is left out.
- **Live** reads Frigate's HTTP API every `poll_seconds` instead of MQTT: the standard library has no MQTT client, and the tracked objects carry their whole path. It also listens to Frigate's WebSocket (`/ws`), the only place where the whole box of a person is told at each moment. Cut off, it tries again after `listen_again_seconds`; meanwhile feet under the image are placed halfway. While a person is unseen, their dot stays where they were last seen and its circle grows; the estimated way is drawn once they are seen again.

"Best overall match" is the assignment problem (Hungarian method): with two people lost and two found, the pairs are chosen together, not one after the other.

### Who is who by how they look

`watch --look=MODEL` compares how people look in two cases: where the engine is about to cut a visit because places do not tell two people apart, and where two people passed one another on one camera, to see whether the detector exchanged their tracks. Off unless asked for.

- **The pairings are compared with each other**, never one distance with a threshold: two images of one person can be as unlike as two people. The pairing whose images are more alike is taken when it is clear: by `look_margin` within one camera, by `look_margin_cameras` between two, whose light and side differ. Unclear, without an image, or with an infrared one, the visit is cut, as without the model.
- **It never makes a way possible**: only links that already fit the ground and the time are exchanged.
- **Two tracks exchanged** (`cross.py`). When two people hide one another, a detector can go on with each on the track of the other: from there on both names and both ways are wrong, and no place tells it. While someone is followed, the live image of their camera is read every `cross_look_seconds`, and everyone in it is noted as they look, where Frigate placed them last. Frigate holds who left some seconds more: once it tells they are gone, what was noted after it last saw them is dropped, since it shows the ground where they were. Around each moment two people touched in the image, or one of the two tracks began or ended, the looks before and after are compared, at most `cross_most_images` of each, within `cross_seconds`, without those hidden by more than `cross_hidden_share`. The tracks were exchanged when each is more like themselves by `cross_margin` with what follows swapped, look by look but for a share of them (`cross_odd_share`: a track that goes back and forth between two people is on neither), and the two are unlike enough (`cross_apart`): under that, it may be one person followed twice. What follows is then given back to the right one, before anything else looks at the tracks: the map, the ways, the doors and the journal. In doubt, nothing changes.
- **A name goes with whom it was read on.** One read before the exchange stays, one read after goes to the other track. Not known when (it was there when the watch started), or within `cross_name_seconds` after the exchange, it is taken away: better nobody's than the wrong one's. The snapshot of an exchanged track may be of either person: it no longer compares them.
- **What this does not see:** an exchange with someone Frigate never followed beside, two people dressed alike, an infrared image, and what happened before the watch started. An exchange is seen once `cross_images` images of each follow it: until then, a second or two, the map shows it.
- **Nothing is kept.** The images are read in memory, the snapshot Frigate holds of each of these people as those of the moment; the vectors made of them are forgotten with the track, never written nor sent. While someone is tracked, their snapshot gets better: it is read again every `look_again_seconds`.
- **The model** is `person-reidentification-retail-0286` (Open Model Zoo, Apache 2.0), run on the processor by OpenVINO. The program stays on the standard library alone; the model and its packages are in a second image, tagged `-look`, about 270 MB larger. It takes more memory: 225 MB in all measured in service, for about 40 without it. While someone is followed, looking at them live takes some 11 % of one processor core for one person and 32 % for four, and 20 MB.
- **Measured** on ten days of one real site: 5 visits of 277 cut in doubt were joined, all five to the right person as seen on the images, two of them against what the places alone leaned to; nobody mixed, no judged passage lost. The margins were set on other passages, few and of few people. Between two cameras most doubts stay: one snapshot of each is seldom clear enough. By night it says nothing. On 46 replays of the recordings of one real site through the tracker of Frigate, 30 of them at a lower rate that makes it exchange more: with the end of each track told 5 s late as it is live: 19 exchanges put right, none seen to be false on the images, one of them perhaps between two tracks of one person (34 before the ground left behind was dropped, most of the others made up of it); some 20 other changes of person within a track were left as they were, mostly because the other one was told too late, or not at all. The settings were chosen on these replays. The colours of the clothes alone were tried in place of the model: at settings that find as many, a third are others. `replay` and `rehearse` do not use it.

## A followed person

```mermaid
stateDiagram-v2
    [*] --> Seen: first sighting
    Seen --> Estimated: no camera sees them
    Estimated --> Seen: sighting that fits (time, way, speed)
    Estimated --> Indoors: lost within reach of a door
    Indoors --> Seen: appears at a door of that building
    Estimated --> Gone: left by a gate, or unseen too long
    Indoors --> Gone: unseen too long
    Gone --> [*]
```

While `Estimated`, the dot moves along the likeliest way at walking speed and its circle grows. `Indoors` shows the door, not a position.

## Data

```mermaid
classDiagram
    class Sighting { camera; time; x; y; radius_m; frigate_id }
    class Track { camera; sightings }
    class Leg { kind: seen | estimated; points; from_time; to_time }
    class DoorEvent { door; direction: in | out; time }
    class Visit { id; name; started; ended; legs; doors }
    Track "1" o-- "many" Sighting
    Visit "1" o-- "many" Leg
    Visit "1" o-- "many" DoorEvent
    Leg ..> Track : a seen leg is one or more joined tracks
```

### Site file

One file describes a site, and it is the only one a person changes: the plan, drawn as the site is. Nothing about a site is in the code. The walking model is never saved: the engine and the editor compute it from the plan with the same function (`walk.model`), so a correction stays on the element it corrects.

| Part | Content |
|---|---|
| `extent`, `background` | Size of the site in metres; where the background image sits (the image itself is not in the file) |
| `settings` | Any setting that differs from its default (`site.SETTINGS`) |
| `elements` | What is drawn: what it does to someone walking (`does`), how it looks (`look`), what it is (`thing`), its shape, its corrections (`fix`), and for an enclosed space `home`: who goes in is no longer followed, and `roof`: how the live map draws it |
| `openings` | Doors and gates: a point and a width; each sets itself on the closest line |
| `spaces` | A named point in each outdoor space (street, garden): the ground is split from them |
| `cameras` | Position, direction, tilt, focal length, height, image size, range, the points clicked to fit them, `lens` (`cylinder` for a camera that draws its image on a cylinder, `fisheye` for one that draws angles), `centre` (the pixel behind the middle of the lens, for an image cropped to one side), `along` (pixels clicked on something that lies along a line of the plan, with that line), `distortion` and the `lines` clicked along straight things to measure it (how much a wide lens bends the image towards its edges: 0 for none, negative for the usual barrel), and `frigate`: the name of the camera in Frigate when it is not the identifier |

A shape is a list of points, or a rectangle or an ellipse given by its centre, length, width and angle. Identifiers are unique in the whole file. Unknown keys are refused.

### From the plan to the walking model

An element is chosen by what it does; its look never changes the walk (`site.LOOKS`: building, wood, wire mesh, leaves, grass, gravel, gravel_dark, paving, water, earth, asphalt, concrete, setts, stone, steps (round stepping stones, left then right, on whatever is under them), logs, crops, metal, glass, tarp, invisible). Not sure of a material: take the general one, `paving` for a hard ground, `wood` or `building` for what stands. An area nobody crosses, or to go around, can also say what it is (`thing`), for the live map alone.

| `does` | Becomes | Hides the view of a camera |
|---|---|---|
| `enclosed`: enclosed space | A closed outline, and a place noted as indoors: only the way in and out is recorded | Yes |
| `line`: line nobody crosses | The same line | Yes |
| `closed`: area nobody crosses | Closed, widened by half the width of a person | Yes |
| `go_around`: area to go around | Stepped over when narrower than a stride (`stride_m`, 0.8 m), closed otherwise | No |
| `covered`: covered area | Walkable; only the posts at its corners stop | No |
| `ground` | Nothing: it is drawn only | No |
| `movable`: movable area | Nothing: what stands there comes and goes | No |

- **Narrow** is the width of the largest circle that fits in the shape, so a long curved band is measured across, not along.
- **Where areas overlap, the most closed wins**: a ground drawn over a wide bed does not open it.
- **An opening** opens the closest line or outline within `opening_reach_m` and takes its angle. It never opens an area.
- **From the feet in the image to a place.** Three things set a sighting right before it is used. The known points of the camera take its error off the people seen near them: where the camera puts each point less where the point is, averaged with the inverse square of the distance in the image, the points closer than `correction_spread` of its width blended (each is itself known to a few decimetres only), at most `correction_max_m`; the plan is never bent, only the reading of the camera. Feet hidden by something (a parked car) are left out: the bottom of the box then sits on what hides them, and the person seems to leap away along the line of sight faster than `max_speed_m_s`, the places are dropped until the person is again where a walk could have led them from the last place their feet were seen. The plan says the same without a leap: every thing on it has a height (`height_m` of the element; else as tall as needed to hide the view for what hides it, `height_closed_m` or `height_go_around_m` for what one sees past), and a place whose line of sight passes through something taller than that line has its feet hidden (`Ground.hides`). A box that touches the bottom of the image (`feet_edge_px`) has its feet under it: the person is on that line of sight, between the camera and the lowest ground it sees. Their head says where, when it is in the image: the top of their whole box, at most `head_seconds` from the sighting, `person_height_m` above the ground. Someone taller comes out too far, but never beyond that lowest ground, where their feet would show; a child or someone crouching comes out too close to the camera. Without a head, halfway. Such places are left out, unless the feet of that person were never seen: a rough place is better than no passage. And a place computed in an obstacle goes back onto ground the camera sees, a move along its line of sight counting less than one across it, by the distance over the height of the camera.
- **The head says where, not who nor which door.** On ten real days of one site, the 439 places that can be judged against feet seen within 1.5 s are 0.81 m off with the head (median; 1.71 m nine times in ten) against 1.53 m halfway (2.18 m); for a person seen whole the feet stay better, head and feet disagreeing with the distance. Yet links and doors are still decided from halfway. Tried and dropped: deciding them from the head. The journal then lost judged passages (41 of 43 right became 37 or 38), and on frames five of the seven situations it changed were made wrong, among them two people seen together swapped.
- **Feet behind a parked car.** Seen over a car, or over its open door, the bottom of the box is on the car: read as feet, it is metres behind the person. Where the cars stand is known ([Cars](#cars)): when the body of one is on the line of sight to the feet (the block a car is placed by: round corners, narrower at the roof, whose edge is a little lower than its top), the person is shown where their head says. A head that would be in front of that car is of someone sitting in it or bending over it: they are shown in it. Feet seen just over the roof, by someone farther away, are in sight and stay where they are; behind a car much taller than `car_height_m`, hidden feet can be taken for these. Links and doors are decided without it, as above. It needs `--cars` and the whole boxes; the visits already in the journal stay as they were written.
- **Feet behind a fence.** Seen over something of the plan lower than they are (`height_m`), a person shows their head and chest, and the bottom of the box is on that thing: read as feet, it is metres farther, often in the street beyond it. They are placed where their head says, from the first ground whose feet that thing hides to the ground seen at the bottom of the box. It is a place guessed, as under the image: it does not choose a door by itself. It needs the whole boxes. A few pixels of the head are metres there, and so is someone much taller or smaller than `person_height_m`.
- **Come or gone with what is parked.** First or last seen with no door in reach, within `vehicle_reach_m` of a `movable` area, a person came or left with what stands there: the journal says so by the name of the area, and the live map takes them off after `indoors_seconds`, as one gone in a home. Where the cars are followed ([Cars](#cars)), they tell more than the area:
  - next to a car that had just stopped, or that left just after (`vehicle_reach_m`, `scene_seconds`), a person came or left with it, even in front of a door and even where the car sticks out of the area drawn for it;
  - among what is parked, they came or left with it only when a car of that area stopped, or left, within `link_seconds`. One that stays there tells nothing: people walk past it. The area is then not told, and a door round a corner can be.

  - lost beside a car (`vehicle_reach_m`) that then left the site, at most `link_seconds` later, they left with it: their visit ends there, and who is found once it is out is another visit, be it the same person back. Found before it is out, they had stood behind it, and the visit goes on. Two people lost beside it are both in it.

  Someone who sits in a car for longer than that before it leaves is not told as gone with it. A visit is written once: a car that leaves after that does not change it.
- **A door round a corner.** People are lost before a door whose front no camera sees well: hidden, or seen only through a glazed building (`Ground.clear` is the ground seen otherwise). With no door in reach and nothing parked there, such a door is told when the part of the way to it that a camera does see well is within `door_reach_m`, the whole way within twice that: on the rest, nobody would have been seen. Where the ground seen well ends is worked out from the camera, and one placed a few centimetres aside moves it by decimetres: that limit gives way by what `place_doubt_deg` of the sight of the camera covers on the ground where the person is, a few centimetres close by, a metre or more far away. By as much, a door in plain view that only their walk leads to must be within `door_reach_m` for them to be gone through it for sure; short of that it is told as likely, and who is found after can still be them. A door in plain view keeps the plain reach: they would have been seen going there.
- **A way out hidden by a fence.** Behind a fence lower than they are, people show their head alone and are often not told of: someone on the way to a gate along it is lost before it, next to another door, and someone who comes by that gate is found there. A door or gate farther than the one in reach, up to `door_behind_m`, is then the likely one when a camera sees people on the way to it but not their feet, when no more of that way than `door_reach_m` is seen feet and all, and when their walk, over about a second or since the sighting before, led to it (or came from it) more than to the door in reach, by more than two sightings can err (twice `sighting_noise_m`). It is told as likely, never sure: nobody was seen at it. Short of that the door in reach stays: a person found or lost at one place, with no walk to tell, can still be given the wrong one. On ten days of one site read on the images, 15 of the 27 ends wrongly given to the door in reach were set right, and none of the 28 rightly given to it was lost. Tried and dropped: telling such a way out where no door is in reach (it took the place of doors round a corner), and counting ground no camera sees at all as a way hidden.
- **Lost at a door of a home no camera sees well**, a person is off the live map after `indoors_seconds`, though the door is told as likely only: standing there they could not be seen. Next to a door in plain view, they stay unless they walked to it. The links are not touched.
- **No door where a visit is cut in doubt.** Two people who cannot be told apart went on: the pieces cut off neither went in nor came out there, unless they were seen right in front of a door (`door_front_m`) and not only walking past it.
- **Among what is parked, a door in reach comes first.** Tried and dropped: telling the cars instead when no walk leads to the door or from it. On frames, 5 of the 8 ends it changed were people going in or out by the door.
- **A place guessed does not choose a door by itself.** With the feet under the image, the person is somewhere on the line of sight through the place guessed. A door that line passes through (within `passage_side_m`) is the door, and they went through it. Otherwise the doors within reach of the line are the possible ones: one alone is told as the likely door, not as gone through; several are none, unless the walk tells. A door their walk leads away from, by more than `sighting_noise_m`, is not the one, unless they were lost right in front of it (`door_front_m`).
- **A way drawn starts and ends at its door.** When a visit is believed to have come out by a door or gone in by one, the map draws it from that door and to it, around what cannot be walked: a stretch in dots, as a way estimated, for no camera saw it. A drawing only: the places seen, the journal, what is learned and the measures are left as they are; a door only likely is not drawn to.
- **A door is looked for along the walk.** A camera tells of a person a moment after they came out of a door and loses them a moment before they go in: they are already a few metres from it. The door within `door_reach_m` of the first or last sighting is taken; failing that, the one within reach of where their walk leads, `detect_seconds` earlier or later, no farther than the wall or the door in the way. Someone found whose walk, over the `detect_seconds` before, passed within `door_front_m` of a door came out by it, wherever exactly they were first seen: out of the door and along the wall, their walk led back overshoots the door, and the distance of the first sighting alone would tell a few centimetres one way or the other.
- **What a camera sees is a person, not the ground.** A cell counts as seen when a head there shows over what stands in between: behind a crate the person is seen, feet hidden; behind a wall, not at all.
- **A camera is fitted on two things.** The points clicked on its image and on the plan hold its direction. The people it saw hold its tilt, height and focal length, which a few points on the ground cannot tell apart: near or far, a person must come out about `person_height_m` tall. A wide lens also bends the image towards its edges: straight things clicked in the image give that bend (`distortion`). With six points or more, the fit finds the bend with the rest, on the points and on those straight things together; the straight things weigh the most, because they show the lens alone, where the points also carry what is wrong in the plan. The bend divides the distance to the centre of the image (the division model), which holds to the edges of a wide lens. With six points or more, the points command over the first guess: the plan must lie on the image where someone clicked. The people keep their say: a fit that makes them three metres tall has followed a wrong point of the plan. With eight or more, the fit also moves the camera on the plan, held softly within `camera_move_m` (0.5 m) of where it was put: a camera drawn half a metre off sends the far end of its image to one side, which no direction, tilt or lens makes up for. The plan itself is never bent. A camera may also be held by lines of the plan (`along`): a pixel clicked at the foot of a wall or of a fence must fall on the line of that wall or fence, though nobody knows where along it. Walls and fences are long and sure, where known points are few. Many wide cameras straighten their own lens and give an image drawn on a cylinder: upright things stay straight, level ones bow, which no bend round the centre describes. `lens: "cylinder"` on a camera says so; the radius of the cylinder is its focal length, which the straight things then hold.
- **A camera drawn on the wall that carries it** (no farther than `camera_reach_m`) is set on it and looks from `camera_clearance_m` in front of it, on the side it looks at: a real camera stands out of its wall and sees along it. Whether feet are hidden is judged on the line of sight from where it is drawn, the place its image was fitted from: that line is moved out only where it is still in the wall. Close to a fence, those few decimetres would hide feet the image shows. The live map draws cameras close to a wall (`camera_drawn_reach_m`) all alike, against it and `camera_drawn_out_m` in front of it: a drawing only, for the place an image is fitted from and the outline of a building are both good to a few decimetres, no better.
- **Corrections**, kept in `fix` on the element: `walk` (`closed`, `step_over` or `free`) and `see_through` (true or false). An opening can be given its `angle_deg`. Without them everything is automatic.
- **Something that is not on the drawing** (a step, a ditch) is an element whose look is `invisible`.
- **Reported**, in English and French: an opening with no line close to it or that does not join two named spaces, spaces open to each other through a gap, a space with nowhere to stand, a camera that sees nothing.

```mermaid
flowchart LR
    F[(site.json<br>the drawn plan)] --> W[walk.model<br>what each element becomes, and why]
    W --> G[Ground<br>grid, places, views, ways]
    G --> E[Engine]
    G --> S[Editor, screen 2:<br>the result, to check and correct]
    S -- corrections on the elements --> F
```

## Site editor

A local tool to draw a site and calibrate its cameras, whose only product is the site file. Three screens, in the order of the work:

| Screen | What the person does | What the editor does |
|---|---|---|
| 1 Plan | Opens an aerial photo or a drawn plan and gives its scale; draws the site as it is: enclosed spaces, lines, areas, grounds; puts the openings and names the outdoor spaces | Draws a readable plan; snaps points to existing ones; exports the plan as SVG |
| 2 Walking | Looks at what the plan became; clicks an element to see why; corrects it if needed; tries a way between two points | Shows where a person can walk, what is stepped over, the openings and what each camera sees, as the engine computes them; lists the corrections and what is wrong |
| 3 Cameras | Places each camera Frigate knows, takes one of its images from Frigate (the latest, or one of a moment when nothing is in the way), clicks straight things in the image, then the same ground points on the image and on the plan | Measures the bend of the lens from the straight things, fits the camera, shows the error of each point in metres and the ground it sees, and draws the plan over the image as the camera should see it: fitted right, the lines of the plan lie on the things of the image |

Every change can be undone. Save writes the site file, one element per line, and refuses one the engine could not read.

Choices:

- **One implementation.** The editor is a local web page served by the program itself (`footprint-map edit site.json`). The walking model, the camera fit, the ways and the checks are computed by the engine's own code, not written a second time in the page: what the editor shows is what the engine will do.
- **Compatible by construction.** One function says whether a site file is readable (`site.errors`): the editor saves through it, the engine loads through it. The invented site of `examples/` is a file the editor writes, opened by the tests.
- **Local.** No account, no outside service: the page talks to the program on the same machine only. Photos and camera images stay where they are; the site file holds positions, not pictures.
- **Named by what things do.** The editor offers an enclosed space, a line nobody crosses, an area to go around, not a wall, a hedge or a flower bed: what a thing is called on one site does not matter, what it does to someone walking does. Its help gives examples.
- **Draw first, then check.** The plan is drawn as the site is, and the walking model is derived from it: nobody has to think like the engine while drawing, and the plan stays readable.

### Inputs and outputs

| | Offline | Live |
|---|---|---|
| In | Export of Frigate's tracked objects (their recorded path), the boxes a watch kept | Frigate's list of tracked objects, and its WebSocket for the whole boxes |
| Out | Journal file; images for checking | Live state, live map, journal |

The exact Frigate fields are to be read in its documentation at milestone 3, not from memory.

## How it is checked

| Level | Proves | Does not prove |
|---|---|---|
| Unit tests on the invented site of `examples/` and invented walks | The logic | Anything about real tracks |
| Replay of exported real tracks, kept outside this repository | Behaviour on real data | That a link is right |
| Visits judged right or wrong by a person, on images | Join and link error rates | Long-term stability |
| Live, observing only | Timing and load | — |

Error rates to report: pieces wrongly joined, pieces left apart, people swapped, wrong door.

## Live map

`watch --map=[HOST:]PORT` serves one page: the plan, drawn from the site file as the editor draws it, and on it each person on the site now.

- **The map moves by itself.** It comes closer to who is there, or to a car that moves or carries someone, never to less than `map_closest_m` across, and holds still while everyone stays well inside. Nobody there: the whole grounds, without what lies beyond a gate (spaces marked `away`). Two fingers, a double tap or the mouse take it over; then one finger or the wheel moves it too, instead of scrolling the page around it. A button gives it back, and shows the whole grounds when it was not taken. Keyboard: arrows, `+`, `-`, Escape.
- **Each thing of the plan is drawn as what it is**, from its `look`, what it `does` and its form alone: a roof on an enclosed area of four sides (two slopes for wood, four for a building, unless its `roof` says otherwise), a tree for round leaves and a hedge for the others, the posts of a fence, slabs and planks along the longest side, a planter for closed earth, a bed in flower for earth to go around, a pool for closed water and a pond with its stones for water to go around, a stump for round `logs`. What stands casts a shadow; ground mostly beyond a gate (a space marked `away`) steps back. Each material has a texture of its own, told from the others by its form and not its colour alone. It is drawn by code, in metres, so it keeps its place when the map moves; the small details are left out from afar and the joints drawn wider. The small plans of past visits keep the colours without the textures.
- **An object is drawn as what it is** when its `thing` says so: `table`, `chair`, `armchair`, `bench`, `swing_seat`, `barbecue`, `hot_tub`, `chest`, `compost`, `cabinet`, `mailbox`, `shed`, `tunnel`, `statue`, `conifer`, `fruit_tree`. It keeps its size, its place and its `look`; a chair or an armchair turns to the closest table, up to 3 m.
- **A tree is drawn on the ground as wide as its trunk**, which is all the walk needs. Its optional `crown`, a shape written as that of any element, adds its foliage where it is, seldom centred on the trunk: drawn over the rest, seen through, under the people. The editor keeps it and does not show it: a tree moved there leaves its foliage behind.
- **A car has a front and a back** when it comes with `nose_deg` (0 to 360, where its front points): windscreen and white lamps in front, red lamps behind. Without it, it is drawn the same at both ends: no front is made up.
- **A picture instead of the shapes**: with `watch --picture=FILE` (`.webp`, `.png` or `.jpg`), the map and the small plans of past visits show that picture, made with any tool: a drawing, a rendering in 3D, an aerial image. It is the site seen from right above, straight, and covers its `extent` exactly, whatever its size in pixels: 40 pixels a metre are enough for a garden. It is a drawing only: people are still followed with the shapes of the site file, which still name each place, and the doors, the cameras, the people and the cars are drawn over it. It is sent with the plan each time a map is opened, so keep it under a megabyte. A dark dashboard shows it darker. A picture the browser cannot read is left out, and the shapes are back.
- **Layers**: the plan, and what moves on it. The plan is one picture, made of lines, not hundreds of pieces the browser goes through for each image. Someone walking does not draw it again, and while the view moves it is slid and stretched, never drawn again: past its edges the whole site shows, drawn once and coarser. It is sharp again once the view rests and no finger holds it. Drawing it takes ten times longer than sliding it, which a slow tablet cannot do in the middle of a gesture.
- **The roof of an enclosed space** can be told as it is, by hand in the site file. It is a drawing: the walk, the views of the cameras and the places are the same with it. Its `form` is `flat`, `lean` (one slope), `gable` (two) or `hip` (four); `cover` is `slate`, `shingle`, `glass`, `sheet` or `tarp`; `angle_deg` is the direction of the ridge, or where a `lean` one goes down (left out: along the longest side); `over` is the rectangle it covers when it is not the whole space; `panels` are rectangles of solar panels. The editor keeps this setting and does not show it: a building moved there leaves its `over` and `panels` behind.

```json
"roof": {"form": "gable", "cover": "slate", "panels": [{"form": "rectangle", "x": 15, "y": 12.5, "length_m": 6, "width_m": 1.7, "angle_deg": 0}]}
```

- **A mark per person**, of the same size on the screen at any zoom, with their name when Frigate gave one. It is drawn two looks late (`poll_seconds`), on a clock that never steps back, and walks, without stopping between two looks, the places where the person was seen and the ways estimated between them, at their pace. It never leaps: seen again after it had waited at their last known place, it goes back to that moment and runs what is now known, fast; whatever else changes, it glides, at most three times `max_speed_m_s`.
- **Their trail**: a solid line where a camera saw them, a dotted line where the way is estimated.
- **One line, steadied both ways.** Each place seen is set right by those before and after it, so the line does not run on past a turn, and it bends as the pace says, one point every `drawn_step_m`, where nothing closed is in the way. How much it is steadied is `drawn_noise_m`, less than `sighting_noise_m`: most of the error of a camera is the same from one sighting to the next, and moves the line without bending it. A way estimated starts and ends where the lines next to it do. On five days of one site, against the feet read again on the recordings by a better detector four times a second, the line is as close as before to where people walked (0.19 m, 136 tracks), and a little closer at each moment (0.51 m instead of 0.53 m); it turns back on itself 116 times instead of 169, and the 23 breaks of 0.3 m or more between a solid line and a dotted one are gone. Two pieces of one passage that do not touch are joined by a way in dots too: on the same days, 52 gaps of 0.3 m or more were left there, none now. Steadied more (0.2 m and over), it moved away from the first and last places. A drawing only: links, doors and the journal keep the places seen.
- **Nothing drawn goes through what cannot be walked**: that is what the plan is for. A place steadied into a wall goes back onto the ground; between two places with something closed on the line, and between two pieces of a passage joined across it, the way is drawn around on the ground. The way of someone gone in by a door goes on to that door and touches it. The same with the cars that were parked at that time, live and in past visits: a way goes around them, someone placed in the side of one (`car_side_m`) is drawn beside it, and someone placed deeper sits in it. A car is no wall, though: its place and that of a person are each some decimetres off, so a gap narrower than a person is taken rather than a long way round, a way that would become much longer is left as it was, and neither the links, the doors nor the journal look at the cars for it.
- **Unseen**: the dot fades and its circle of uncertainty grows from the moment of the last place, even while Frigate still holds the track: fast at first (`drift_m_s`, as fast as people leave an image) up to `doubt_reach_m`, then slowly (`doubt_drift_m_s`); measured, people are seen again within a few metres of where they were lost however long after. Someone Frigate holds with no sighting at all stands still: their circle is what a camera's placing is worth (`join_distance_m`). Not when Frigate says that the picture of that camera comes late or with gaps (its `connection_quality`, `poor` or `unusable`): it counts images to drop a track, and holds it as long as none comes. They are then shown as unseen since their last place. They can be anywhere in it. Lost next to a gate, it also names the gate.
- **Supposed way**: the journal teaches the ways taken between two sightings. When the people lost at a place most often took the same way from there (`habit_times` times at least, `habit_share` of them, lost within `habit_reach_m`, arriving within `habit_arrival_m` of each other), an unseen person's dot walks that way at its ordinary duration, drawn in fine dots with how often it was taken. Past the longest that way ever took (times `habit_late`), it is no longer believed: the dot is back where the person was last seen, in its circle. It is a guess, and not a proven one: on ten real days of one site rehearsed, counting every time a person was not placed for 3 s or more, the dot that walked a supposed way was 0.16 m closer to where they were seen again than a dot left in place (66 times; 95 %: 0.76 m closer to 0.46 m farther). Tried and not kept, for want of a gain on that measure: counting among the losses those seen again where they were lost and only those still unseen after as long (0.36 m farther, 16 times); choosing by the direction of the walk (the next place is told right 67 % of the times with it, 69 % without); going on straight (see Smooth). Left out earlier, for no gain or a loss: where they came from, the hour, recent visits counting more, and the place where past people were at the same delay.
- **A home** is tinted in a colour of its own on the walking screen of the editor. On the map it looks as any building.
- **Gone in**: a person lost next to a door of a building for `indoors_seconds` leaves the map: indoors nobody is followed. Their visit stays open, and they are back on the map if they come out soon enough.
- **Under the plan** (beside it on a wide screen): one line per person, with the smallest named area of the plan they are in and for how long they have been there. Nobody there: the last visit.
- **Past visits**: a small plan per scene, by day, as far back as the journal goes (`keep_days`). A scene is what happened at the same time: visits and passages of cars that overlap, and who was first seen beside a car (`vehicle_reach_m`) at most `scene_seconds` after it stopped, or last seen there at most `link_seconds` before it left. Those last seen beside a car that left are told with it, and it carries their names when it is played again (without a name, "someone"); of the others it tells where they were, not that they were in the car. The page counts them, as many people as were there at once. Visits merely close in the day are not joined, and a scene lasts `scene_max_seconds` at most, unless one visit alone is longer. It is made when shown, the journal does not change. Touched, a scene is played again on one clock, along the places and at the times the journal holds, in `replay_seconds` at most (a car on its way no faster than `replay_car_times` its pace, so longer then), with a slider: each person and car appears at their first moment and leaves at their last, those of another scene there meanwhile too. The cars that came in and left are among them ([Cars](#cars)), and those parked at that time stand at their place. Three buttons show all the scenes, those with people or those with cars; without cars, they are not there. `GET /api/journal[?before=SECONDS]` gives `journal_visits` visits at most, with what is known of the cars back to the last one given (`cars`; `more_cars`: some came or left before), a scene never cut between two answers (`scene`), and waits no longer than `journal_seconds` for their drawing, which goes on meanwhile; the page asks for the rest. After a restart, all are to be drawn again, and one can take longer than the 10 s Home Assistant waits.
- **Recordings of the cameras**: in Home Assistant, a scene played again has a button for each recording that shows it, in the order of the way ([In Home Assistant](#in-home-assistant)). `clips` of the journal's answer tells which camera and when: for people, the camera of each piece of their visit, found from Frigate's tracks; for cars, whose passages keep no camera, those that see the places they went by. So older visits have them too. They start `clip_margin_seconds` before and end as long after; two of one camera no farther apart than `clip_join_seconds` are one, of `clip_seconds` at most.
- **Read only, no password.** The page reads the plan, the live state and the end of the journal, and can change nothing. It listens on this machine unless a host is given: the address decides who sees it. It answers only when asked by an address, or by a name given with `--map-name`: a page of another site cannot read the plan through a name that resolves here.

### Cars

`watch --cars` follows the cars, when Frigate tracks the label `car`. Off unless asked for: it takes one more label from what the watch already hears, and reads an image for the colour.

```mermaid
flowchart LR
    W[Frigate /ws<br>box of each car as it goes] --> P[Place<br>a block that fills the box]
    P --> H[Heading<br>the way it moves, else its parking area]
    H --> K[(cars.json)]
    H --> L[(cars.jsonl<br>came, left, stood)]
    K --> M[Live map]
    I[Frigate latest.png<br>read, not kept] -- three numbers --> K
    V[Visits] -- lost or found next to it --> K
```

- **Placed by a block, not by the bottom of the box**, which is the nearest corner of the car: a block of ordinary size (`car_length_m`, `car_width_m`, `car_height_m`) is moved on the ground until its outline in the image fills the box. Its corners are round, as those of a car: with square ones it reaches farther than the car does, and is put 0.2 to 0.3 m too far. Only the choice between the two sides of a parking area is made with square corners: on real boxes they tell them apart far more often. A box inside a bigger one is the same car, and two cars do not stand in one another (`car_same_m`). Nor does one stand in a `closed` thing of the plan: a detector takes a covered woodpile for a car, with a score as high as a real one. What would have more than `car_solid_share` of its body in such things is not a car, unless it was seen driving there; so a thing that is taken for a car has to be on the plan. A new box that ends on a parked car, closer to the camera than the place it would be given, is not placed either: an open tailgate shows over the roof, and a car behind has its wheels hidden. That one is placed once they are in sight. Two tracks of a camera told of during the same time at two places are two cars, whatever was thought before; a track of a part of a parked car that no other track tells of is that car.
- **Heading.** One box does not tell two headings at right angles apart. A car that moved is turned the way it went (over `car_turn_m`), and keeps that once parked `car_passage_m` or more from where it stood: nearer, a box that changes can have made it jump, and it is turned as before; a box cut by the side of the image tells no heading. One found already parked is turned the way that fills its boxes best, each image counting the more the clearer it is: a first guess made at night is corrected by better images, and by the first real move. On a rectangular `movable` area only its sides are tried (its length alone when it is longer than wide), elsewhere every 15 degrees: a car can be parked anywhere, no parking space has to be drawn.
- **Nose.** The way a car goes does not tell it: some back in. Its red rear lamps do, by day, on the images its colour is read from: at the end turned to the camera, red over `car_lamps_share` of it is the back, under a tenth of that the front. `car_nose_times` images a minute apart must agree. Seen from the side, a red car, or night: not told (`nose_deg` is null), and no front is drawn. Once known it follows the car as it turns and backs, and is read again where it parks.
- **The way it drives** (`drive.py`). The places measured are some decimetres off, more when a part of the car is hidden: joined by lines, they tremble. What is shown is the way of something with wheels, fitted to them: straight on, or in a bend no tighter than `car_radius_m`, the wheel turned little by little; a place farther than `car_stray_m` from it counts less and less. It backs only where that tells the places better than going on does, over `car_back_m` at least. Along it, the car never goes back otherwise, at a pace evened over `car_even_seconds`. It starts right where the car stood, turned as it stood, and ends right where it parked; its first and last times are those measured. The same way is shown live, played again and in the small plans. `cars.jsonl` keeps the places as measured: the way is computed when it is asked for, so older passages gain from it and it can be computed otherwise later.
- **Moved off** once farther than `car_moved_m` from its place, and farther at each of three looks: at night the box of a car that stands still changes from one look to the next, now the whole of it, now its front. Its place then jumps and comes back: how far it jumps is learnt from jumps that lasted two looks, and it must go farther than that to have moved off. That is forgotten after `car_shake_seconds`. Parked again after `car_still_seconds` at one place.
- **Known by its place, not by its track.** A detector hands the track of a parked car to the one beside it, for a blink by day, for hours at night. A track belongs to the parked car whose box it has now (`car_alike_share` of the two boxes in common), and what it told before of another one is left out. Two cars that stand at one place with one box are one.
- **Hidden in part.** Behind someone who loads it or gets in, only a piece of a parked car shows, and that piece, placed as a whole car, is metres away. A box within that of the parked car, smaller (`car_part_share`), with a side or the bottom still where it was (`car_edge_share`), does not move it. When all its sides move, it drives off. Nor does one box drawn around it and another parked car, or around the other one, whether or not it holds them whole: a box that lies on another parked car (`car_alike_share` of it) as this one's own never does tells nothing.
- **Lost.** A parked car stays `car_unseen_seconds`, hours: at night a dark one goes unseen that long, and one that leaves is seen to. One that stopped at a gate for less than `car_stop_seconds` and is seen no more drove on: it leaves the map after that time. One that moved, or had not parked yet, stays `car_lost_seconds`. Found again near, or as far as a car can have driven (`car_speed_m_s`), it is the same one. Beyond a gate to a space marked `away`, it leaves the map.
- **Getting in and out.** Someone lost within `vehicle_reach_m` of a parked car stays drawn where they were lost, for `link_seconds` at most; when that car moves off, they are in it and it carries their name. Someone found next to a parked car that people came in got out of it: which of them is not known, so no name is lent. The journal is not changed.
- **In the history** (`cars.jsonl`, apart from the journal, which holds people only: the version before still reads it, and cars teach no way). A passage goes between a gate to a space marked `away` (within `car_gate_m`) and a place on the site, `car_passage_m` apart at least: a box that changes, a car hidden by another, a new track or a restart do not go to a gate. A car that left its place and is last seen at a gate, for less than `car_stop_seconds`, left by it. In and out with a stop shorter than `car_stop_seconds` is one passage, and such a stop on the way (a gate to open) does not cut one in two; an arrival is thus told that long after the car stopped. Where each car stood, from when until when, is kept too. What is not told: a car that no camera saw at the gate, one first seen or lost farther from it (raise `car_gate_m`, to less than the distance of the nearest place where cars stand, when glare or a hedge hides the gate), a move on the site. Without a space marked `away`, no passage is told.
- **Colour.** The middle value of the lower half of its box, under the glass, from the image of the moment, by day: the middle one of `car_colour_times` images a minute apart, none of them from a camera that sees someone then, who may stand before the car. The map shows the first one meanwhile; an image too dark (`car_light`) or with no colour in it (infrared) is not used, and the car is grey meanwhile. In the shade a white car reads grey: it is the colour of the image, not of the paint. One same white car reads from 102 to 255 out of 255 by day, as a light grey one would: neither one image nor the white of its plate tells the two apart.
- `cars.json` keeps the cars known for the next start: places, times, colours, noses, and the names of who is in one. No plate is read.

Measured on recorded frames, not live: about 0.2 m off by day for a parked car, most often of one model, where the bottom of the box is 1.6 to 1.8 m off; cars followed between their place and the gate. The sample is small: a car moving at night and people getting in were not checked. The nose was right each time it was read by day; parked cars at night made no false passage. On ten recordings of one real site passed again through Frigate's tracker (155 min, most of them also used to find these rules), the map had exactly the cars parked there 98 % of the time, 89 % with the version before, and told the three departures, none before. A box that slides from one parked car to the next while people load them can still exchange the two.

What Frigate must be told so that cars add no alert and no description: `review.alerts.labels` and `review.detections.labels` limited to what they are for (cars are in the first by default, everything in the second), and `objects.genai.objects` likewise.

### For a script or an AI

The page of the editor talks to the program through a small HTTP interface, on the same machine only. A script or an AI can use it to do what a person does with the page:

| Call | Does |
|---|---|
| `GET /api/site`, `PUT /api/site` | Reads the site file, writes it (refused when the engine cannot read it) |
| `POST /api/check` `{site}` | What is wrong, where one can walk, what each camera sees |
| `GET /api/frigate` | The cameras Frigate knows, with the size of their image |
| `GET /api/frigate/NAME.jpg[?at=SECONDS]`, `GET /api/frigate/NAME/recorded` | An image of a camera, the latest or of a moment; the moments Frigate recorded |
| `GET /api/shot.svg?camera=ID[&at=][&x=&y=&w=]` | The image of a camera, the part asked for, with a grid numbered in pixels and the plan drawn over it as the saved site makes the camera see it: to read the place of a thing to the pixel, then to see whether the fit is right |
| `POST /api/straighten` `{lines, image}` | The bend of the lens from points along straight things |
| `POST /api/fit` `{camera, points[, settings]}` | The camera fitted on its points, and on the people Frigate saw when the editor knows Frigate |
| `POST /api/view` `{site, camera}`, `POST /api/ways` `{site, a, b}` | The plan as a camera sees it; the ways between two points |

### In Home Assistant

`custom_components/footprint_map` shows the live map as a card of a dashboard, wherever Home Assistant is reached, over HTTPS and away from home too.

```mermaid
flowchart LR
    P[Page of the map<br>in a sandbox] -- asks for its files --> C[Card]
    C -- as the user logged in --> H[Home Assistant<br>/api/footprint_map]
    H -- local network --> M[Live map<br>watch --map]
```

- **The map keeps no password and stays on the local network.** The browser asks Home Assistant only, which refuses who is not logged in and passes on four things: the page, the plan, what is live, the past visits. Any account of that Home Assistant can see them, not only its administrators: who came when, for `keep_days`.
- **The recordings come from Frigate's own integration**, when it is installed: the card asks it, with the login of the user, never Frigate itself. This opens nothing: whoever is logged in there can already ask for them. The map has no recording and no way to them, so its page alone in a browser, without a password, shows none.
  - Shown again, a scene first asks which moments Frigate kept, a short list. What it did not keep, or no longer has (`record` in its settings, often far less than `keep_days`), is told instead of a button, or its button is off.
  - A touch loads one recording, whole, and closes the one before; nothing is kept once closed. The map follows it at its real pace, to about a second: Frigate cuts at whole images. The slider moves both; moved out of the recording, it closes it. Another touch on the film enlarges it. It has no sound.
  - The device must play what the camera records: H.264 plays everywhere, H.265 not on every device; the button then says so.
- **Its colours are those of the dashboard**, light or dark: the card gives them to the page. Alone in a browser, the page follows the device.
- **The page runs in a sandbox**: it has neither the login nor the pages of Home Assistant, and can load nothing from the network nor send anything to it, nor leave for another address (Content-Security-Policy, its own and that of a page around it). The card asks for it, and stops when it is no longer shown.
- Install: copy the folder to `custom_components/` of the configuration of Home Assistant, restart it, add the integration « Footprint Map » and give the address of the map (`http://ADDRESS:PORT`, as in `--map`: an address, not a name). Then add the card:

```yaml
type: custom:footprint-map-card
height: 560  # pixels, 200 or more; this is the default
frigate: frigate  # the client_id of the mqtt settings of Frigate, for the recordings; this is the default
```

### Seeing and judging the live map without waiting

- `watch` keeps what the map showed at each look (`shown.jsonl`: where each dot was, places and times only).
- `watch` keeps the whole boxes it heard (`boxes.jsonl`: places in the image and times only). `replay` and `rehearse` read them with `--boxes=FILE`; without it, an export holds one box per person, that of its snapshot.
- What is written is kept `keep_days`, then forgotten, at the start and once a day: the journal, the cars, the boxes and what the map showed say who came when.
- `rehearse SITE EVENTS FOLDER` plays an export of Frigate's tracked objects look by look, as if it happened now: at each look, only what Frigate knew by then. It writes what `watch` would have written.
- `quality FOLDER` judges what was shown against what the journal knows afterwards: how far each dot was from the person while a camera saw them, while unseen between two sightings (the journal's place is then an estimate too), and how long a dot stayed after the last sighting. One measure owes nothing to an estimate: each time a person was not placed for `quality_gap_seconds` or more between two sightings, by the same camera or another, how far the last dot shown was from where they were seen again, how far a dot left where they were lost would have been, and whether the circle held them, by how long they were not placed (`quality_short_seconds`, `quality_long_seconds`). `quality FOLDER SITE` reads these settings from a site.

On ten real days rehearsed on one site: 0.5 m (median) while seen, 1.8 m while unseen, a dot stays 10 s after the last sighting.

## Reading the recordings again

`python -m footprint_map reread SITE.json FRIGATE_URL WATCH_FOLDER FOLDER --model=FILE` follows people better than live, afterwards. It runs beside `watch`, whose folder it only reads: each passage is read once it is over, and told in a journal of its own. With `--since` and `--until` it reads what was between two times, and stops. `watch --reread=FOLDER` shows these visits in the history in the place of the live ones; the live map does not change. Without that option the history is as before: nothing of it was rewritten.

```mermaid
flowchart LR
  F[Frigate found someone] --> P[Periods, `reread_margin_seconds` around]
  P --> R[Recordings of every camera]
  R --> D[Whole image, small D-FINE]
  D -. not sure, --second .-> X[Large D-FINE]
  X -.-> W
  D --> W[Ways, knowing what comes next]
  D -. --look .-> C[How each looks]
  C -.-> W
  C -.-> E
  W --> E[Same engine: links, doors, cars]
  E --> J[Its own journal]
  J -. watch --reread .-> H[History on the map]
```

- **Frigate starts it, all the cameras are read.** Around each person it found, an image every `reread_every_seconds` of each camera, so someone it saw on one camera and missed on another is found. A camera is first looked at now and then (`reread_glance_seconds`); every image is read around whoever may be there (`reread_glance_score`, `reread_around_seconds`), and wherever Frigate saw someone on that camera. Where it found nobody on any camera, nothing is read: starting on motion alone would read hours of video a day.
- **The whole image** is looked at, in squares as high as it is, with no wait for motion. A square where nothing changed since it was looked at (`reread_still_light`, `reread_still_share`) keeps what was found in it.
- **A way** starts with a sure sighting (`reread_sure`) and goes on with faint ones (`reread_maybe`). Its pieces are joined over `reread_join_seconds`. What never moves and is never sure (`reread_still_score`) is a thing.
- **The rest is the same.** The ways have the shape of Frigate's list, so links, doors and cars are told by the same engine. Names come from Frigate, given to who was where it read them; of two people one camera sees at once, only the one seen with a name longer has it.
- **A second opinion** (`--second=FILE`): a larger model is asked again of the images around someone where nobody was found clearly (`reread_glance_score`). On hand-checked clips of one real site it found as much as the large model alone, for about a fifth of its work. What it finds goes on with a way and never starts one: alone, it took statues for people.
- **Through a glazed building** people are found better than live, and longer: its sill hides their feet, which seem to be on the ground far behind it. A place seen through more than `reread_glass_m` of one is left out: they are inside.
- **In a parked car** too, people are found, through the windscreen. A sighting whose feet a parked car hides, with a head too low for someone standing behind it, is in that car: where a way starts with a run of them, it starts once they are out, and one that never leaves the car is nobody more. Who walks to a car and sits in it keeps their way.
- **A video can go back** a second, and show the same images again: who walks there would be two people. An image already shown, the same to the last pixel, is left out.
- **A way can stay on a thing.** The faint boxes that keep a way going behind an obstacle may be on a post the person passed, while they are found again further on: two people at once, and a visit cut. When another way starts during such an end, never sure (`reread_sure`), the first ends where it was last sure.
- **One person seen in turns as two.** The box of someone who bends down, or comes out from behind another person, can leap far enough to start a second way while the first goes on. Two ways are made one when they are at the same place, look alike (`reread_look_alone`), and were not both surely seen, side by side, `reread_times` times. Without `--look` they stay two.
- **How people look** (`--look=FILE`) tells what places cannot. Several images of each are compared (`reread_look_seconds`), as one alone says little. A way whose look changes and stays changed was shared by two people: it is cut there (`reread_look_times`, `reread_look_most`). Two who look unlike are never one person, on one camera or from one to another. Someone alone may look quite unlike themselves, from full sun into deep shade, so the limit is loose (`reread_look_alone`), and there is none from one camera to another, where a coat has another colour; it is strict when someone else was seen at the same time (`reread_look_company`). Someone who puts a coat on out of sight can still be two visits. Nothing is said of infrared images. The vectors stay in memory: after a restart, who was read before is linked by places alone.
- **A passage is read once over**, `reread_settle_seconds` after, and when nobody is there who could be the same person; `reread_wait_seconds` at most. If it turns out longer, it is read again whole.
- **Nobody is lost.** In the history, a live visit stays when nobody was found again on that camera at that moment.
- **The image `-reread`** holds what it needs and two D-FINE models (Apache 2.0): `/model/people.onnx`, and `/model/people-large.onnx`, three to four times slower. `--model` takes the first, `--second` the other. Given a graphics chip (`/dev/dri`, and the group that may use it), it works there and leaves the processor alone; else on the processor. If the chip fails or hangs (`reread_stuck_seconds`) the program stops: start it with a restart policy. `tools/prepare_model.py` makes the models ready. Half precision gave wrong scores.
- **The model of `--look` is not in the image**: it is of the SigLIP 2 NaFlex family, trained to tell people apart, and its licence is for whoever uses it to check. The one of `watch --look` is too weak from one camera to another.

```sh
docker run -d --restart unless-stopped --device /dev/dri --group-add "$(getent group render | cut -d: -f3)" \
  -v ./site.json:/site.json:ro -v ./state:/state:ro -v ./reread:/reread -v ./look.onnx:/look.onnx:ro \
  ghcr.io/mtx26/footprint-map:VERSION-reread reread /site.json http://frigate:5000 /state /reread \
  --model=/model/people.onnx --second=/model/people-large.onnx --look=/look.onnx
```

## Milestones

| # | Milestone | Done when | Production |
|---|---|---|---|
| 0 | Design | This document is approved | No |
| 1 | Site file and site editor | A person who did not write it draws a real site and calibrates its cameras with the editor alone, and the invented example is made with it | No |
| 2 | Ground model and camera model on the site file | The real site drawn at milestone 1 gives the trial's figures again; a way is found in under 0.1 s | No |
| 3 | Offline engine: position, join, link, doors | About thirty real visits judged by a person; error rates reported | No |
| 4 | Journal, offline | A person has read ten days of journal | No |
| 5 | Live, observing only | It runs beside Frigate for a week and its journal matches the offline one | Yes: explicit agreement |
| 6 | Live map | The plan shows the dots live, in a page that Home Assistant can embed | Yes |
| 7 | Alerts | One alert per visit; a new rule, to be decided | Yes |

Milestones 1 and 2 are built together where the editor needs the ground and camera code. Stop after milestone 3 or 4 if the error rates are not good enough.

## Open points

| Point | Options | Leaning |
|---|---|---|
| Speed of the way search | Done: search towards the goal, guided by distances kept for each door. On one real site: 0.07 s median, 0.17 s for 90 % | A way that starts or ends inside a building still takes 0.6 s |
| Error rates that are good enough | — | To be decided, after the first measured figures |
| Reaching Home Assistant | MQTT discovery; a small integration | MQTT: Frigate already needs the broker |
| Display | Done: a page of our own, served by `watch --map` (see [Live map](#live-map)). An existing card would need the plan drawn a second time as an image, and the positions sent to Home Assistant | A web page card of Home Assistant shows the page |
| A camera wrong on distance far away | Trust the closest camera; refit its tilt on positions two cameras share | Closest camera first; refit is the site's job |
| Smoothing | Needed live; of little use offline, where Frigate's recorded path is already sparse | Build it at milestone 5 |
