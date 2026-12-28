#!/usr/bin/env python3
"""Makes all files anew and checks them against the last release.

  scripts/update.py           test, fetch, build, check; writes out/ with
                              manifest.json, and stops when anything is off
  scripts/update.py --force   accept files whose size changed a lot

Needs osmium-tool and Python 3.9.
"""
import hashlib, json, os, subprocess, sys, time

from osm import ROOT

HERE = os.path.dirname(os.path.abspath(__file__))
MADE_BY = {"junctions.bin": "junctions", "lights.bin": "traffic_lights", "limits.bin": "limits",
           "roads.bin": "roads", "roundabouts.json": "roundabouts", "splits.json": "lanes"}
LEAST, MOST = 0.95, 1.25  # of the last release's size


def run(script, step):
    print(f"== {script} {step}", flush=True)
    subprocess.run([sys.executable, os.path.join(HERE, script + ".py"), step], check=True)


def fetch():
    """The speed limits and the roads, at the same time."""
    both = [subprocess.Popen([sys.executable, os.path.join(HERE, name), "fetch"]) for name in ("limits.py", "osm.py")]
    if any([process.wait() for process in both]):
        sys.exit("not everything could be downloaded")


def problems(files, last):
    """What is wrong with the new sizes next to the last release's."""
    found = []
    for name, file in files.items():
        before = last.get(name, {}).get("bytes")
        if before and not LEAST <= file["bytes"] / before <= MOST:
            found.append(f"{name}: {before} bytes before, {file['bytes']} now")
    return found


def main():
    assert not problems({"a": {"bytes": 100}}, {"a": {"bytes": 100}})
    assert problems({"a": {"bytes": 94}}, {"a": {"bytes": 100}}) and problems({"a": {"bytes": 126}}, {"a": {"bytes": 100}})
    for script in ("osm", *MADE_BY.values()):
        run(script, "test")
    fetch()
    files = {}
    for name, script in MADE_BY.items():
        run(script, "build")
        with open(os.path.join(ROOT, "out", name), "rb") as file:
            data = file.read()
        files[name] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    with open(os.path.join(ROOT, "manifest.json")) as file:
        last = json.load(file)
    wrong = problems(files, last["files"])
    if wrong:
        print("\n".join(wrong))
        if "--force" not in sys.argv:
            sys.exit("not released: sizes changed too much")
    manifest = {"format": 1, "version": time.strftime("%Y%m%d%H%M", time.gmtime()), "files": files}
    with open(os.path.join(ROOT, "out", "manifest.json"), "w") as file:
        json.dump(manifest, file, indent=1)
    print(json.dumps(manifest, indent=1))


if __name__ == "__main__":
    main()
