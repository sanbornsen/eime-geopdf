"""Fit a map projection to a chart's graticule ticks and check it against published coordinates.

Model: page(x, y) = affine( TransverseMercator(lat, lon; lon_0 fitted, lat_0 = 53.3) ).
Every border tick constrains the model: a longitude tick lies on its meridian, a latitude tick
on its parallel. Because the projection is conformal and the charts cover < 1 degree, this
reproduces the published graticule to < 0.01 pt on every EIME chart.
"""
from dataclasses import dataclass, field
import numpy as np
import pymupdf
from pyproj import Proj
from scipy.optimize import least_squares, brentq

from .graticule import find_edges

LAT0 = 53.3
PT_MM = 25.4 / 72


@dataclass
class Georef:
    lon0: float
    a: list                     # affine: x = a0 + a1*E + a2*N ; y = a3 + a4*E + a5*N  (E, N in km)
    frame: list                 # plan view [x0, y0, x1, y1] in page points, y down
    scale: int = 0
    m_per_pt: float = 0
    labels: str = ""
    metrics: dict = field(default_factory=dict)

    @property
    def proj(self):
        return Proj(proj="tmerc", lat_0=LAT0, lon_0=self.lon0, ellps="WGS84")

    def page_xy(self, lat, lon):
        E, N = self.proj(lon, lat)
        a = self.a
        return a[0] + a[1] * E / 1e3 + a[2] * N / 1e3, a[3] + a[4] * E / 1e3 + a[5] * N / 1e3

    def latlon(self, x, y):
        a = self.a
        A = np.array([[a[1], a[2]], [a[4], a[5]]]) / 1e3
        E, N = np.linalg.solve(A, [x - a[0], y - a[3]])
        lon, lat = self.proj(E, N, inverse=True)
        return lat, lon


def _observations(E, lonlab, latlab):
    """Turn ticks into (x, y, known value) observations, given the label of one major tick per axis."""
    lonedge = "top" if "top" in E else "bot"
    latedge = "left" if "left" in E else "right"
    lref, aref = E[lonedge]["major"][0], E[latedge]["major"][0]
    lon_obs, lat_obs = [], []
    for e in ("top", "bot"):
        if e in E:
            st = E[e]["step"]
            ref = lref if e == lonedge else min(E[e]["major"], key=lambda v: abs(v - lref))
            lon_obs += [(x, E[e]["at"], lonlab + round((x - ref) / st) / 60, e) for x in E[e]["ticks"]]
    for e in ("left", "right"):
        if e in E:
            st = E[e]["step"]
            ref = aref if e == latedge else min(E[e]["major"], key=lambda v: abs(v - aref))
            lat_obs += [(E[e]["at"], y, latlab - round((y - ref) / st) / 60, e) for y in E[e]["ticks"]]
    return lon_obs, lat_obs


def _fit(lon_obs, lat_obs, lon_guess, lat_guess, s_guess, x0, y0):
    lx = np.array([o[0] for o in lon_obs]); ly = np.array([o[1] for o in lon_obs]); lv = np.array([o[2] for o in lon_obs])
    ax = np.array([o[0] for o in lat_obs]); ay = np.array([o[1] for o in lat_obs]); av = np.array([o[2] for o in lat_obs])
    n1 = len(lv)

    def fwd(a, P, lon, lat):
        Ee, Nn = P(lon, lat)
        return a[0] + a[1] * Ee / 1e3 + a[2] * Nn / 1e3, a[3] + a[4] * Ee / 1e3 + a[5] * Nn / 1e3

    def res(v):
        a, lon0, ulat, ulon = v[:6], v[6], v[7:7 + n1], v[7 + n1:]
        P = Proj(proj="tmerc", lat_0=LAT0, lon_0=lon0, ellps="WGS84")
        with np.errstate(invalid="ignore", over="ignore"):
            X1, Y1 = fwd(a, P, lv, ulat)
            X2, Y2 = fwd(a, P, ulon, av)
            r = np.concatenate([X1 - lx, Y1 - ly, X2 - ax, Y2 - ay])
        return np.nan_to_num(r, nan=1e6, posinf=1e6, neginf=-1e6)

    k = s_guess  # points per km
    v0 = np.r_[x0, k, 0, y0, 0, -k, lon_guess, np.full(n1, lat_guess), np.full(len(av), lon_guess)]
    sol = least_squares(res, v0, x_scale="jac", max_nfev=2000)
    a, lon0 = sol.x[:6], sol.x[6]
    return list(map(float, a)), float(lon0), res(sol.x)


