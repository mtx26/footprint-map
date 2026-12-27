"""The way of a car, drawn from the places measured: one that a car can drive.

Each place is some decimetres off, more when a part of the car is hidden: joined by lines they tremble. A car follows its
wheels: from where it is and how it is turned, it goes on or backs, straight or in a bend no tighter than `car_radius_m`.
That way is fitted to the places, those far from it counting little; then the car goes along it at an even pace, never
back unless it did back. The places themselves stay as they were measured.
"""
import bisect
import math
import statistics

STEP = .25  # metres between two points of a way, seconds between two places told
WAITS = 6  # looks at one place


def _turn(a, b):
    """From one angle to another, the short way, in radians."""
    return (b - a + math.pi) % (2 * math.pi) - math.pi


def _corners(P, off):
    """The places a line keeps so that no other one is farther than `off` from it: their indexes."""
    if len(P) < 3:
        return list(range(len(P)))
    (x0, y0), (x1, y1) = P[0], P[-1]
    n = math.hypot(x1 - x0, y1 - y0)
    D = [math.dist(p, P[0]) if n < 1e-9 else math.dist(p, (x0 + (u := max(0, min(1, ((p[0] - x0) * (x1 - x0) + (p[1] - y0) * (y1 - y0)) / n ** 2))) * (x1 - x0), y0 + u * (y1 - y0))) for p in P]
    k = max(range(len(P)), key=D.__getitem__)
    return [0, len(P) - 1] if D[k] <= off else _corners(P[:k + 1], off)[:-1] + [k + i for i in _corners(P[k:], off)]


def _stops(P, near):
    """The places, those of a car that waits as one, their middle, and which of them each is in: it is seen there many
    times, each time a little beside it. A few looks close to one another are a car that goes slowly, or turns back."""
    mid = [tuple(statistics.median(v) for v in zip(*P[max(0, i - 1):i + 2])) if 0 < i < len(P) - 1 else p for i, p in enumerate(P)]  # one look alone does not make it move
    groups = [[P[0]]]
    x, y = P[0]
    for p, m in zip(P[1:], mid[1:]):
        if len(groups) == 1 or math.dist(m, (x, y)) > near:  # where it starts is known by itself
            groups.append([])
        groups[-1].append(p)
        x, y = map(statistics.fmean, zip(*groups[-1]))
    seen, part = [], []
    for q in groups:
        for p in [tuple(map(statistics.fmean, zip(*q)))] if len(q) > WAITS else q:
            seen.append(p)
            part += [len(seen) - 1] * (len(q) if len(q) > WAITS else 1)
    return seen, part


def _backs(P, off, least):
    """Where it changes between going on and backing: a sharp corner between two stretches of `least` metres. Less is a
    place badly measured."""
    C, found = _corners(P, off), []
    while len(C) > 2:  # a stretch too short is no stretch
        short = min(range(1, len(C)), key=lambda i: math.dist(P[C[i - 1]], P[C[i]]))
        if math.dist(P[C[short - 1]], P[C[short]]) >= least:
            break
        del C[short if short < len(C) - 1 else short - 1]
    for a, b, c in zip(C, C[1:], C[2:]):
        if abs(_turn(math.atan2(P[b][1] - P[a][1], P[b][0] - P[a][0]), math.atan2(P[c][1] - P[b][1], P[c][0] - P[b][0]))) > math.pi / 2:
            found.append(b)
    return found


def _solve(A, b):
    """The solution of a small symmetric positive system (Cholesky)."""
    n, L = len(b), [[0.0] * len(b) for _ in b]
    for i in range(n):
        for j in range(i + 1):
            v = A[i][j] - sum(p * q for p, q in zip(L[i][:j], L[j][:j]))
            L[i][j] = math.sqrt(max(v, 1e-12)) if i == j else v / L[j][j]
    y = []
    for i in range(n):
        y.append((b[i] - sum(L[i][k] * y[k] for k in range(i))) / L[i][i])
    x = [0.0] * n
    for i in reversed(range(n)):
        x[i] = (y[i] - sum(L[k][i] * x[k] for k in range(i + 1, n))) / L[i][i]
    return x


