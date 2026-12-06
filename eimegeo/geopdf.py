"""Read and write ISO 32000 geospatial PDF viewports, leaving the chart's vector content untouched."""
import re
import numpy as np
import pymupdf
from pyproj import CRS, Transformer

from .georef import LAT0


def _tm_wkt(lon0):
    return ('PROJCS["Chart TM",GEOGCS["WGS 84",DATUM["WGS_1984",SPHEROID["WGS 84",6378137,298.257223563]],'
            'PRIMEM["Greenwich",0],UNIT["degree",0.0174532925199433]],PROJECTION["Transverse_Mercator"],'
            f'PARAMETER["latitude_of_origin",{LAT0}],PARAMETER["central_meridian",{lon0:.8f}],'
            'PARAMETER["scale_factor",1],PARAMETER["false_easting",0],PARAMETER["false_northing",0],UNIT["metre",1]]')


def write_viewport(doc, page_no, g, name="Plan view"):
    """Embed g (a Georef) as the page's only viewport. Corner points are stored as WGS 84 lat/lon
    (what every reader understands) together with the exact projection, so readers that honour the
    projection are exact and readers that interpolate corners stay within a few tens of metres."""
    pg = doc[page_no]
    H = pg.mediabox.height
    x0, y0, x1, y1 = g.frame
    corners = [(x0, y1), (x0, y0), (x1, y0), (x1, y1)]            # LL, UL, UR, LR (page y down)
    lpts = "0 0 0 1 1 1 1 0"
    gpts = " ".join(f"{v:.9f}" for c in corners for v in g.latlon(*c))
    vp = (f"[<</Type/Viewport/Name({name})/BBox[{x0:.3f} {H - y1:.3f} {x1:.3f} {H - y0:.3f}]"
          f"/Measure<</Type/Measure/Subtype/GEO/Bounds[0 0 0 1 1 1 1 0]/GPTS[{gpts}]/LPTS[{lpts}]"
          f"/GCS<</Type/PROJCS/WKT({_tm_wkt(g.lon0)})>>/PDU[/NM/SQFT/DEG]>>>>]")
    doc.xref_set_key(pg.xref, "VP", vp)


def _obj(doc, ref_or_inline):
    m = re.fullmatch(r"\s*(\d+) 0 R\s*", ref_or_inline)
    return doc.xref_object(int(m.group(1)), compressed=True) if m else ref_or_inline


def read_viewports(doc, page_no):
    """Return [(bbox, gpts, lpts, crs, measure_xref_or_None, gcs_xref_or_None)] for a page."""
    pg = doc[page_no]
    t, vp = doc.xref_get_key(pg.xref, "VP")
    if t in ("null", "undefined"):
        return []
    out = []
    for item in re.findall(r"\d+ 0 R|<<(?:[^<>]|<<(?:[^<>]|<<[^<>]*>>)*>>)*>>", vp[1:-1] if vp.startswith("[") else vp):
        v = _obj(doc, item)
        bb = re.search(r"/BBox\s*\[([^\]]*)\]", v)
        mm = re.search(r"/Measure\s*(\d+ 0 R|<<.*>>)", v, re.S)
        if not bb or not mm:
            continue
        mref = re.fullmatch(r"(\d+) 0 R", mm.group(1).strip())
        m = _obj(doc, mm.group(1))
        if "/GEO" not in m:
            continue
        g = [float(x) for x in re.search(r"/GPTS\s*\[([^\]]*)\]", m).group(1).split()]
        l = [float(x) for x in re.search(r"/LPTS\s*\[([^\]]*)\]", m).group(1).split()]
        gm = re.search(r"/GCS\s*(\d+ 0 R|<<.*?>>)", m, re.S)
        gref = re.fullmatch(r"(\d+) 0 R", gm.group(1).strip()) if gm else None
        gcs = _obj(doc, gm.group(1)) if gm else ""
        wkt = re.search(r"/WKT\s*\((.*)\)", gcs, re.S)
        crs = CRS.from_wkt(wkt.group(1)) if wkt else CRS.from_epsg(4326)
        out.append(([float(x) for x in bb.group(1).split()], g, l, crs,
                    int(mref.group(1)) if mref else None, int(gref.group(1)) if gref else None))
    return out


def reader(doc, page_no):
    """Map (lat, lon) -> page (x, y down) the way a GeoPDF reader does, from what is stored in the file.
    Returns None if the page has no usable geospatial viewport."""
    vps = read_viewports(doc, page_no)
    if not vps:
        return None
    bb, g, l, crs, _, _ = vps[0]
    H = doc[page_no].mediabox.height
    T = Transformer.from_crs(4326, crs, always_xy=True)
    EN = np.array([T.transform(g[i + 1], g[i]) for i in range(0, len(g), 2)])
    L = np.array(l).reshape(-1, 2)
    X = bb[0] + L[:, 0] * (bb[2] - bb[0])
    Y = bb[1] + L[:, 1] * (bb[3] - bb[1])
    M = np.c_[np.ones(len(EN)), EN]
    cx, *_ = np.linalg.lstsq(M, X, rcond=None)
    cy, *_ = np.linalg.lstsq(M, Y, rcond=None)

    def f(lat, lon):
        e, n = T.transform(lon, lat)
        return float(cx @ [1, e, n]), float(H - cy @ [1, e, n])
    return f


def repair_projected_gpts(doc, ref, on_ink, log=print):
    """The Irish Air Corps aerodrome chart stores Irish Transverse Mercator metres (northing, easting)
    in GPTS, which the standard reserves for lat/lon, and labels them WGS 84. Convert them to lat/lon
    and declare ITM. A page is kept only if the published runway thresholds then land on the runway
    ink; otherwise its georeferencing is removed so no reader can show a wrong position.
    Returns the list of pages left georeferenced."""
    kept = []
    for pno in range(doc.page_count):
        vps = read_viewports(doc, pno)
        if not vps:
            continue
        bb, g, l, crs, mx, gx = vps[0]
        lat_ok = all(-90 <= g[i] <= 90 and -180 <= g[i + 1] <= 180 for i in range(0, len(g), 2))
        if lat_ok or mx is None or gx is None:
            continue
        itm = CRS.from_epsg(2157)
        Ti = Transformer.from_crs(itm, 4326, always_xy=True)
        ll = [Ti.transform(g[i + 1], g[i]) for i in range(0, len(g), 2)]      # stored as (N, E)
        gp = " ".join(f"{la:.9f} {lo:.9f}" for lo, la in ll)
        doc.update_object(mx, re.sub(r"/GPTS\s*\[[^\]]*\]", f"/GPTS[{gp}]", doc.xref_object(mx, compressed=True)))
        doc.update_object(gx, f"<</Type/PROJCS/WKT({itm.to_wkt(version='WKT1_GDAL')})/EPSG 2157>>")
        f = reader(doc, pno)
        hits = sum(on_ink(doc[pno], *f(*ref[k])) for k in ("THR10", "THR28", "THR04", "THR22"))
        if hits >= 3:
            kept.append(pno)
        else:
            doc.xref_set_key(doc[pno].xref, "VP", "null")
            log(f"    page {pno + 1}: embedded georeference does not match the runways ({hits}/4) - removed")
    return kept
