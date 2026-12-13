"""Tests for the page-data sync (Dispatcher.pyw: sync_storage, load_state, items_view and the
/storage endpoints): the server copy is the single source of truth for the app window and the
AviTab tablet. TEMP folders only; never touches the real DATA_DIR.
Run:  python tests/t_storage.py
"""
import http.client, http.server, importlib.machinery, importlib.util, json, os, random, sys, tempfile, threading
sys.dont_write_bytecode = True
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
loader = importlib.machinery.SourceFileLoader("dispatcher", os.path.join(APP, "Dispatcher.pyw"))
spec = importlib.util.spec_from_loader("dispatcher", loader)
app = importlib.util.module_from_spec(spec); loader.exec_module(app)   # main() is not run

fails, passes = [], []
def check(name, got, want):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + name + f": {got!r}" + ("" if ok else f"  (want {want!r})"))
    (passes if ok else fails).append(name)

def tmpdir(): return tempfile.mkdtemp(prefix="acsync_")
def items(d): return app.items_view(app.load_state(d))
def rel(stamp, **kw): return dict({"stamp": stamp, "dep": "CYOW", "dest": "CYYZ", "acKey": "A321"}, **kw)
def flt(i, **kw): return dict({"id": i, "date": "2026-11-2" + i[-1], "dep": "CYUL", "dest": "KMIA"}, **kw)

# ── values ───────────────────────────────────────────────────────────────────
d = tmpdir()
r = app.sync_storage(d, [{"k": "ac.fmsAuto", "v": "1", "t": 1000}])
check("a value is stored, version 1", (r["ok"], r["version"], items(d)), (True, 1, {"ac.fmsAuto": "1"}))
app.sync_storage(d, [{"k": "ac.fmsAuto", "v": "0", "t": 900}])
check("an older change never overwrites a newer one", items(d)["ac.fmsAuto"], "1")
app.sync_storage(d, [{"k": "ac.fmsAuto", "v": "0", "t": 1100}])
check("a newer change wins", items(d)["ac.fmsAuto"], "0")
r = app.sync_storage(d, [{"k": "ac.fmsAuto", "v": "0", "t": 1200}])
check("the same value again does not bump the version", r["version"], 2)
app.sync_storage(d, [{"k": "ac.fmsAuto", "v": None, "t": 1300}])
check("a newer removal removes", "ac.fmsAuto" in items(d), False)
app.sync_storage(d, [{"k": "ac.fmsAuto", "v": "1", "t": 0}])
check("age unknown (t=0) does not undo a dated removal", "ac.fmsAuto" in items(d), False)
r = app.sync_storage(d, [{"k": "ac.textScale", "v": "1.1", "t": 5000}, {"k": "ac.tab.min.ff", "v": "1", "t": 5000},
                         {"k": "ac.dep", "v": "CYUL", "t": 5000}])
check("per-device settings are never shared", (r["refused"], set(items(d)) & {"ac.textScale", "ac.tab.min.ff", "ac.dep"}), (3, set()))

