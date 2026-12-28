#!/usr/bin/env python3
"""Makes out/limits.bin: the speed limit of every Dutch road that
has one, from Rijkswaterstaat's Wegkenmerkendatabase (WKD, CC0).

  scripts/limits.py fetch   download the newest month (about 320 MB) into
                          .build/limits/
  scripts/limits.py build   write limits.bin from it
  scripts/limits.py test    check the rules and the coordinate conversion

The file, little endian: "NVL1", the number of tiles, per tile its key and
the place its lines start (UInt32 each), then the end of the last one. A tile is
0.02° of latitude by 0.03° of longitude, key = row * 4096 + column. A line in a
tile: limit by day / 5, limit from 19:00 to 6:00 / 5 (a byte each), the number
of points, then per point latitude and longitude in 0.00001°, as the step from
the one before (the first from the tile's corner). Those numbers are varints, the
steps zigzag. A line is in every tile it touches. Needs only Python 3.9.
"""
import math, multiprocessing, os, re, sqlite3, struct, sys, urllib.request, zipfile
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, ".build", "limits")
SOURCE = os.path.join(CACHE, "Snelheden.gpkg")
OUT = os.path.join(ROOT, "out", "limits.bin")
SITE = "https://downloads.rijkswaterstaatdata.nl/wkd/geogegevens/Geopackage/Maximum%20snelheden/"
TILE = (2000, 3000)  # in 0.00001°
PATHS = ("FP", "VP")  # cycle and foot paths


def fetch():
    os.makedirs(CACHE, exist_ok=True)
    index = urllib.request.urlopen(SITE, timeout=30).read().decode()
    months = set(re.findall(r"(\d\d)-(\d\d)-(\d{4})\.zip", index))
    day, month, year = max(months, key=lambda d: d[::-1])
    name, path = f"{day}-{month}-{year}.zip", os.path.join(CACHE, "limits.zip")
    print("downloading", name, flush=True)
    urllib.request.urlretrieve(SITE + name, path)
    with zipfile.ZipFile(path) as z:
        inside = next(n for n in z.namelist() if n.endswith(".gpkg"))
        with z.open(inside) as source, open(SOURCE, "wb") as out:
            while chunk := source.read(1 << 20):
                out.write(chunk)
    os.remove(path)
    print(SOURCE)


def limits(kind, day, begins, ends, night):
    """(by day, by night) in km/h, or None when the road gives no clear one."""
    if kind in PATHS or not day or not day.isdigit() or int(day) < 15:
        return None
    day = int(day)
    if (begins, ends) == (6, 19) and night:
        return day, int(night)
    if begins is not None or ends is not None or night:
        return None
    # Slip roads are down as 130 all day beside motorways that are 100 by day.
    if day >= 120 and kind != "HR":
        return None
    return day, day


def wgs84(x, y):
    """From the Dutch grid (RD) to latitude and longitude, within 0.3 m."""
    dx, dy = (x - 155000) * 1e-5, (y - 463000) * 1e-5
    lat = 3235.65389 * dy - 32.58297 * dx**2 - .2475 * dy**2 - .84978 * dx**2 * dy - .0655 * dy**3 \
        - .01709 * dx**2 * dy**2 - .00738 * dx + .0053 * dx**4 - .00039 * dx**2 * dy**3 + .00033 * dx**4 * dy \
        - .00012 * dx * dy
    lon = 5260.52916 * dx + 105.94684 * dx * dy + 2.45656 * dx * dy**2 - .81885 * dx**3 + .05594 * dx * dy**3 \
        - .05607 * dx**3 * dy + .01199 * dy - .00256 * dx**3 * dy**2 + .00128 * dx * dy**4 + .00022 * dy**2 \
        - .00022 * dx**2 + .00026 * dx**5
    return 52.1551744 + lat / 3600, 5.38720621 + lon / 3600


def simplify(line, tolerance=1.5):
    if len(line) < 3:
        return line
    (ax, ay), (bx, by) = line[0], line[-1]
    dx, dy = bx - ax, by - ay
    span = math.hypot(dx, dy)
    far, at = 0, 0
    for i, (x, y) in enumerate(line[1:-1], 1):
        d = abs(dx * (y - ay) - dy * (x - ax)) / span if span else math.hypot(x - ax, y - ay)
        if d > far:
            far, at = d, i
    if far <= tolerance:
        return [line[0], line[-1]]
    return simplify(line[:at + 1], tolerance)[:-1] + simplify(line[at:], tolerance)


def points(blob):
    start = 8 + (0, 32, 48, 48, 64)[(blob[3] >> 1) & 7]
    count, = struct.unpack_from("<I", blob, start + 5)
    flat = struct.unpack_from(f"<{2 * count}d", blob, start + 9)
    return list(zip(flat[::2], flat[1::2]))


def varint(n):
    out = bytearray()
    while n > 127:
        out.append(n & 127 | 128)
        n >>= 7
    out.append(n)
    return out


def zigzag(n):
    return varint(n * 2 if n >= 0 else -n * 2 - 1)


