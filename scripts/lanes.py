#!/usr/bin/env python3
"""Makes out/splits.json: where Dutch motorways and trunk roads
split, and which lanes lead to which side.

  scripts/lanes.py fetch   download the roads from OpenStreetMap (Overpass)
                         into .build/lanes/, a tile at a time; run it again
                         to pick up tiles a busy server refused
  scripts/lanes.py build   write splits.json from what was downloaded
  scripts/lanes.py test    check the lane rules

Data (c) OpenStreetMap contributors, ODbL 1.0. Needs only Python 3.9.
"""
import json, math, os, re, sys, time, urllib.parse, urllib.request
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, ".build", "lanes")
OUT = os.path.join(ROOT, "out", "splits.json")
SERVERS = ["https://maps.mail.ru/osm/tools/overpass/api/interpreter",
           "https://overpass-api.de/api/interpreter",
           "https://overpass.private.coffee/api/interpreter"]
TILES = [(la, lo) for la in (50.7, 51.2, 51.7, 52.2, 52.7, 53.2) for lo in (3.3, 4.0, 4.7, 5.4, 6.1, 6.8)]
APPROACH, BRANCH = 200, 600  # metres kept before and after a split


def fetch():
    os.makedirs(CACHE, exist_ok=True)
    for la, lo in TILES:
        path = os.path.join(CACHE, f"{la}_{lo}.json")
        if os.path.exists(path):
            continue
        q = (f'[out:json][timeout:60];way({la},{lo},{la + .5:.2f},{lo + .7:.2f})'
             '[highway~"^(motorway|trunk)(_link)?$"];out body geom;')
        for server in SERVERS:
            try:
                req = urllib.request.Request(server, urllib.parse.urlencode({"data": q}).encode(),
                                             {"User-Agent": "lane-extract/1.0"})
                data = json.load(urllib.request.urlopen(req, timeout=70))
                if "remark" in data:
                    raise RuntimeError(data["remark"])
                json.dump(data, open(path, "w"))
                print(la, lo, len(data["elements"]), "roads", flush=True)
                break
            except Exception as error:
                print(la, lo, "refused:", str(error)[:70], flush=True)
        time.sleep(2)
    missing = [t for t in TILES if not os.path.exists(os.path.join(CACHE, f"{t[0]}_{t[1]}.json"))]
    print("missing tiles:", missing or "none")


def lane_targets(tag, lanes, left, right):
    """Per lane, left to right, what it leads to: "0s" is the left branch by a
    straight arrow, "1r" the right one by a slight right, "0s1r" both, "" a
    lane that ends. None when the tags leave any doubt. `left` and `right` are the
    branches' own lane counts."""
    if tag:
        turns = [set(t.split(";")) - {""} for t in tag.split("|")]
        if lanes and len(turns) != lanes:
            return None
        def is_right(t): return t in ("slight_right", "right", "sharp_right")
        def is_left(t): return t in ("slight_left", "left", "sharp_left")
        any_right = any(is_right(t) for lane in turns for t in lane)
        any_left = any(is_left(t) for lane in turns for t in lane)
        if any_right or any_left:
            out = []
            for lane in turns:
                if any(t.startswith("merge_to") for t in lane):
                    out.append("")
                    continue
                text = ""
                for t in sorted(lane or {"none"}, key=lambda t: 0 if is_left(t) else 2 if is_right(t) else 1):
                    if is_left(t): mark = "0l"
                    elif is_right(t): mark = "1r"
                    elif t in ("through", "none"):
                        # Straight on is the branch no arrow points to.
                        if any_left and any_right: return None
                        mark = "0s" if any_right else "1s"
                    else: return None
                    # "slight_right;right" is one arrow here.
                    if mark not in text: text += mark
                out.append(text)
            seen = "".join(out)
            # The arrows run left to right, and both branches have a lane.
            sides = [c for lane in out for c in lane if c in "01"]
            return out if "0" in seen and "1" in seen and sides == sorted(sides) else None
    # No arrows, but the lanes divide exactly over the two branches.
    if lanes and left and right and lanes == left + right:
        return ["0s"] * left + ["1r"] * right
    return None


def metres(a, b):
    return math.hypot((b[0] - a[0]) * 111195, (b[1] - a[1]) * 111195 * math.cos(math.radians(a[0])))


def bearing(a, b):
    return math.atan2((b[1] - a[1]) * math.cos(math.radians(a[0])), b[0] - a[0])


def turn(a, b):
    return (b - a + math.pi) % (2 * math.pi) - math.pi


def simplify(line, tolerance=1.0):
    if len(line) < 3:
        return line
    a, b = line[0], line[-1]
    k = math.cos(math.radians(a[0]))
    bx, by = (b[1] - a[1]) * 111195 * k, (b[0] - a[0]) * 111195
    span = math.hypot(bx, by) or 1
    far, at = 0, 0
    for i, p in enumerate(line[1:-1], 1):
        d = abs(bx * (p[0] - a[0]) * 111195 - by * (p[1] - a[1]) * 111195 * k) / span
        if d > far:
            far, at = d, i
    if far <= tolerance:
        return [a, b]
    return simplify(line[:at + 1], tolerance)[:-1] + simplify(line[at:], tolerance)


