#!/usr/bin/env python3
"""Gets the roads the other scripts need from OpenStreetMap: Geofabrik's daily
files of the Netherlands and what lies just over the border.

  scripts/osm.py fetch   download them (about 3.5 GB) and keep, in .build/osm/,
                         one file per script: splits, roundabouts, lights and
                         junctions and
                         roads .json
  scripts/osm.py test    check the reading

Needs osmium-tool and Python 3.9. Data (c) OpenStreetMap contributors, ODbL 1.0.
"""
import json, os, re, subprocess, sys, time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, ".build", "osm")
SITE = "https://download.geofabrik.de/europe/"
REGIONS = ["netherlands", "belgium", "germany/nordrhein-westfalen", "germany/niedersachsen", "germany/rheinland-pfalz"]
BOX = "3.3,50.7,7.5,53.7"  # west, south, east, north
BIG = ("motorway", "trunk")
ROADS = BIG + ("primary", "secondary", "tertiary", "unclassified", "residential", "living_street")
KINDS = ROADS + tuple(road + "_link" for road in ROADS)
SETS = ("splits", "roundabouts", "lights", "junctions", "roads")
NUMBERED = re.compile(r"(?:^|;) ?[AN] ?[1-9]")
LANES = ("turn:lanes", "turn:lanes:forward", "turn:lanes:backward")


def text(raw):
    """OPL writes odd characters as %hex%."""
    return re.sub(r"%([0-9a-f]+)%", lambda m: chr(int(m[1], 16)), raw)


def element(line):
    """A node or way from a line of OPL, as Overpass gives it."""
    fields = line.rstrip("\n").split(" ")
    found = {"type": {"n": "node", "w": "way"}[line[0]], "id": int(fields[0][1:]), "tags": {}}
    for field in fields[1:]:
        kind, rest = field[:1], field[1:]
        if kind == "T" and rest:
            found["tags"] = {text(k): text(v) for k, _, v in (tag.partition("=") for tag in rest.split(","))}
        elif kind == "x" and rest:
            found["lon"] = float(rest)
        elif kind == "y" and rest:
            found["lat"] = float(rest)
        elif kind == "N" and rest:
            places = [re.fullmatch(r"n(\d+)x([-\d.]+)y([-\d.]+)", node) for node in rest.split(",")]
            # A way cut off at a file's edge: only the nodes that are known.
            found["nodes"] = [int(p[1]) for p in places if p]
            found["geometry"] = [{"lat": float(p[3]), "lon": float(p[2])} for p in places if p]
    return found


def choose(lines):
    """Per script the elements it needs. Nodes come before ways."""
    sets, signals, used = {name: [] for name in SETS}, {}, {"lights": set(), "junctions": set()}
    for line in lines:
        e = element(line)
        if e["type"] == "node":
            if e["tags"].get("highway") == "traffic_signals" and "lat" in e:
                signals[e["id"]] = e
            continue
        tags, kind = e["tags"], e["tags"].get("highway")
        if kind not in KINDS or len(e.get("nodes", ())) < 2:
            continue
        lit = [node for node in e["nodes"] if node in signals]
        if kind.replace("_link", "") in BIG:
            sets["splits"].append(e)
        if tags.get("junction") in ("roundabout", "circular"):
            sets["roundabouts"].append(e)
        if kind in ROADS and NUMBERED.search(tags.get("ref", "")):
            sets["roads"].append(e)
        if lit:
            sets["lights"].append(e)
            used["lights"].update(lit)
        if any(key in tags for key in LANES):
            sets["junctions"].append(e)
        if kind in BIG:
            used["junctions"].update(lit)
    for name, nodes in used.items():
        sets[name] += [signals[node] for node in sorted(nodes)]
    return sets