# ── records (timestamps are real ms, as the page sends them) ──────────────────────────────────────────────────────────────────
d = tmpdir()
T0 = int(app.time.time() * 1000)
app.sync_storage(d, [{"k": "ac.log", "id": "R1", "r": rel(1), "t": T0 + 100}, {"k": "ac.log", "id": "R2", "r": rel(2), "t": T0 + 100}])
app.sync_storage(d, [{"k": "ac.log", "id": "R3", "r": rel(3), "t": T0 + 200}])
check("records from two clients are merged by id, newest first", [r["stamp"] for r in json.loads(items(d)["ac.log"])], [3, 2, 1])
app.sync_storage(d, [{"k": "ac.log", "id": "R2", "r": rel(2, ff={"times": {"out": {"z": "12:00"}}}), "t": T0 + 300}])
app.sync_storage(d, [{"k": "ac.log", "id": "R2", "r": rel(2), "t": T0 + 250}])
check("a record edit: the newer one wins", json.loads(items(d)["ac.log"])[1].get("ff"), {"times": {"out": {"z": "12:00"}}})
app.sync_storage(d, [{"k": "ac.log", "id": "R3", "del": True, "t": T0 + 400}])
check("a removal (reroll) reaches the store as a tombstone", [r["stamp"] for r in json.loads(items(d)["ac.log"])], [2, 1])
app.sync_storage(d, [{"k": "ac.log", "id": "R3", "r": rel(3), "t": T0 + 350}])
check("an older copy of a removed record does not bring it back", [r["stamp"] for r in json.loads(items(d)["ac.log"])], [2, 1])
app.sync_storage(d, [{"k": "ac.log", "id": "R3", "r": rel(3), "t": 0}])
check("nor does one of unknown age", len(json.loads(items(d)["ac.log"])), 2)
r = app.sync_storage(d, [{"k": "ac.log", "id": "R9", "r": rel(8), "t": T0 + 500}, {"k": "ac.other", "id": "X", "r": {}, "t": T0 + 1}])
check("a record whose id does not match, or a non-list key with an id, is refused", r["refused"], 2)
app.sync_storage(d, [{"k": "ac.flown", "id": "F1", "r": flt("F1"), "t": T0 + 10}, {"k": "ac.flown", "id": "F2", "r": flt("F2"), "t": T0 + 10}])
check("flown logbook merges by id too", sorted(e["id"] for e in json.loads(items(d)["ac.flown"])), ["F1", "F2"])
st = app.load_state(d)
old = app.time.time() - 100 * 86400
st["lists"]["ac.log"]["R3"]["t"] = int(old * 1000)
app._write_state(d, st, app.time.time())
check("tombstones older than 90 days are dropped", "R3" in app.load_state(d)["lists"]["ac.log"], False)

# ── version check ────────────────────────────────────────────────────────────
d = tmpdir()
v = app.sync_storage(d, [{"k": "ac.fmsAuto", "v": "1", "t": 1}])["version"]
check("same version: only {version, unchanged}", sorted(app.sync_storage(d, [], since=v)), ["ok", "refused", "unchanged", "version"])
check("other version: the full state", "lists" in app.sync_storage(d, [], since=v - 1), True)

# ── migration of the earlier whole-storage file ──────────────────────────────
d = tmpdir()
json.dump({"savedAt": "2026-11-26T22:05:19", "count": 4, "items": {
    "ac.log": json.dumps([rel(5), rel(4)]), "ac.dep": "CYUL", "ac.fmsLast": "{}", "ac.textScale": "1.1"}},
    open(os.path.join(d, app.STORAGE_FILE), "w"))
st = app.load_state(d)
check("format-1 file read: records and shared values, dated t=1",
      (sorted(st["lists"]["ac.log"]), st["keys"]["ac.fmsLast"]["t"], sorted(st["keys"])), (["R4", "R5"], 1, ["ac.fmsLast"]))
app.sync_storage(d, [{"k": "ac.fmsLast", "v": '{"x":1}', "t": 0}])
check("a client's undated value does not override migrated data", items(d)["ac.fmsLast"], "{}")
app.sync_storage(d, [{"k": "ac.fmsLast", "v": '{"x":1}', "t": 5}])
check("a dated change does", items(d)["ac.fmsLast"], '{"x":1}')
check("after the first change the file is format 2",
      json.load(open(os.path.join(d, app.STORAGE_FILE)))["format"], 2)
check("a timestamped copy per change", len(os.listdir(os.path.join(d, app.STORAGE_HISTORY))) >= 1, True)