class _Way:
    """x, y and heading at the start, how much it steers on each piece, how long each stretch is; every second stretch
    is driven the other way."""

    def __init__(self, q, bends, tight):
        self.points = []  # for each stretch: [x, y, heading] every hundredth part of it or so
        (x, y, a), k = q[:3], 3
        lengths = q[3 + sum(bends):]
        for i, (n, long) in enumerate(zip(bends, lengths)):
            m = max(2, math.ceil(abs(long) / STEP / n))
            d, line = (-1) ** i * long / n / m, [(x, y, a)]
            for _ in range(n):
                c = math.tanh(q[k]) * tight * abs(d)
                for _ in range(m):
                    x, y, a = x + d * math.cos(a + c / 2), y + d * math.sin(a + c / 2), a + c
                    line.append((x, y, a))
                k += 1
            self.points.append(line)

    def near(self, i, p):
        """The part (0 to 1) of a stretch closest to a place."""
        line = self.points[i]
        k = min(range(len(line)), key=lambda j: (line[j][0] - p[0]) ** 2 + (line[j][1] - p[1]) ** 2)
        x, y, a = line[k]
        step = math.dist(line[0][:2], line[1][:2]) * (len(line) - 1) or 1e-9
        ahead = ((p[0] - x) * math.cos(a) + (p[1] - y) * math.sin(a)) * (-1) ** i / step
        return max(0, min(1, k / (len(line) - 1) + ahead))

    def at(self, i, u):
        line = self.points[i]
        f = u * (len(line) - 1)
        k = min(int(f), len(line) - 2)
        a, b, f = line[k], line[k + 1], f - k
        return a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f


def _bent(P, n, back):
    """The heading at the start of a stretch and how much it turns on each of its `n` pieces, read from the places."""
    long = [0]
    for a, b in zip(P, P[1:]):
        long.append(long[-1] + math.dist(a, b))

    def at(v):
        k = min(max(bisect.bisect_left(long, v), 1), len(P) - 1)
        f = max(0, min(1, (v - long[k - 1]) / ((long[k] - long[k - 1]) or 1)))
        return [p + (q - p) * f for p, q in zip(P[k - 1], P[k])]
    H = []
    for i in range(n + 1):
        p, q = at(long[-1] * i / n - 2), at(long[-1] * i / n + 2)
        H.append(math.atan2(q[1] - p[1], q[0] - p[0]) + (math.pi if back else 0))
    return H[0], [_turn(p, q) for p, q in zip(H, H[1:])], max(long[-1], .1)


