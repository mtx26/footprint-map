"""Two people whose tracks a detector exchanged when they passed one another: from there on, each track is the other one.

Told by how they look, on images of each taken while they were followed (`look.Look.glance`): the tracks were exchanged
when everyone is clearly more like themselves with what follows swapped. In doubt, nothing is changed."""
from bisect import bisect_left, bisect_right


def untangle(events, seen, s, kept=None):
    """The tracked people, what follows an exchange given back to the right one.
    seen: {id: [(time, how they look, how much of them another one hides, id)]}, a look being a vector of length 1.
    kept: a dict where what was compared is noted, for the same tracks asked about again at every look.
    Returns the events, and the ids of those exchanged: the one image Frigate keeps of a track may be of either."""
    whole, mixed, used, kept = {e["id"]: e for e in events}, set(), {}, {} if kept is None else kept
    touched = {i: sorted(q[0] for q in L if q[2]) for i, L in seen.items() if i in whole}  # when someone was in front of them, or behind
    seen = {i: sorted((q for q in L if q[2] <= s["cross_hidden_share"]), key=lambda q: q[0]) for i, L in seen.items() if i in whole}
    by = {}
    for i, L in seen.items():
        if L:
            by.setdefault(whole[i]["camera"], []).append(i)
    for ids in by.values():
        for _ in range(2 * len(ids)):  # one exchange at a time, the clearest first: three people can pass one another
            found = [(*c, a, b) for n, a in enumerate(ids) for b in ids[n + 1:] if (c := _exchange(seen[a], seen[b], sorted(touched[a] + touched[b]), s, kept, used))]
            if not found:
                break
            _, t, a, b = max(found)
            seen[a], seen[b] = ([q for q in seen[i] if q[0] <= t] + [q for q in seen[j] if q[0] > t] for i, j in ((a, b), (b, a)))
            whole[a], whole[b] = _swapped(whole[a], whole[b], t, s["cross_name_seconds"])
            mixed |= {a, b}
    kept.clear()
    kept.update(used)
    return [whole[e["id"]] for e in events], mixed


def _swapped(a, b, t, late):
    """Two tracks, what comes after a time exchanged. A name goes with whom it was read on (`named_at`); when that is not
    known, or `late` seconds after the exchange at most (reading a face takes a moment), it is nobody's: better no name
    than the wrong one."""
    out = []
    for e, other in ((a, b), (b, a)):
        data = {k: v for k, v in (e.get("data") or {}).items() if k != "box"}
        for key in ("path_data", "boxes"):
            data[key] = [q for q in _sightings(e, key) if q[1] <= t] + [q for q in _sightings(other, key) if q[1] > t]
        names = [(q["sub_label"], q["named_at"]) for q, mine in ((e, True), (other, False)) if q.get("sub_label") and q.get("named_at") and (q["named_at"] <= t if mine else q["named_at"] > t + late)]
        name, at = names[0] if names else (None, None)
        out.append({**e, "end_time": other.get("end_time"), "data": data, "sub_label": name, "named_at": at})
    return out


def _sightings(e, key):
    data = e.get("data") or {}
    if key == "boxes" and data.get("box") and data.get("snapshot_frame_time"):  # the one of the image kept is of its moment too
        return sorted([*(data.get(key) or []), [data["box"], data["snapshot_frame_time"]]], key=lambda q: q[1])
    return data.get(key) or []


def _exchange(A, B, touched, s, kept, used):
    """(How much more alike, time) of the exchange two tracks show, None when none is clear.
    touched: when one of them was partly in front of someone: a detector exchanges two people there only. Someone not
    followed yet may have been there too, untold."""
    best = None
    if not A or not B:
        return None
    T = sorted({q[0] for q in A + B})
    for t, u in [*zip(T, T[1:]), *zip(T, T[2:])]:  # with and without the look between the two, at the very moment of the exchange: it may be of either
        i = bisect_right(touched, t - s["cross_seconds"])
        if A[0][0] <= t and B[0][0] <= t and (i == len(touched) or touched[i] > u + s["cross_seconds"]):
            continue
        (a0, a1), (b0, b1) = parts = [_near(L, t, u, s) for L in (A, B)]
        if sum(not p for p in (a0, a1, b0, b1)) > 1 or any(0 < len(p) < s["cross_images"] for p in (a0, a1, b0, b1)):
            continue  # what one of them looked like is not known well enough; one of the two tracks may begin or end there
        if any(p and t - p[-1][0] > s["cross_seconds"] or q and q[0][0] - u > s["cross_seconds"] for p, q in parts):
            continue  # not together then
        key = tuple(tuple((q[0], q[3]) for q in p) for p in (a0, a1, b0, b1))
        if key in kept:
            used[key] = kept[key]
        elif key not in used:
            used[key] = _compared(*((a0, a1, b0, b1) if a1 and b1 else (a1, a0, b1, b0)), s)  # one track ends there: told by the other, from what follows
        gain, apart = used[key]
        if gain >= s["cross_margin"] and apart >= s["cross_apart"] and (best is None or gain > best[0]):
            best = gain, (t + u) / 2
    return best


def _compared(a0, a1, b0, b1, s):
    """How much more alike everyone is with what follows swapped, and how unlike the two are. One of a0 and b0 can be empty.
    The looks must agree one by one, not their mean alone: a track that goes back and forth between two people is on neither."""
    gains = []
    for before, own, other in ((a0, a1, b1), (b0, b1, a1)):
        if before:
            p, mine, theirs = _mean(before), _mean(own), _mean(other)
            half = (_far(p, mine) + _far(p, theirs)) / 2
            for looks, odd in ((own, lambda v: _far(p, v) <= half), (other, lambda v: _far(p, v) >= half), (before, lambda v: _far(v, mine) <= _far(v, theirs))):
                if sum(odd(q[1]) for q in looks) > s["cross_odd_share"] * len(looks):
                    return 0, 0
            gains.append(_far(p, mine) - _far(p, theirs))
    return sum(gains) / len(gains), _far(_mean(a1), _mean(b1))


def _near(L, t, u, s):
    """The looks closest to an exchange, up to one time, and from the other on."""
    n, i, j = s["cross_most_images"], bisect_right(L, t, key=lambda q: q[0]), bisect_left(L, u, key=lambda q: q[0])
    return L[max(0, i - n):i], L[j:j + n]


def _mean(L):
    if not L:
        return None
    v = [sum(c) for c in zip(*(q[1] for q in L))]
    n = sum(c * c for c in v) ** .5 or 1
    return [c / n for c in v]


def _far(a, b):
    return 1 - sum(x * y for x, y in zip(a, b))
