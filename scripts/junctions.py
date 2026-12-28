#!/usr/bin/env python3
"""Makes out/junctions.bin: the lane arrows on Dutch roads, for the
lanes at crossroads and traffic lights.

  scripts/junctions.py fetch   download the roads that have lane arrows, and the
                             traffic lights on motorways and trunk roads, into
                             .build/junctions/, a tile at a time; run it again
                             to pick up tiles a busy server refused
  scripts/junctions.py build   write junctions.bin from what was downloaded
  scripts/junctions.py test    check how lane tags are read

The file, all numbers little-endian: "NVJ1", the number of roads (uint32), then
per road and driving direction, south to north: where it ends (latitude and
longitude, int32, 1e-5 degrees), its direction there (degrees / 2), its length
(metres / 2, at most 255), its number of lanes and a byte per lane, left to
right: a bit per arrow (ARROWS), 0 for a lane that ends or that cars may not
use. Then, to the end, the lights on motorways and trunk roads: latitude
and longitude.

Data (c) OpenStreetMap contributors, ODbL 1.0. Needs only Python 3.9.
"""
import json, math, os, queue, struct, sys, threading, time, urllib.parse, urllib.request

from lanes import ROOT, SERVERS, TILES
from roundabouts import ROADS

CACHE = os.path.join(ROOT, ".build", "junctions")
OUT = os.path.join(ROOT, "out", "junctions.bin")
ARROWS = ["sharp_left", "left", "slight_left", "through", "slight_right", "right", "sharp_right"]
THROUGH = 1 << ARROWS.index("through")


def tile_path(tile):
    return os.path.join(CACHE, f"{tile[0]}_{tile[1]}.json")


def fetch():
    """One request at a time to each server, the servers side by side."""
    os.makedirs(CACHE, exist_ok=True)
    todo = queue.Queue()
    for tile in TILES:
        if not os.path.exists(tile_path(tile)):
            todo.put((tile, 0))

    def work(server):
        while True:
            try:
                tile, tries = todo.get_nowait()
            except queue.Empty:
                return
            la, lo = tile
            box = f"({la},{lo},{la + .5:.2f},{lo + .7:.2f})"
            roads = f'[highway~"^({ROADS})(_link)?$"]'
            q = (f'[out:json][timeout:90];(way{box}{roads}["turn:lanes"];'
                 f'way{box}{roads}["turn:lanes:forward"];way{box}{roads}["turn:lanes:backward"];);out body geom;'
                 f'way{box}[highway~"^(motorway|trunk)$"];node(w)[highway=traffic_signals];out body;')
            try:
                req = urllib.request.Request(server, urllib.parse.urlencode({"data": q}).encode(),
                                             {"User-Agent": "junction-extract/1.0"})
                data = json.load(urllib.request.urlopen(req, timeout=100))
                if "remark" in data:
                    raise RuntimeError(data["remark"])
                with open(tile_path(tile) + ".part", "w") as file:
                    json.dump(data, file)
                os.rename(tile_path(tile) + ".part", tile_path(tile))
                print(la, lo, len(data["elements"]), "found", flush=True)
            except Exception as error:
                print(la, lo, "refused:", str(error)[:70], flush=True)
                if tries < 2:
                    todo.put((tile, tries + 1))
                time.sleep(5)
            time.sleep(1)

    threads = [threading.Thread(target=work, args=(s,)) for s in SERVERS]
    for t in threads: t.start()
    for t in threads: t.join()
    print("missing tiles:", [t for t in TILES if not os.path.exists(tile_path(t))] or "none")


def lanes(tags, suffix):
    """A byte per lane, left to right in the driving direction; None when the
    tags are unclear or there is only one lane."""
    def column(key):
        value = tags.get(key + ":lanes" + suffix)
        return value.split("|") if value is not None else None
    turns = column("turn")
    if not turns:
        return None
    count = len(turns)
    def has(key, values):
        cells = column(key)
        return [c in values for c in cells] if cells and len(cells) == count else [False] * count
    only = ("designated", "official")
    # Cycle lanes are no part of the picture; bus lanes are, but not to drive.
    cycle = [a or b for a, b in zip(has("bicycle", only), has("cycleway", ("lane", "track")))]
    bus = [any(c) for c in zip(has("bus", only), has("psv", only), has("access", ("no", "private")),
                               has("vehicle", ("no",)), has("motor_vehicle", ("no",)))]
    open_to_cars = has("motor_vehicle", ("yes", "designated"))
    result = []
    for text, is_cycle, is_bus, is_open in zip(turns, cycle, bus, open_to_cars):
        if is_cycle:
            continue
        mask = 0
        for arrow in text.strip().split(";"):
            if arrow in ARROWS:
                mask |= 1 << ARROWS.index(arrow)
            elif arrow in ("", "none") or arrow.startswith("next_"):
                mask |= THROUGH
            elif arrow == "reverse" or arrow.startswith(("merge", "slide")):
                pass
            else:
                return None
        result.append(0 if is_bus and not is_open else mask)
    # The road's own count, where it is given for this direction.
    total = tags.get("lanes" + suffix)
    if total and total.isdigit() and int(total) not in (len(result), count):
        return None
    return result if 2 <= len(result) <= 12 else None