def _fit(P, legs, axis, s):
    """The way (`_Way`) fitted to the places, and how badly it does. axis: how it is turned at the first place, a place it stood at: the way
    starts right there. None when that is not known."""
    off, tight = s["car_stray_m"], 1 / s["car_radius_m"]
    bends, long, heading, steer = [], [], None, []
    for i, (a, b) in enumerate(legs):
        line = [P[a + k] for k in _corners(P[a:b + 1], off)]
        n = max(1, min(24, round(sum(map(math.dist, line, line[1:])) / 1.5)))
        first, turns, v = _bent(line, n, i % 2)
        heading = first if heading is None else heading
        steer += [math.atanh(max(-.9, min(.9, c / (v / n) / tight))) for c in turns]
        bends.append(n)
        long.append(v)
    q, fixed = [*P[0], heading, *steer, *long], 0 if axis is None else 2
    if axis is not None:
        turn = _turn(heading, math.radians(axis))
        turn -= math.pi * round(turn / math.pi)  # an axis has two ends
        if abs(turn) < math.pi / 4:  # beyond, how it stood was a wrong guess: no car leaves sideways
            q[2], fixed = heading + turn, 3
    of = [(i, k) for i, (a, b) in enumerate(legs) for k in range(a, b + 1)]
    ends, total = 3 + sum(bends), len(q)

    def errors(q, U, weight):
        """What the places say of each parameter, and what bending costs: [[error, {parameter: its slope}]]."""
        w, R = _Way(q, bends, tight), []
        longer = [_Way([v + (1e-4 if j == ends + i else 0) for j, v in enumerate(q)], bends, tight) for i in range(len(legs))]
        turns = [math.tanh(z) for z in q[3:ends]]
        for i, k in of:
            u = U[i, k]
            x, y, a = w.at(i, u)
            c, up, on = math.sqrt(weight[k]) / off, (-math.sin(a), math.cos(a)), (math.cos(a), math.sin(a))
            for d in (up, on) if u in (0, 1) else (up,):  # along the way, a place only says when
                J, j = {0: c * d[0], 1: c * d[1], 2: c * ((x - q[0]) * d[1] - (y - q[1]) * d[0])}, 3
                for m in range(i + 1):
                    for piece in range(bends[m]):
                        part = 1 if m < i else max(0, min(1, u * bends[m] - piece))
                        if part:  # steering there turns all that comes after around the middle of that piece
                            px, py, _ = w.at(m, (piece + part / 2) / bends[m])
                            J[j] = c * (1 - turns[j - 3] ** 2) * tight * part * q[ends + m] / bends[m] * ((x - px) * d[1] - (y - py) * d[0])
                        j += 1
                    to = longer[m].at(i, u)
                    J[ends + m] = c * ((to[0] - x) * d[0] + (to[1] - y) * d[1]) / 1e-4
                R.append([c * ((x - P[k][0]) * d[0] + (y - P[k][1]) * d[1]), J])
        j = 3
        for n, v in zip(bends, q[ends:]):
            piece = math.sqrt(v / n)
            for k in range(j, j + n):
                R.append([STRAIGHT * piece * turns[k - 3], {k: STRAIGHT * piece * (1 - turns[k - 3] ** 2)}])  # straight on, unless the places say otherwise
                if k > j:  # and the wheel is turned little by little
                    R.append([STEADY / piece * (turns[k - 3] - turns[k - 4]), {k: STEADY / piece * (1 - turns[k - 3] ** 2), k - 1: -STEADY / piece * (1 - turns[k - 4] ** 2)}])
            j += n
        return R

    damp, size = 1e-3, total - fixed
    for _ in range(20):
        w = _Way(q, bends, tight)
        U = {(i, k): 0 if i and k == legs[i][0] else 1 if i < len(legs) - 1 and k == legs[i][1] else w.near(i, P[k]) for i, k in of}  # where it turns back is the end of a stretch
        D = {k: math.dist(w.at(i, U[i, k])[:2], P[k]) for i, k in of}
        far = max(off, statistics.median(D.values()))  # until the way is near most of them, none is told to be badly measured
        weight = {k: 1 / (1 + (d / far) ** 2) for k, d in D.items()}
        R = errors(q, U, weight)
        cost, moved = sum(r * r for r, _ in R), 0
        A, G = [[0.0] * size for _ in range(size)], [0.0] * size
        for r, J in R:
            J = [(j - fixed, v) for j, v in J.items() if j >= fixed]
            for j, v in J:
                G[j] -= r * v
                row = A[j]
                for k, z in J:
                    row[k] += v * z
        for _ in range(6):
            D = _solve([[v + (damp * (1 + v) if i == j else 0) for j, v in enumerate(row)] for i, row in enumerate(A)], G)
            new = q[:fixed] + [v + max(-1, min(1, d)) for v, d in zip(q[fixed:], D)]
            new[ends:] = [max(.05, v) for v in new[ends:]]
            if sum(r * r for r, _ in errors(new, U, weight)) <= cost:
                moved, q, damp = max(map(abs, D)), new, damp / 5
                break
            damp *= 8
        if moved < .005:
            break
    w, bad, farthest = _Way(q, bends, tight), BACKING * len(legs), 0
    for i, k in of:  # a place beside the way, or behind the one before
        u = w.near(i, P[k])
        v = sum(q[ends:ends + i]) + u * q[ends + i]
        farthest = max(farthest, v)
        bad += math.log1p((math.dist(w.at(i, u)[:2], P[k]) ** 2 + (farthest - v) ** 2) / off ** 2)
    return w, bad