def tiles(line):
    """The parts of a line per tile it touches: (tile, points)."""
    parts = {}
    for a, b in zip(line, line[1:]):
        steps = max(1, math.ceil(max(abs(b[0] - a[0]), abs(b[1] - a[1])) / 50))
        touched = {(round(a[0] + (b[0] - a[0]) * i / steps) // TILE[0],
                    round(a[1] + (b[1] - a[1]) * i / steps) // TILE[1]) for i in range(steps + 1)}
        for tile in touched:
            runs = parts.setdefault(tile, [])
            if runs and runs[-1][-1] == a:
                runs[-1].append(b)
            else:
                runs.append([a, b])
    return [(tile, run) for tile, runs in parts.items() for run in runs]


def encode(tile, line, head):
    """`head`: the two bytes that say what the line is."""
    out = bytearray(head) + varint(len(line))
    last = (tile[0] * TILE[0], tile[1] * TILE[1])
    for p in line:
        out += zigzag(p[0] - last[0]) + zigzag(p[1] - last[1])
        last = p
    return out


def part(ids):
    """The tiles of a range of rows."""
    found, km = defaultdict(bytearray), Counter()
    db = sqlite3.connect(f"file:{SOURCE}?mode=ro", uri=True)
    rows = db.execute("SELECT geom, BST_CODE, MAXSHD, BEGINTIJD, EINDTIJD, MAXSHD_ALT, NAAR - VAN "
                      "FROM Snelheden WHERE id >= ? AND id < ?", ids)
    for geom, kind, day, begins, ends, night, length in rows:
        limit = limits(kind, day, begins, ends, night)
        if not limit or not geom:
            continue
        km[limit] += (length or 0) / 1000
        line = [tuple(round(v * 1e5) for v in wgs84(*p)) for p in simplify(points(geom))]
        line = [p for i, p in enumerate(line) if i == 0 or p != line[i - 1]]
        for tile, run in tiles(line):
            found[tile] += encode(tile, run, (limit[0] // 5, limit[1] // 5))
    return dict(found), km


def save(path, name, everything):
    """Writes the lines of every tile; `name` is the file's first four bytes."""
    keys = sorted(everything)
    offset = 8 + 8 * len(keys) + 4
    head, body = bytearray(name) + struct.pack("<I", len(keys)), bytearray()
    for tile in keys:
        head += struct.pack("<II", tile[0] * 4096 + tile[1], offset + len(body))
        body += everything[tile]
    head += struct.pack("<I", offset + len(body))
    with open(path, "wb") as out:
        out.write(head + body)


def build():
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    db = sqlite3.connect(f"file:{SOURCE}?mode=ro", uri=True)
    last, = db.execute("SELECT max(id) FROM Snelheden").fetchone()
    step = last // 64 + 1
    everything, km = defaultdict(bytearray), Counter()
    with multiprocessing.Pool(min(8, os.cpu_count() or 1)) as pool:
        for found, lengths in pool.imap(part, [(i, i + step) for i in range(0, last + 1, step)]):
            km += lengths
            for tile, data in found.items():
                everything[tile] += data
    save(OUT, b"NVL1", everything)
    for limit, length in km.most_common():
        print(f"{limit[0]:>4} {'by day, ' + str(limit[1]) + ' by night' if limit[0] != limit[1] else '':<20}{length:>8.0f} km")
    print(f"{sum(km.values()):.0f} km of road, {len(everything)} tiles, {os.path.getsize(OUT) / 1e6:.1f} MB")


def test():
    cases = [
        (("HR", "100", 6, 19, 130), (100, 130)),
        (("RB", "50", None, None, None), (50, 50)),
        (("HR", "130", None, None, None), (130, 130)),
        (("OPR", "130", None, None, None), None),   # wrong in the source
        (("OPR", "100", 6, 19, 120), (100, 120)),
        (("FP", "30", None, None, None), None),
        (("RB", "NVT", None, None, None), None),
        (("RB", None, None, None, None), None),
        (("RB", "50", 7, 16, 30), None),            # a window of its own
        (("RB", "5", None, None, None), None),
    ]
    for given, wanted in cases:
        assert limits(*given) == wanted, f"{given}: {limits(*given)}, not {wanted}"
    # The tower in Amersfoort, the grid's own origin, and a point near Twello
    # as PDOK gives it.
    assert max(abs(a - b) for a, b in zip(wgs84(155000, 463000), (52.1551744, 5.38720621))) < 1e-9
    assert max(abs(a - b) for a, b in zip(wgs84(186811.53, 489483.58), (52.3922767, 5.8545402))) < 5e-6
    assert varint(300) == b"\xac\x02" and zigzag(-3) == b"\x05" and zigzag(3) == b"\x06"
    # A line over a tile's edge is in both tiles.
    assert {t for t, _ in tiles([(1990, 10), (2010, 10)])} == {(0, 0), (1, 0)}
    assert simplify([(0, 0), (50, 1), (100, 0)]) == [(0, 0), (100, 0)]
    print("limit rules passed")


if __name__ == "__main__":
    {"fetch": fetch, "build": build, "test": test}.get(sys.argv[1] if len(sys.argv) > 1 else "", lambda: print(__doc__))()
