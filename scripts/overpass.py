"""Downloads from OpenStreetMap's Overpass servers: one request at a time to
each, all of them side by side on one list. What a server refuses or is slow
with goes back on the list; what is already here is not asked again."""
import json, os, threading, time, urllib.parse, urllib.request

SERVERS = ["https://overpass-api.de/api/interpreter",
           "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
           "https://overpass.private.coffee/api/interpreter"]
SLOW = 60  # seconds without an answer


def fetch(jobs, minutes=30):
    """`jobs`: (query, path) each. True when every path is there in time."""
    todo = [job for job in jobs if not os.path.exists(job[1])]
    for _, path in todo:
        os.makedirs(os.path.dirname(path), exist_ok=True)
    total, busy, lock = len(todo), 0, threading.Lock()
    end = time.monotonic() + 60 * minutes

    def work(server):
        nonlocal busy
        host, pause = server.split("/")[2], 1
        while time.monotonic() < end:
            with lock:
                if not todo and not busy:
                    return
                job = todo.pop(0) if todo else None
                busy += job is not None
            if not job:
                time.sleep(1)  # another server may still give its job back
                continue
            query, path = job
            name, start, error = "/".join(path.split(os.sep)[-2:]), time.monotonic(), None
            try:
                request = urllib.request.Request(server, urllib.parse.urlencode({"data": query}).encode(),
                                                 {"User-Agent": "road-data/1.0"})
                with urllib.request.urlopen(request, timeout=SLOW) as answer:
                    data = json.load(answer)
                if "remark" in data:
                    raise RuntimeError(data["remark"])
                with open(path + ".part", "w") as file:
                    json.dump(data, file)
                os.rename(path + ".part", path)
            except Exception as problem:
                error = problem
            with lock:
                busy -= 1
                if error:
                    todo.append(job)
                done = total - len(todo) - busy
            took = f"{time.monotonic() - start:.0f} s"
            print(f"{done}/{total} {name} {host} {took} {'refused: ' + str(error)[:60] if error else ''}", flush=True)
            # A server that keeps refusing is asked less and less.
            pause = min(60, max(4, pause * 2)) if error else 1
            time.sleep(pause)

    threads = [threading.Thread(target=work, args=(server,), daemon=True) for server in SERVERS]
    for thread in threads: thread.start()
    for thread in threads: thread.join()
    missing = [path for _, path in jobs if not os.path.exists(path)]
    print("missing:", missing or "none", flush=True)
    return not missing