def build():
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    ways = {}
    for name in os.listdir(CACHE):
        for w in json.load(open(os.path.join(CACHE, name)))["elements"]:
            ways[w["id"]] = w
    position, out, into = {}, defaultdict(list), defaultdict(list)
    for w in ways.values():
        t = w["tags"]
        if not (t["highway"].startswith("motorway") or t.get("oneway") == "yes"):
            continue
        for node, g in zip(w["nodes"], w["geometry"]):
            position[node] = (g["lat"], g["lon"])
        for a, b in zip(w["nodes"], w["nodes"][1:]):
            out[a].append((b, w))
            into[b].append((a, w))

    def walk(edge, start, length, back=False):
        """The road from `start` over `edge`, straight on at every fork."""
        nodes, total, table = [start, edge[0]], metres(position[start], position[edge[0]]), into if back else out
        while total < length and table[nodes[-1]]:
            here = bearing(position[nodes[-2]], position[nodes[-1]])
            step = min(table[nodes[-1]], key=lambda e: abs(turn(here, bearing(position[nodes[-1]], position[e[0]]))))
            if step[0] in nodes:
                break
            total += metres(position[nodes[-1]], position[step[0]])
            nodes.append(step[0])
        return [position[n] for n in nodes]

    def refs(way, key="ref"):
        return set(re.findall(r"\bA ?\d+", way["tags"].get(key, "")))

    def leads_to_motorway(edge, own):
        """This branch is a motorway of its own or a link to another one,
        not an ordinary exit or a service area."""
        way = edge[1]
        if not way["tags"]["highway"].endswith("_link"):
            return True
        if refs(way, "destination:ref") - own:
            return True
        queue, seen = [edge[0]], set()
        while queue and len(seen) < 400:
            node = queue.pop()
            if node in seen:
                continue
            seen.add(node)
            for nxt, w in out[node]:
                if w["tags"]["highway"] == "motorway":
                    if refs(w) and not refs(w) & own:
                        return True
                elif w["tags"]["highway"].endswith("_link"):
                    queue.append(nxt)
        return False

    count = lambda way: int(way["tags"]["lanes"]) if way["tags"].get("lanes", "").isdigit() else None
    splits, found = [], 0
    for node, edges in list(out.items()):
        if len(edges) != 2 or len(into[node]) != 1:
            continue
        found += 1
        before = into[node][0]
        ahead = bearing(position[before[0]], position[node])
        lines = [walk(e, node, BRANCH) for e in edges]

        def side(line):
            total = 0
            for a, b in zip(line, line[1:]):
                total += metres(a, b)
                if total >= 60:
                    break
            return turn(ahead, bearing(line[0], b))
        order = sorted((0, 1), key=lambda i: side(lines[i]))
        edges, lines = [edges[i] for i in order], [lines[i] for i in order]
        way = before[1]
        lanes = lane_targets(way["tags"].get("turn:lanes"), count(way), count(edges[0][1]), count(edges[1][1]))
        if not lanes or len(lanes) < 2:
            continue
        own = refs(way)
        flat = lambda line: [round(v, 5) for p in simplify(line) for v in p]
        splits.append({
            "in": flat(walk(before, node, APPROACH, back=True)[::-1]),
            "out": [flat(line) for line in lines],
            "lanes": lanes,
            "link": [e[1]["tags"]["highway"].endswith("_link") for e in edges],
            "major": [leads_to_motorway(e, own) for e in edges]})
    splits.sort(key=lambda s: s["in"][-2:])
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({"source": "OpenStreetMap contributors, ODbL 1.0", "splits": splits}, open(OUT, "w"), separators=(",", ":"))
    print(f"{len(splits)} of {found} splits have clear lanes, {os.path.getsize(OUT) // 1024} KB")


def test():
    cases = [
        (("none|none|none|slight_right|slight_right|slight_right", 6, 3, 3), ["0s"] * 3 + ["1r"] * 3),
        (("none|none|slight_right", 3, 2, 1), ["0s", "0s", "1r"]),
        (("through|through;slight_right|slight_right", 3, 2, 2), ["0s", "0s1r", "1r"]),
        (("left|none|none", 3, 1, 2), ["0l", "1s", "1s"]),
        (("slight_left|slight_right", 2, 1, 1), ["0l", "1r"]),
        (("merge_to_right|none|none|slight_right", 4, 2, 1), ["", "0s", "0s", "1r"]),
        (("through|slight_right;right|right", 3, 1, 2), ["0s", "1r", "1r"]),
        ((None, 4, 2, 2), ["0s", "0s", "1r", "1r"]),
        ((None, 3, 2, 2), None),                   # a lane divides: which one is unknown
        (("none|none|slight_right", 4, 2, 1), None),  # tags disagree
        (("left|through|right", 3, 2, 1), None),   # two branches, three ways
        (("slight_right|none|none", 3, 2, 1), None),  # arrows cross
        (("none|none|none", 3, 2, 2), None),
    ]
    for given, wanted in cases:
        got = lane_targets(*given)
        assert got == wanted, f"{given}: {got}, not {wanted}"
    print("lane rules passed")


if __name__ == "__main__":
    {"fetch": fetch, "build": build, "test": test}.get(sys.argv[1] if len(sys.argv) > 1 else "", lambda: print(__doc__))()