def heading(a, b):
    x = (b["lon"] - a["lon"]) * math.cos(math.radians(a["lat"]))
    return int(math.degrees(math.atan2(x, b["lat"] - a["lat"])) % 360 / 2) % 180


def metres(a, b):
    return math.hypot((b["lat"] - a["lat"]) * 111195,
                      (b["lon"] - a["lon"]) * 111195 * math.cos(math.radians(a["lat"])))


def directions(tags):
    """The driving directions with lane arrows: (1 or -1, the tags' suffix)."""
    oneway = tags.get("oneway")
    if tags.get("junction") in ("roundabout", "circular"):
        return []  # on the ring itself
    if oneway in ("yes", "1", "-1") or tags["highway"].startswith("motorway"):
        way = -1 if oneway == "-1" else 1
        return [(way, "" if "turn:lanes" in tags else ":forward")]
    return [(1, ":forward"), (-1, ":backward")]


def build():
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    ways, lights = {}, {}
    for name in os.listdir(CACHE):
        if not name.endswith(".json"):
            continue
        with open(os.path.join(CACHE, name)) as file:
            for e in json.load(file)["elements"]:
                (ways if e["type"] == "way" else lights)[e["id"]] = e
    roads, highway_lights = [], set()
    for way in ways.values():
        for direction, suffix in directions(way["tags"]):
            found = lanes(way["tags"], suffix)
            line = way["geometry"][::direction]
            if not found or len(line) < 2:
                continue
            length = sum(metres(a, b) for a, b in zip(line, line[1:]))
            # Its direction over about the last 15 m.
            k = len(line) - 2
            while k > 0 and metres(line[k], line[-1]) < 15:
                k -= 1
            end = line[-1]
            roads.append((round(end["lat"] * 1e5), round(end["lon"] * 1e5), heading(line[k], end),
                          min(255, int(length / 2)), found))
    for light in lights.values():
        highway_lights.add((round(light["lat"] * 1e5), round(light["lon"] * 1e5)))
    roads.sort(key=lambda r: r[:3])
    with open(OUT, "wb") as file:
        file.write(b"NVJ1" + struct.pack("<I", len(roads)))
        for la, lo, way, length, found in roads:
            file.write(struct.pack("<iiBBB", la, lo, way, length, len(found)) + bytes(found))
        for la, lo in sorted(highway_lights):
            file.write(struct.pack("<ii", la, lo))
    print(f"{len(roads)} roads, {len(highway_lights)} lights on highways, {os.path.getsize(OUT) // 1024} KB")


def test():
    L, SR, R, T = 2, 16, 32, THROUGH
    cases = [
        ({"turn:lanes": "left|through|through;right"}, "", [L, T, T | R]),
        ({"turn:lanes:forward": "left|"}, ":forward", [L, T]),
        ({"turn:lanes": "through|merge_to_left"}, "", [T, 0]),
        ({"turn:lanes": "left|through|right", "bus:lanes": "||designated"}, "", [L, T, 0]),
        ({"turn:lanes": "left|through|right", "bicycle:lanes": "|designated|"}, "", [L, R]),
        ({"turn:lanes": "through|slight_right", "lanes": "3"}, "", None),
        ({"turn:lanes": "left;right"}, "", None),
        ({"turn:lanes": "left|sideways"}, "", None),
    ]
    for tags, suffix, wanted in cases:
        got = lanes(tags, suffix)
        assert got == wanted, f"{tags}: {got}, not {wanted}"
    assert directions({"highway": "primary", "oneway": "-1", "turn:lanes": ""}) == [(-1, "")]
    assert directions({"highway": "primary"}) == [(1, ":forward"), (-1, ":backward")]
    print("lane tags passed")


if __name__ == "__main__":
    {"fetch": fetch, "build": build, "test": test}.get(sys.argv[1] if len(sys.argv) > 1 else "", lambda: print(__doc__))()