STRAIGHT, STEADY, BACKING = .6, 1.0, 1.0  # what bending and backing cost, next to a place `car_stray_m` off


def _even(T, S, seconds):
    """How far along the way it is every STEP seconds: never back, and at an even pace over so many seconds."""
    B = []
    for v in S:  # a place behind the one before: both are where their middle is
        B.append([v, 1])
        while len(B) > 1 and B[-2][0] >= B[-1][0]:
            (a, m), (b, n) = B[-2:]
            B[-2:] = [[(a * m + b * n) / (m + n), m + n]]
    S = [v for v, n in B for _ in range(n)]
    n = max(1, round((T[-1] - T[0]) / STEP))
    times = [T[0] + (T[-1] - T[0]) * i / n for i in range(n + 1)]

    def between(t):
        k = min(max(bisect.bisect_right(T, t), 1), len(T) - 1)
        return S[k - 1] + (S[k] - S[k - 1]) * (t - T[k - 1]) / (T[k] - T[k - 1])
    V, h = [between(t) for t in times], min(n, round(seconds / 2 / STEP))
    for _ in range(2):  # a mean of what never goes back does not either; mirrored beyond its ends, it keeps them
        W = [2 * V[0] - v for v in V[h:0:-1]] + V + [2 * V[-1] - v for v in V[-2:-h - 2:-1]]
        V = [sum(W[i:i + 2 * h + 1]) / (2 * h + 1) for i in range(n + 1)]
    return times, V


def way(path, s, start=None, end=None):
    """The way of a car, [[time, x, y, axis]], from the places measured, the same: from its first time to its last.
    start, end: [x, y, axis] where it stood before, or parked after; the way joins that very place."""
    P = [q for i, q in enumerate(path) if not i or q[0] > path[i - 1][0]]
    if end:  # driven from where it parked
        back = way([[-t, x, y, a] for t, x, y, a in reversed(P)], s, start=end)
        return [[-t, *q] for t, *q in reversed(back)]
    if start and P:
        P[0] = [P[0][0], *start]
    if len(P) < 2 or max(math.dist(q[1:3], P[0][1:3]) for q in P) < s["car_moved_m"]:
        return P
    XY = [tuple(q[1:3]) for q in P]
    seen, part = _stops(XY, 2 * s["car_stray_m"])

    def fitted(cut):
        legs = list(zip([0, *cut], [*cut, len(seen) - 1]))
        w, bad = _fit(seen, legs, start[2] if start else None, s)
        return bad, legs, w
    # It backed only where that tells the places better than going on does: a corner can be a place badly measured.
    best, cut = fitted([]), _backs(seen, 1.5 * s["car_stray_m"], s["car_back_m"])
    tries = [cut] if cut else []
    while tries:
        bad, cut = min(((fitted(c), c) for c in tries), key=lambda f: f[0][0])
        if bad[0] >= best[0] and len(best[1]) > 1:
            break
        best = min(best, bad, key=lambda f: f[0])
        tries = [cut[:i] + cut[i + 1:] for i in range(len(cut))] if len(cut) > 1 else []
    _, legs, w = best
    long = [sum(math.dist(a[:2], b[:2]) for a, b in zip(line, line[1:])) for line in w.points]
    S = []
    for p, k in zip(XY, part):
        i = next(i for i, (_, b) in enumerate(legs) if k <= b)
        S.append(sum(long[:i]) + long[i] * w.near(i, p))
    if start:
        S[0] = 0
    times, V = _even([q[0] for q in P], S, s["car_even_seconds"])
    out = []
    for t, v in zip(times, V):
        i = next((i for i in range(len(long)) if v <= sum(long[:i + 1])), len(long) - 1)
        x, y, a = w.at(i, max(0, min(1, (v - sum(long[:i])) / long[i])))
        out.append([round(t, 2), round(x, 2), round(y, 2), round(math.degrees(a) % 180, 1)])
    return out
