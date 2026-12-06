"""ForeFlight Content Pack layout: <pack>/byop/<ICAO>_<Category>_<Procedure name>.pdf + manifest.json"""
import json
import re
import shutil
import zipfile
from pathlib import Path

ICAO = "EIME"


def byop_name(chart):
    """Turn the publisher's description into a ForeFlight BYOP filename, e.g.
    'Instrument Approach Chart - ILS Z RWY 10, CAT A, B' -> 'EIME_Approach_ILS Z RWY 10 (CAT A-B).pdf'"""
    if chart.number == "2":
        return f"{ICAO}_Other_AD 2 Aerodrome Information.pdf"
    d = re.sub(r"\s*[\u2013\u2014]\s*", " - ", chart.description).strip()
    low = d.lower()
    m = re.match(r"instrument (approach|departure|arrival) chart\s*(?:\[(\w+)\])?\s*-\s*(.*)", d, re.I)
    if m:
        kind, nav, title = m.group(1).title(), m.group(2), m.group(3)
        cat = kind
        if kind != "Approach":
            title = f"{nav + ' ' if nav else ''}{kind}s {title}"
    elif "aerodrome chart" == low.replace("eime ", "").strip():
        cat, title = "Taxi", "Aerodrome Chart"
    elif "vectoring" in low or "missed approach" in low:
        cat, title = "Approach", d
    else:
        cat, title = "Other", d.replace("ICAO TYPE A - ", "")
    title = re.sub(r"\[([^\]]*)\]", r"\1", title)
    title = re.sub(r",?\s*\bCAT\s+([A-D](?:\s*,\s*[A-D])*)\b",
                   lambda k: " (CAT " + "-".join(re.findall(r"[A-D]", k.group(1))) + ")", title)
    title = title.replace("RWYS", "RWY").replace("/", "-")
    title = re.sub(r"\s+", " ", re.sub(r'[\\:*?"<>|]', "", title)).strip(" ,-")
    return f"{ICAO}_{cat}_{title}.pdf"


def build(out_dir, files, effective, name="EIME Casement Content Pack", log=print):
    """files: list of (source_path, byop_filename). Returns path of the zip."""
    out_dir = Path(out_dir)
    pack = out_dir / name
    if pack.exists():
        shutil.rmtree(pack)
    (pack / "byop").mkdir(parents=True)
    for src, fn in files:
        shutil.copyfile(src, pack / "byop" / fn)
    manifest = {
        "name": "EIME Casement (Baldonnel) - Irish Air Corps charts",
        "abbreviation": f"EIME.{effective.replace('-', '')}",
        "version": float(effective.replace("-", "")[2:6]) / 100 + 0.0,
        "effectiveDate": effective.replace("-", "") + "T00:00:00Z",
        "organizationName": "Georeferenced with eimegeo from Irish Air Corps AIP data (military.ie)",
    }
    (pack / "manifest.json").write_text(json.dumps(manifest, indent=2))
    z = out_dir / f"{name}.zip"
    if z.exists():
        z.unlink()
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(pack.rglob("*")):
            zf.write(p, p.relative_to(out_dir))
    log(f"  wrote {z} ({z.stat().st_size / 1e6:.0f} MB, {len(files)} plates)")
    return z
