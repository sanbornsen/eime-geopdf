"""Download the current EIME charts from the Irish Air Corps aeronautical data page."""
import hashlib
import html
import json
import re
import urllib.request
from dataclasses import dataclass, asdict
from datetime import datetime
from pathlib import Path

INDEX_URL = "https://military.ie/en/public-information/aeronautical-data"
BASE = "https://military.ie"
UA = {"User-Agent": "Mozilla/5.0 (eimegeo chart builder)"}


@dataclass
class Chart:
    item: str          # e.g. "EIME AD 2.24-10" or "AD 2.1 to AD 2.23"
    number: str        # e.g. "2.24-10", or "2" for the AD 2 text
    effective: str     # ISO date, e.g. "2025-10-30"
    description: str   # e.g. "Instrument Approach Chart - ILS Z RWY 10, CAT A, B"
    url: str
    file: str = ""
    md5: str = ""


def _get(url, timeout=120):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _text(cell):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", cell))).strip()


def _drive_direct(url):
    m = re.search(r"/d/([^/]+)/", url)
    return f"https://drive.google.com/uc?export=download&id={m.group(1)}" if m else url


def read_index(page_html=None):
    """Parse the chart table. Prefer the direct military.ie /media/ link in each row:
    some of the Google Drive links on the page point at the wrong file."""
    h = page_html if page_html is not None else _get(INDEX_URL).decode("utf-8", "replace")
    charts = []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", h, re.S):
        cells = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
        if len(cells) < 3:
            continue
        item, date, desc = (_text(c) for c in cells[:3])
        try:
            eff = datetime.strptime(date.title(), "%d %b %Y").date().isoformat()
        except ValueError:
            continue
        links = [html.unescape(u) for u in re.findall(r'href="([^"]+)"', cells[0])]
        media = [u for u in links if "/media/" in u and u.lower().split("?")[0].endswith(".pdf")]
        drive = [u for u in links if "drive.google.com" in u]
        if media:
            url = media[0].split("?")[0]
            url = url if url.startswith("http") else BASE + url
        elif drive:
            url = _drive_direct(drive[0])
        else:
            continue
        m = re.search(r"2\.24\s*-\s*(\d+)", item)
        number = f"2.24-{int(m.group(1))}" if m else ("2" if "2.1" in item else item)
        charts.append(Chart(item=item, number=number, effective=eff, description=desc, url=url))
    if not charts:
        raise RuntimeError(f"No charts found on {INDEX_URL} - has the page layout changed?")
    return charts


def filename(c):
    if c.number == "2":
        return "EIME-AD2-TEXT.pdf"
    n = int(c.number.split("-")[1])
    slug = re.sub(r"[^A-Za-z0-9]+", "-", c.description.split(" - ")[-1]).strip("-").upper()
    return f"EIME-AD-2.24-{n:02d}-{slug}.pdf"


def download(dest, log=print):
    """Fetch the index and every chart into dest/. Re-downloads only charts whose URL or date changed."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    state_file = dest / "index.json"
    old = {c["item"]: c for c in json.loads(state_file.read_text())} if state_file.exists() else {}
    charts = read_index()
    for c in charts:
        c.file = filename(c)
        p = dest / c.file
        prev = old.get(c.item)
        if p.exists() and prev and prev["url"] == c.url and prev["effective"] == c.effective:
            c.md5 = prev.get("md5") or hashlib.md5(p.read_bytes()).hexdigest()
            continue
        data = _get(c.url)
        if not data.startswith(b"%PDF"):
            raise RuntimeError(f"{c.item}: {c.url} did not return a PDF")
        tmp = p.with_suffix(".part")
        tmp.write_bytes(data)
        tmp.replace(p)
        c.md5 = hashlib.md5(data).hexdigest()
        log(f"  downloaded {c.item:22s} {c.effective}  {c.file}")
    # The publisher has linked the wrong file before: flag identical files under different items.
    seen = {}
    for c in charts:
        if c.md5 in seen:
            log(f"  WARNING: {c.item} is byte-identical to {seen[c.md5]} - the source link is probably wrong")
        seen[c.md5] = c.item
    state_file.write_text(json.dumps([asdict(c) for c in charts], indent=1))
    changed = [c.item for c in charts if c.item not in old or old[c.item]["effective"] != c.effective]
    return charts, changed


def compare(previous_index, current=None):
    """Compare the live index with a saved index.json (e.g. from the last release).
    Charts are matched by AD number; a chart counts as changed if its date or download link changed.
    Returns a list of human-readable change lines (empty = nothing changed)."""
    cur = {c.number: c for c in (current or read_index())}
    try:
        old = {c["number"]: c for c in json.loads(Path(previous_index).read_text())}
    except (OSError, ValueError, KeyError):
        return ["no previous index - first build"]
    lines = []
    for n, c in cur.items():
        o = old.get(n)
        if o is None:
            lines.append(f"new: {c.item} {c.description} ({c.effective})")
        elif o["effective"] != c.effective:
            lines.append(f"amended: {c.item} {c.description} ({o['effective']} -> {c.effective})")
        elif o["url"] != c.url:
            lines.append(f"replaced file: {c.item} {c.description} ({c.effective})")
    for n, o in old.items():
        if n not in cur:
            lines.append(f"withdrawn: {o['item']} {o['description']}")
    return lines
