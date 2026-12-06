# eimegeo: georeferenced EIME Casement (Baldonnel) charts for ForeFlight

Builds a **ForeFlight Content Pack** of the official Irish Air Corps charts for Casement Aerodrome
(EIME). The approach, departure and radar charts and the airport diagram are turned into geospatial
PDFs, so ForeFlight shows your aircraft on them and can overlay them on the moving map
(*Plates on Maps*). You don't need a Jeppesen military chart subscription. ForeFlight
**Essential** or above supports georeferenced BYOP plates.

One command downloads the current charts from
[military.ie](https://military.ie/en/public-information/aeronautical-data), georeferences them,
checks every chart against the published runway and VOR coordinates, and zips the pack.

> **For situational awareness only.** This project is not affiliated with or endorsed by the Irish
> Air Corps, the Irish Aviation Authority or ForeFlight. Georeferencing is derived by software and can
> be wrong. Always fly from the official charts and your certified avionics, and check NOTAMs and
> amendments before flight.

## Download a ready-made pack

Every Monday a GitHub Action checks military.ie for new, amended or withdrawn charts. When anything
has changed, it rebuilds the pack and publishes it on the
[**Releases**](https://github.com/sanbornsen/eime-geopdf/releases/latest) page. Download
`EIME.Casement.Content.Pack.zip` from the latest release. Each release lists which charts changed
and includes the accuracy report (`report.md`).

Watch the repository (Watch → Custom → Releases) to be notified when a new pack is published.

## Build it yourself

Requires Python 3.10+.

```bash
git clone https://github.com/sanbornsen/eime-geopdf.git
cd eime-geopdf
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python -m eimegeo
```

Output, in `build/`:

| File | What it is |
|---|---|
| `EIME Casement Content Pack.zip` | Import into ForeFlight |
| `report.md` | Per-chart accuracy checks: read this after every build |
| `checks/*.png` | Each chart around the aerodrome, with the published thresholds and BAL DVOR as red crosses |
| `plates/` | The individual PDFs |

### Load into ForeFlight
1. Send the zip to your iPad: AirDrop, the Files app, or ForeFlight Web → Custom Content.
2. Open it with ForeFlight. It appears under **More → Custom Content**.
3. **Airports → EIME → Procedures**: plates are grouped as Approach, Departure, Taxi and Other.
4. Open a plate to see your position on it. On the Maps view, open a plate to overlay it.

## Updating after an amendment (local build)

```bash
python -m eimegeo
```

Only new or amended charts are downloaded (`cache/index.json` remembers what you have). The console
and `report.md` list what changed. Check `report.md` and the images in `build/checks/`, then
re-import the zip into ForeFlight.

The exit code is 2 if any chart could not be georeferenced safely. That chart is still included,
as a plain PDF, and the report says why.

## How it works

The Irish Air Corps charts are vector PDFs. Each plan view has a tick mark for every minute of
latitude and longitude on all four edges.

1. **Find the graticule** (`eimegeo/graticule.py`): read the tick positions straight from the PDF
   drawing commands, so there is no OCR and no image matching. Typically 80–200 ticks per chart.
2. **Label the 10′ ticks** (`eimegeo/georef.py`): try every possible labelling and keep the one that
   puts the published runway thresholds on the chart's runway symbol. The symbol is the pair of
   rectangles at the true runway bearings 102°/041°, which picks out Casement rather than Dublin or
   Weston. It must also put the BAL DVOR on its symbol where the chart has one.
3. **Fit the projection**: transverse Mercator plus an affine transform, fitted to every tick by
   least squares. On the current charts this matches the ticks to < 0.01 pt.
4. **Check it independently**:
   - the bottom-edge ticks are held out and predicted (typically < 60 m);
   - the BAL DVOR is compared with its symbol (typically 40–80 m, about 0.2 mm on paper);
   - the four runway thresholds must land on the runway symbol.

   Charts that fail are not georeferenced.
5. **Write the GeoPDF** (`eimegeo/geopdf.py`): embed an ISO 32000 geospatial viewport covering the
   plan view only. The WGS 84 corner coordinates are stored together with the exact projection. The
   chart's own content is not modified. The file is then read back the way a GeoPDF reader would, to
   confirm the published points land where the model says.
6. **Aerodrome chart**: the publisher already embeds georeferencing, but writes Irish Transverse
   Mercator metres where the standard requires latitude/longitude, which readers can't use. These are
   converted. A page is kept only if the runway thresholds then land on the runways. Otherwise its
   georeferencing is removed.
7. **Pack** (`eimegeo/pack.py`): ForeFlight BYOP names (`EIME_Approach_ILS Z RWY 10 (CAT A-B).pdf`)
   plus `manifest.json`.

Reference coordinates (thresholds and BAL DVOR/DME) are read from the AD 2 text on every run. Built-in
values are used only if that fails.

### If a chart can't be labelled automatically
If a future chart layout defeats the automatic labelling, the build says so. You can then give the
first 10′ major tick on the longitude edge and on the latitude edge by hand, in `labels.json`, in
decimal degrees:

```json
{ "2.24-35": [-6.6666667, 53.5] }
```

## Automation
`.github/workflows/weekly-release.yml` runs every Monday at 06:17 UTC. You can also run it by hand
from the Actions tab (*Run workflow*; tick *force* to rebuild even without chart changes). It compares
the live chart list with the `index.json` attached to the latest release
(`python -m eimegeo --check previous/index.json`). It builds and releases only when a chart was
added, amended, replaced or withdrawn.

## Notes
- Chart PDFs are not stored in the git history. Local builds download them from the official
  source (`cache/` and `build/` are git-ignored). The weekly releases attach the built pack.
- Some Google Drive links on the military.ie page point to the wrong file. The tool uses the direct
  military.ie links and warns if two items download as identical files.

## License
Code: MIT (see `LICENSE`). The charts themselves are published by the Irish Air Corps and remain theirs.
