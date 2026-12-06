"""eimegeo: build a georeferenced ForeFlight Content Pack for EIME from the official Irish Air Corps charts.

    python -m eimegeo                 # download what changed, georeference, check, pack
    python -m eimegeo --offline       # reuse charts already in the cache folder
    python -m eimegeo --check OLD     # only compare the live chart list with OLD index.json
"""
import os
import argparse
import json
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pymupdf

from . import fetch, aip, georef, geopdf, pack


def _ink_test(thresh):
    cache = {}

    def on_ink(page, x, y, r_pt=2.0):
        key = (page.parent.name, page.number)
        if key not in cache:
            cache[key] = georef._ink(page)
        img, zoom = cache[key]
        return georef._dark_near(img, zoom, x, y, r_pt, thresh)
    return on_ink


def check_image(doc, pno, f, ref, out_png, around="THR10", span=(30, 45)):
    """Plot the published points (red crosses) on a copy of the page around the aerodrome."""
    d = pymupdf.open()
    d.insert_pdf(doc, from_page=pno, to_page=pno)
    pg = d[0]
    sh = pg.new_shape()
    k = span[0] / 30                       # marker size follows the zoom of the check image
    for la, lo in ref.values():
        x, y = f(la, lo)
        sh.draw_circle((x, y), 0.9 * k)
        sh.draw_line((x - 3 * k, y), (x + 3 * k, y))
        sh.draw_line((x, y - 3 * k), (x, y + 3 * k))
    sh.finish(color=(1, 0, 0), width=0.3 * k)
    sh.commit()
    cx, cy = f(*ref[around])
    clip = pymupdf.Rect(cx - span[0] / 2, cy - span[0] / 2, cx + span[1], cy + span[0])
    pg.get_pixmap(dpi=max(200, int(900 * 30 / span[0])), clip=clip & pg.rect).save(out_png)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="eimegeo", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cache", default="cache", help="folder for downloaded charts (default: cache)")
    ap.add_argument("--out", default="build", help="output folder (default: build)")
    ap.add_argument("--offline", action="store_true", help="do not download; use cache/index.json")
    ap.add_argument("--labels", default="labels.json",
                    help="optional manual tick labels per chart number, e.g. {\"2.24-35\": [-6.6667, 53.5]}")
    ap.add_argument("--check", metavar="INDEX_JSON",
                    help="only compare the live chart list with a saved index.json and report changes")
    args = ap.parse_args(argv)

    if args.check:
        changes = fetch.compare(args.check)
        print("\n".join(changes) if changes else "no chart changes")
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
                fh.write(f"changed={'true' if changes else 'false'}\n")
                fh.write("changes<<EOF\n" + ("\n".join(changes) or "none") + "\nEOF\n")
        return 0

    cache, out = Path(args.cache), Path(args.out)
    (out / "plates").mkdir(parents=True, exist_ok=True)
    (out / "checks").mkdir(parents=True, exist_ok=True)

    print("1. Charts")
    if args.offline:
        charts = [fetch.Chart(**c) for c in json.loads((cache / "index.json").read_text())]
        changed = []
    else:
        charts, changed = fetch.download(cache)
        print(f"  {len(charts)} items on {fetch.INDEX_URL}; new or amended since last run: {', '.join(changed) or 'none'}")

    ad2 = next((cache / c.file for c in charts if c.number == "2"), None)
    print("2. Reference coordinates (AD 2)")
    ref = aip.reference_points(ad2)
    overrides = json.loads(Path(args.labels).read_text()) if Path(args.labels).exists() else {}

    print("3. Georeferencing")
    rows, files, failures = [], [], []
    for c in charts:
        src = cache / c.file
        name = pack.byop_name(c)
        doc = pymupdf.open(src)
        print(f"  {name[:-4]}")
        row = dict(item=c.item, effective=c.effective, plate=name[:-4], status="plain PDF")
        try:
            g = georef.georeference(doc[0], ref, labels=overrides.get(c.number))
        except ValueError as e:
            g = None
            if "_Other_" not in name:          # obstacle charts and documents are fine as plain PDFs
                row["status"] = f"NOT georeferenced: {e}"
                failures.append(c.item)
        if g is not None:
            problems = georef.quality_problems(g)
            if problems:
                row["status"] = "NOT georeferenced: " + "; ".join(problems)
                failures.append(c.item)
            else:
                geopdf.write_viewport(doc, 0, g)
                f = geopdf.reader(doc, 0)   # check what a reader will see, not the model
                m = g.metrics
                rb = [np.hypot(*np.subtract(f(*ref[k]), g.page_xy(*ref[k]))) for k in ref]
                row.update(status="georeferenced", scale=f"1:{g.scale:,}", labels=g.labels, ticks=m["ticks"],
                           fit_pt=round(m["rms_pt"], 4), holdout_m=round(m.get("holdout_m", float("nan")), 1),
                           bal_symbol_m=round(m["bal_symbol_m"], 1) if "bal_symbol_m" in m else None,
                           thresholds_on_runway=f"{m['thresholds_on_ink']}/4", readback_pt=round(max(rb), 4))
                check_image(doc, 0, f, ref, out / "checks" / f"{name[:-4]}.png")
        else:
            # charts without a graticule: repair georeferencing the publisher embedded, if any
            kept = geopdf.repair_projected_gpts(doc, ref, _ink_test(200), log=print)
            if kept:
                f = geopdf.reader(doc, kept[0])
                row.update(status=f"georeferenced (publisher's data, repaired; page {', '.join(str(k + 1) for k in kept)})",
                           thresholds_on_runway="4/4")
                check_image(doc, kept[0], f, ref, out / "checks" / f"{name[:-4]}.png", span=(300, 420))
        dst = out / "plates" / name
        doc.save(dst, garbage=0, deflate=True)
        files.append((dst, name))
        rows.append(row)
        print(f"      {row['status']}")

    print("4. Content Pack")
    effective = max(c.effective for c in charts)
    z = pack.build(out, files, effective)

    report = out / "report.md"
    lines = [f"# EIME Content Pack build report\n", f"Built {date.today().isoformat()} from {fetch.INDEX_URL}\n",
             f"Latest chart date: {effective}. New or amended since previous run: {', '.join(changed) or 'none'}\n",
             "| Plate | Effective | Status | Scale | Labels | Ticks | Fit (pt) | Held-out ticks (m) | BAL vs symbol (m) | Thresholds on runway |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        lines.append(f"| {r['plate']} | {r['effective']} | {r['status']} | {r.get('scale', '')} | {r.get('labels', '')} | "
                     f"{r.get('ticks', '')} | {r.get('fit_pt', '')} | {r.get('holdout_m', '')} | {r.get('bal_symbol_m') or ''} | "
                     f"{r.get('thresholds_on_runway', '')} |")
    lines.append("\nCheck images (red crosses = published BAL DVOR and runway thresholds) are in `checks/`.")
    report.write_text("\n".join(lines) + "\n")
    (out / "index.json").write_text((cache / "index.json").read_text())
    (out / "report.json").write_text(json.dumps(rows, indent=1))
    print(f"\nDone: {z}\nReport: {report}")
    if failures:
        print(f"WARNING: {len(failures)} chart(s) could not be georeferenced safely and are included as plain PDFs: "
              f"{', '.join(failures)}. See {report}.")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