# ── the older page's whole-storage post (compatibility) only fills gaps ─────
d = tmpdir()
app.sync_storage(d, [{"k": "ac.log", "id": "R1", "r": rel(1, note="new"), "t": 900}])
r = app.save_storage(d, {"ac.log": json.dumps([rel(1, note="old"), rel(7)]), "ac.fmsAuto": "1"})
check("legacy save: adds what is missing, never replaces", (r["ok"], {x["stamp"]: x.get("note") for x in json.loads(items(d)["ac.log"])},
      items(d)["ac.fmsAuto"]), (True, {1: "new", 7: None}, "1"))
check("legacy save: an empty storage changes nothing", app.save_storage(d, {})["ok"] and len(json.loads(items(d)["ac.log"])), 2)
check("legacy save: bad input refused", app.save_storage(d, {"k": 1})["ok"], False)

# ── two clients writing at the same time over HTTP ───────────────────────────
real_dir, real_log = app.DATA_DIR, app.LOG_FILE
app.DATA_DIR = tmpdir(); app.LOG_FILE = os.path.join(app.DATA_DIR, "dispatcher.log")
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
port = srv.server_address[1]
def post(path, body, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    c.request("POST", path, body=json.dumps(body), headers=dict({"Content-Type": "application/json"}, **(headers or {})))
    r = c.getresponse(); b = r.read(); c.close()
    return r.status, (json.loads(b) if "json" in (r.getheader("Content-Type") or "") else None)
def get(path):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=20); c.request("GET", path)
    r = c.getresponse(); b = r.read(); c.close(); return r.status, json.loads(b)

errors = []
def client(name, n):
    rnd = random.Random(name)
    for i in range(n):
        ch = [{"k": "ac.flown", "id": f"{name}-{i}", "r": flt(f"{name}-{i}"), "t": 1000 + i},
              {"k": "ac.log", "id": "R42", "r": rel(42, by=name, i=i), "t": 1000 + i * 2 + (1 if name == "tablet" else 0)}]
        st, b = post("/storage/sync", {"changes": ch, "since": None})
        if st != 200 or not b.get("ok"): errors.append((name, i, st))
        if rnd.random() < .3: get("/storage/state?since=0")
ts = [threading.Thread(target=client, args=(n, 40)) for n in ("app", "tablet")]
[t.start() for t in ts]; [t.join() for t in ts]
st, full = get("/storage/state")
flown_ids = set(full["lists"]["ac.flown"])
check("concurrent writes: no request failed", errors, [])
check("concurrent writes: all 80 records from both clients kept", (len(flown_ids), all(f"app-{i}" in flown_ids and f"tablet-{i}" in flown_ids for i in range(40))), (80, True))
r42 = full["lists"]["ac.log"]["R42"]
check("concurrent edits of one record: the newest change wins, whatever the arrival order", (r42["t"], r42["r"]["by"]), (1000 + 39 * 2 + 1, "tablet"))
check("concurrent writes: the version counted every change", full["version"] >= 41, True)
check("the file on disk is valid and equals the served state", app.load_state(app.DATA_DIR)["version"], full["version"])
st, b = post("/storage/sync", {"changes": [{"k": "ac.flown", "id": "app-0", "del": True, "t": 5}]})
check("an old removal does not delete a newer record", "app-0" in get("/storage/state")[1]["lists"]["ac.flown"] and not get("/storage/state")[1]["lists"]["ac.flown"]["app-0"].get("del"), True)
check("POST /storage/sync from another origin refused", post("/storage/sync", {"changes": []}, {"Origin": "http://evil.example"})[0], 403)
check("POST /storage/sync with a bad body: 400", post("/storage/sync", ["x"])[0], 400)
check("GET /storage (compatibility) returns the items view", sorted(get("/storage")[1]["items"]), ["ac.flown", "ac.log"])
srv.shutdown()
app.DATA_DIR, app.LOG_FILE = real_dir, real_log

print(f"{len(passes)} passed, {len(fails)} failed" + (f": {fails}" if fails else ""))
print("ALL PASS" if not fails else "FAILURES")
sys.exit(1 if fails else 0)