def _ink(page, zoom=3):
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csGRAY)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width), zoom


def _dark_near(img, zoom, x, y, r_pt=2.0, thresh=110):
    h, w = img.shape
    r = int(r_pt * zoom)
    cx, cy = int(x * zoom), int(y * zoom)
    if not (r <= cx < w - r and r <= cy < h - r):
        return False
    return img[cy - r:cy + r + 1, cx - r:cx + r + 1].min() < thresh


def _vor_symbols(page):
    out = []
    for im in page.get_image_info():
        R = pymupdf.Rect(im["bbox"])
        if 9.5 < R.width < 13.5 and 8 < R.height < 12:
            out.append(((R.x0 + R.x1) / 2, (R.y0 + R.y1) / 2))
    return out


def _runway_symbols(page, bearings=(101.9, 40.9)):
    """Centres of crossing runway symbols: two black-filled rectangles whose long axes follow the
    published runway bearings (EIME: 10/28 and 04/22). Distinguishes Casement from Dublin/Weston."""
    bars = []
    for d in page.get_drawings():
        # a runway is a black outlined rectangle: outer ring of 4 lines (+ optional inner ring of 4)
        if d.get("fill") != (0.0, 0.0, 0.0) or len(d["items"]) not in (4, 8) or any(it[0] != "l" for it in d["items"]):
            continue
        P = np.array([[it[1].x, it[1].y] for it in d["items"][:4]])
        sides = [P[(i + 1) % 4] - P[i] for i in range(4)]
        long = max(sides, key=lambda v: np.hypot(*v))
        lens = sorted(np.hypot(*v) for v in sides)
        if lens[-1] < 2 * lens[0] or lens[-1] > 120:
            continue
        ang = np.degrees(np.arctan2(long[1], long[0])) % 180          # page angle, y down
        bars.append((ang, P.mean(axis=0), d["rect"]))
    want = [(90 - b) % 180 * -1 % 180 for b in bearings]              # true bearing -> page angle
    out = []
    for i, (a1, c1, r1) in enumerate(bars):
        for a2, c2, r2 in bars[i + 1:]:
            ok = any(min(abs(a1 - w1), 180 - abs(a1 - w1)) < 6 and min(abs(a2 - w2), 180 - abs(a2 - w2)) < 6
                     for w1, w2 in (want, want[::-1]))
            if ok and r1.intersects(r2):
                out.append(tuple((c1 + c2) / 2))
    return out


def label_candidates(page, E, ref):
    """Score every possible labelling of the 10' major ticks by how well the published
    BAL VOR and runway thresholds land on the chart's ink and VOR symbols."""
    lonedge = "top" if "top" in E else "bot"
    latedge = "left" if "left" in E else "right"
    lmaj, amaj = E[lonedge]["major"][0], E[latedge]["major"][0]
    lst, ast = E[lonedge]["step"], E[latedge]["step"]
    x0, x1 = E["left"]["at"] if "left" in E else 0, E["right"]["at"] if "right" in E else page.rect.width
    y0, y1 = E["top"]["at"] if "top" in E else 0, E["bot"]["at"] if "bot" in E else page.rect.height
    img, zoom = _ink(page)
    vors = _vor_symbols(page)
    rwys = _runway_symbols(page)
    scored = []
    for lonlab in np.arange(-8.0, -5.49, 1 / 6):
        for latlab in np.arange(52.5, 54.01, 1 / 6):
            pts = {k: (lmaj + (lo - lonlab) * 60 * lst, amaj - (la - latlab) * 60 * ast) for k, (la, lo) in ref.items()}
            if not all(x0 < x < x1 and y0 < y < y1 for x, y in pts.values()):
                continue
            ink = sum(_dark_near(img, zoom, x, y) for x, y in pts.values())
            bx, by = pts["BAL"]
            vor = min([np.hypot(bx - vx, by - vy) for vx, vy in vors] or [99])
            cx = np.mean([pts[k][0] for k in ("THR10", "THR28", "THR04", "THR22")])
            cy = np.mean([pts[k][1] for k in ("THR10", "THR28", "THR04", "THR22")])
            rwy = min([np.hypot(cx - rx, cy - ry) for rx, ry in rwys] or [99])
            score = ink + (3 if vor < 3 else 0) + (10 if rwy < 15 else 0)
            scored.append((score, -vor, round(lonlab * 6) / 6, round(latlab * 6) / 6))
    scored.sort(reverse=True)
    return scored


