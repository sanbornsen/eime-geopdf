"""Find the latitude/longitude minute ticks drawn on the edges of a chart's plan view.

The Irish Air Corps charts are vector PDFs. Each plan view has a short tick every minute of
arc on all four edges, with a longer tick every 10 minutes. Their exact positions are read
from the PDF drawing commands, so no image processing or OCR is involved.
"""
import collections
import numpy as np
import pymupdf

MINOR = (2.7, 5.8)   # tick lengths in points (minor ~2.8, major ~5.7)


def _segments(page):
    segs = []
    for d in page.get_drawings():
        for it in d["items"]:
            if it[0] == "l":
                segs.append((it[1].x, it[1].y, it[2].x, it[2].y))
    return segs


def _edge_ticks(V, H, edge, c):
    if edge == "top":
        t = {round(s[0], 3): round(abs(s[1] - s[3]), 2) for s in V if abs(min(s[1], s[3]) - c) < .05}
    elif edge == "bot":
        t = {round(s[0], 3): round(abs(s[1] - s[3]), 2) for s in V if abs(max(s[1], s[3]) - c) < .05}
    elif edge == "left":
        t = {round(s[1], 3): round(abs(s[0] - s[2]), 2) for s in H if abs(min(s[0], s[2]) - c) < .05}
    else:
        t = {round(s[1], 3): round(abs(s[0] - s[2]), 2) for s in H if abs(max(s[0], s[2]) - c) < .05}
    return sorted(t.items())


def _clean(t, step):
    """Merge duplicate marks, then walk outward from a major tick accepting marks exactly one
    step (+-3%) from the last one kept. Stray marks from other symbols drop out."""
    m = []
    for a, l in t:
        if m and a - m[-1][0] < 0.3:
            m[-1] = (m[-1][0] if m[-1][1] >= l else a, max(m[-1][1], l))
        else:
            m.append((a, l))
    pos = [a for a, _ in m]
    L = dict(m)
    majors = [a for a, l in m if l > 4]

    def walk(a0, sign):
        out, last = [], a0
        while True:
            c = [a for a in pos if abs(sign * (a - last) - step) < 0.03 * step]
            if not c:
                return out
            last = min(c, key=lambda a: abs(sign * (a - last) - step))
            out.append(last)

    best = None
    for a0 in majors or pos[:1]:
        k = sorted(set([a0] + walk(a0, 1) + walk(a0, -1)))
        tenth = sum(1 for b in majors if b != a0 and b in k
                    and abs(abs(b - a0) / step / 10 - round(abs(b - a0) / step / 10)) < 0.01)
        score = len(k) + 5 * tenth
        if best is None or score > best[0]:
            best = (score, k)
    keep = best[1] if best else []
    if len(keep) < 2:
        return [], step
    idx = np.round((np.array(keep) - keep[0]) / step)
    step = np.polyfit(idx, keep, 1)[0]
    ks = [(a, L[a]) for a in keep]
    maj = [a for a, l in ks if l > 4]
    if len(maj) > 1:  # majors must sit on multiples of 10 steps from each other
        base = max(maj, key=lambda b: sum(abs((a - b) / step / 10 - round((a - b) / step / 10)) < 0.02 for a in maj))
        ks = [(a, l if l <= 4 or abs((a - base) / step / 10 - round((a - base) / step / 10)) < 0.02 else 2.8)
              for a, l in ks]
    return ks, step


def find_edges(page):
    """Return {edge: {at, ticks, step, major}} for top/bot (longitude) and left/right (latitude)."""
    segs = _segments(page)
    L = lambda s: np.hypot(s[0] - s[2], s[1] - s[3])  # noqa: E731
    tk = [s for s in segs if MINOR[0] < L(s) < MINOR[1]]
    V = [s for s in tk if abs(s[0] - s[2]) < .05]
    H = [s for s in tk if abs(s[1] - s[3]) < .05]
    mode = lambda vals: collections.Counter(round(v, 2) for v in vals).most_common(3)  # noqa: E731
    cand = {"top": mode([min(s[1], s[3]) for s in V]), "bot": mode([max(s[1], s[3]) for s in V]),
            "left": mode([min(s[0], s[2]) for s in H]), "right": mode([max(s[0], s[2]) for s in H])}
    E = {}
    for edge, cs in cand.items():
        best = None
        for c, _ in cs:
            t = _edge_ticks(V, H, edge, c)
            if len(t) >= 8 and any(l > 4 for _, l in t) and (best is None or len(t) > len(best[1])):
                best = (c, t)
        if best:
            E[edge] = dict(at=best[0], raw=best[1])
    for pair in (("top", "bot"), ("left", "right")):
        own = {}
        for x in pair:
            if x not in E:
                continue
            st = np.median([d for d in np.diff([a for a, _ in E[x]["raw"]]) if d > 0.3])
            mj = [a for a, l in E[x]["raw"] if l > 4]
            cands = [(abs(b - a), round(abs(b - a) / st / 10)) for i, a in enumerate(mj) for b in mj[i + 1:]]
            cands = [(abs(d / st / 10 - k), -d, d, k) for d, k in cands if k >= 1 and abs(d / (10 * k) / st - 1) < 0.06]
            if cands:
                _, _, d, k = min(cands)
                st = d / (10 * k)
            own[x] = st
        for x in own:
            other = [v for y, v in own.items() if y != x]
            st = own[x] if not other or abs(own[x] / other[0] - 1) < 0.2 else other[0]
            t, step = _clean(E[x]["raw"], st)
            E[x].update(ticks=[a for a, _ in t], step=step, major=[a for a, l in t if l > 4])
        for x in pair:
            if x in E and len(E[x].get("ticks", [])) < 5:
                del E[x]
    return E