def read(region):
    base = os.path.join(CACHE, region.replace("/", "-"))
    def osmium(*arguments):
        subprocess.run(["osmium", *arguments, "--no-progress", "--overwrite"], check=True)
    osmium("tags-filter", base + ".pbf", "n/highway=traffic_signals", "w/highway=" + ",".join(KINDS), "-o", base + "-roads.pbf")
    os.remove(base + ".pbf")
    osmium("extract", "-b", BOX, base + "-roads.pbf", "-o", base + "-box.pbf")
    osmium("add-locations-to-ways", base + "-box.pbf", "-f", "opl,add_metadata=false", "-o", base + ".opl")
    with open(base + ".opl", encoding="utf-8") as lines:
        sets = choose(lines)
    # Road numbers are for the Netherlands only: over the border an A or N is
    # another kind of road.
    if region != "netherlands":
        sets["roads"] = []
    os.remove(base + ".opl")
    print(region, {name: len(found) for name, found in sets.items()}, flush=True)
    return sets


def download(region, tries=15):
    """One region's file. A connection that stalls for 30 s is dropped, and the
    next try goes on where it stopped."""
    place = os.path.join(CACHE, region.replace("/", "-") + ".pbf")
    if os.path.exists(place):
        os.remove(place)
    for n in range(1, tries + 1):
        code = subprocess.run(["curl", "-fsSL", "-C", "-", "--connect-timeout", "20", "--speed-limit", "100000",
                               "--speed-time", "30", "-o", place, SITE + region + "-latest.osm.pbf"]).returncode
        size = os.path.getsize(place) // 1_000_000 if os.path.exists(place) else 0
        print(f"{time.strftime('%H:%M:%S')} {region}: {size} MB, " + (f"try {n} broke off ({code})" if code else "done"), flush=True)
        if code == 0:
            return
        time.sleep(min(5 * n, 30))
    sys.exit(f"{region} could not be downloaded")


def fetch():
    os.makedirs(CACHE, exist_ok=True)
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(download, REGIONS))
    print("downloaded", flush=True)
    whole = {name: {} for name in SETS}
    with ProcessPoolExecutor(2) as pool:
        for sets in pool.map(read, REGIONS):
            for name, found in sets.items():
                for e in found:
                    # On the border both files have it: the more complete one.
                    old = whole[name].get((e["type"], e["id"]))
                    if not old or len(e.get("nodes", ())) > len(old.get("nodes", ())):
                        whole[name][e["type"], e["id"]] = e
    for name, found in whole.items():
        with open(path(name), "w") as file:
            json.dump({"elements": [found[key] for key in sorted(found)]}, file)
        print(name, len(found), flush=True)


def path(name):
    return os.path.join(CACHE, name + ".json")


def elements(name):
    with open(path(name)) as file:
        return json.load(file)["elements"]


def test():
    lines = ["n5 Thighway=traffic_signals x4.5 y52.1\n", "n6 Thighway=traffic_signals x4.6 y52.1\n",
             "w1 Thighway=trunk,ref=N44,name=A%20%b%2c%c Nn4x4.4y52.1,n5x4.5y52.1\n",
             "w2 Thighway=primary,turn:lanes=left%7c%through Nn6x4.6y52.1,n7x4.7y52.1,n8\n",
             "w3 Thighway=residential,junction=roundabout Nn9x4.7y52.1,n10x4.7y52.2\n", "w4 Thighway=footway Nn5x4.5y52.1,n9x4.7y52.1\n"]
    sets = choose(lines)
    ids = {name: [e["id"] for e in found] for name, found in sets.items()}
    assert ids == {"splits": [1], "roundabouts": [3], "lights": [1, 2, 5, 6], "junctions": [2, 5], "roads": [1]}, ids
    assert sets["splits"][0]["tags"]["name"] == "A b,c"
    assert sets["junctions"][0]["tags"]["turn:lanes"] == "left|through"
    assert sets["junctions"][0]["nodes"] == [6, 7] and sets["junctions"][0]["geometry"][0] == {"lat": 52.1, "lon": 4.6}
    print("ok")


if __name__ == "__main__":
    {"fetch": fetch, "test": test}.get(sys.argv[1] if len(sys.argv) > 1 else "", lambda: sys.exit(__doc__))()