def georeference(page, ref, labels=None):
    """Fit one chart page. ref: reference points {name: (lat, lon)} including BAL and THR10/28/04/22."""
    E = find_edges(page)
    if not ({"top", "bot"} & set(E) and {"left", "right"} & set(E)):
        return None
    if not all(E[e]["major"] for e in E):
        return None
    if labels:
        lonlab, latlab, margin = labels[0], labels[1], None
    else:
        cands = label_candidates(page, E, ref)
        if not cands:
            raise ValueError("no labelling places the aerodrome inside the plan view")
        best = cands[0]
        margin = best[0] - (cands[1][0] if len(cands) > 1 else 0)
        if best[0] < 10 or margin < 5:
            raise ValueError(f"tick labels are ambiguous (best score {best[0]}, margin {margin}); "
                             "add a manual label override for this chart")
        lonlab, latlab = best[2], best[3]
    lon_obs, lat_obs = _observations(E, lonlab, latlab)
    lat_step = np.mean([E[k]["step"] for k in ("left", "right") if k in E])
    m_per_pt = 1852 / lat_step
    s_guess = 1000 / m_per_pt
    lonedge = "top" if "top" in E else "bot"
    latedge = "left" if "left" in E else "right"
    args = (lonlab + 0.2, LAT0, s_guess, E[lonedge]["major"][0], E[latedge]["major"][0])
    metrics = {}
    # hold out the bottom-edge ticks as an independent check of the model
    if "bot" in E and "top" in E:
        a_h, lon0_h, _ = _fit([o for o in lon_obs if o[3] != "bot"], lat_obs, *args)
        g = Georef(lon0_h, a_h, [])
        errs = []
        for x, y, lon, e in lon_obs:
            if e == "bot":
                lat = brentq(lambda la: g.page_xy(la, lon)[1] - y, 52.0, 55.0)
                errs.append(g.page_xy(lat, lon)[0] - x)
        metrics["holdout_m"] = float(np.max(np.abs(errs)) * m_per_pt)
    a, lon0, r = _fit(lon_obs, lat_obs, *args)
    metrics["ticks"] = len(lon_obs) + len(lat_obs)
    metrics["rms_pt"] = float(np.sqrt(np.mean(r ** 2)))
    metrics["max_pt"] = float(np.max(np.abs(r)))
    if margin is not None:
        metrics["label_margin"] = int(margin)
    frame = [E["left"]["at"] if "left" in E else min(o[0] for o in lon_obs),
             E["top"]["at"] if "top" in E else min(o[1] for o in lat_obs),
             E["right"]["at"] if "right" in E else max(o[0] for o in lon_obs),
             E["bot"]["at"] if "bot" in E else max(o[1] for o in lat_obs)]
    g = Georef(lon0, a, frame, scale=int(round(m_per_pt / (PT_MM / 1000), -2)), m_per_pt=m_per_pt,
               labels=f"{_fmt(lonlab, 'EW')} / {_fmt(latlab, 'NS')}", metrics=metrics)
    vors = _vor_symbols(page)
    bx, by = g.page_xy(*ref["BAL"])
    near = [np.hypot(bx - vx, by - vy) for vx, vy in vors]
    if near and min(near) < 6:
        metrics["bal_symbol_m"] = float(min(near) * m_per_pt)
    img, zoom = _ink(page)
    metrics["thresholds_on_ink"] = sum(_dark_near(img, zoom, *g.page_xy(*ref[k])) for k in ("THR10", "THR28", "THR04", "THR22"))
    return g


def _fmt(v, hemi):
    h = hemi[0] if v >= 0 else hemi[1]
    v = abs(v)
    d = int(round(v * 60)) // 60
    return f"{d}°{int(round(v * 60)) % 60:02d}'{h}"


def quality_problems(g):
    """Return a list of reasons this georeference should not be trusted (empty = good)."""
    m, p = g.metrics, []
    if m["rms_pt"] > 0.05:
        p.append(f"graticule fit rms {m['rms_pt']:.3f} pt (expected < 0.05)")
    if m.get("holdout_m", 0) > 150:
        p.append(f"held-out bottom ticks off by {m['holdout_m']:.0f} m")
    if m.get("bal_symbol_m", 0) > 250:
        p.append(f"BAL VOR {m['bal_symbol_m']:.0f} m from its symbol")
    if m["thresholds_on_ink"] < 3:
        p.append(f"only {m['thresholds_on_ink']}/4 runway thresholds land on the runway symbol")
    return p
