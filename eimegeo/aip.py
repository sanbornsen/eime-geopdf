"""Reference coordinates (WGS 84) used to label and check the charts, read from the EIME AD 2 text."""
import re
import pymupdf

# Values from EIME AD 2 (19 MAR 2026). Used if the AD 2 text cannot be parsed.
DEFAULT = {
    "BAL": (53.2998889, -6.4477778),       # DVOR/DME 531759.6N 0062652.0W
    "THR10": (53.3046861, -6.4688194),     # 531816.87N 0062807.75W
    "THR28": (53.3016250, -6.4446306),     # 531805.85N 0062640.67W
    "THR04": (53.2935833, -6.4538139),     # 531736.90N 0062713.73W
    "THR22": (53.3035056, -6.4394472),     # 531812.62N 0062622.01W
}


def _dms(s):
    """'531816.87N' / '0062807.75W' -> decimal degrees"""
    s = s.replace(" ", "")
    m = re.fullmatch(r"(\d{2,3})(\d{2})(\d{2}(?:\.\d+)?)([NSEW])", s)
    d, mi, se, h = m.groups()
    v = int(d) + int(mi) / 60 + float(se) / 3600
    return -v if h in "SW" else v


def reference_points(ad2_pdf=None, log=print):
    """Parse threshold and BAL coordinates from the AD 2 text; fall back to DEFAULT per point."""
    pts = dict(DEFAULT)
    if not ad2_pdf:
        return pts
    try:
        txt = "\n".join(p.get_text() for p in pymupdf.open(ad2_pdf))
    except Exception as e:  # noqa: BLE001
        log(f"  could not read AD 2 text ({e}); using built-in coordinates")
        return pts
    flat = re.sub(r"\s+", " ", txt)
    LAT, LON = r"(\d{6}(?:\.\d+)?\s?N)", r"(\d{7}(?:\.\d+)?\s?W)"
    found = {}
    # runway table: "10 101.917° ... THR: 531816.87N 0062807.75W"
    for rwy, lat, lon in re.findall(rf"\b(04|10|22|28) \d{{3}}\.\d+°.*?THR: {LAT} {LON}", flat):
        found.setdefault("THR" + rwy, (_dms(lat), _dms(lon)))
    m = re.search(rf"\bBAL 115\.8 ?MHz.*?{LAT} {LON}", flat)
    if m:
        found["BAL"] = (_dms(m.group(1)), _dms(m.group(2)))
    for k, v in found.items():
        d = max(abs(v[0] - DEFAULT[k][0]), abs(v[1] - DEFAULT[k][1])) * 111e3
        if d > 1:
            log(f"  {k} in the AD 2 text differs from the built-in value by {d:.0f} m - using the AD 2 value")
        pts[k] = v
    missing = sorted(set(DEFAULT) - set(found))
    if missing:
        log(f"  not found in AD 2 text, using built-in values: {', '.join(missing)}")
    return pts
