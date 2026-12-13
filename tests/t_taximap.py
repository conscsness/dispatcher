"""Live taxi map, server side (3 Dec 2026): taximap.py parsers and the three GET endpoints
/airport/<ICAO>, /atc/taxi and /xp/live in Dispatcher.pyw.
No network: X-Plane is never contacted (its port is pointed at a closed one), the test server
binds an ephemeral port (never 8086 or 8797). The real X-Plane folder is only READ (the CYUL apt.dat);
caches and logs go to TEMP folders. Writes the parser outputs to tests\\fixtures for Prompt 5.
Run:  python tests/t_taximap.py
"""
import http.client, http.server, importlib.machinery, importlib.util, json, math, os, shutil, sys, tempfile, threading, time
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
FIX = os.path.join(HERE, "fixtures")
sys.path.insert(0, APP)

passes, fails = [], []
def check(name, got, want):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + name + f": {got!r}" + ("" if ok else f"  (want {want!r})"))
    (passes if ok else fails).append(name)

def finish():
    print(f"{len(passes)} passed, {len(fails)} failed" + (f": {fails}" if fails else ""))
    print("ALL PASS" if not fails else "FAILURES")
    sys.exit(1 if fails else 0)

def save_fixture(name, obj):
    """Write a parser output for Prompt 5's tests; untouched when the content is the same."""
    p = os.path.join(FIX, name)
    data = json.dumps(obj, indent=1, sort_keys=True).encode()
    try:
        if open(p, "rb").read() == data:
            return
    except OSError:
        pass
    open(p, "wb").write(data)

try:
    import taximap
except ImportError as e:
    check("taximap.py imports", str(e), "imported")
    finish()

loader = importlib.machinery.SourceFileLoader("dispatcher", os.path.join(APP, "Dispatcher.pyw"))
spec = importlib.util.spec_from_loader("dispatcher", loader)
app = importlib.util.module_from_spec(spec); loader.exec_module(app)   # main() is not run
REAL_XP = app.XPLANE_DIR = os.environ.get("ACD_XPLANE", "")   # an X-Plane 12 folder on this computer, read only
TMP = tempfile.mkdtemp(prefix="acd_taxi_")
app.DATA_DIR = os.path.join(TMP, "data"); os.makedirs(app.DATA_DIR)
app.LOG_FILE = os.path.join(TMP, "dispatcher.log")
app.XP_PORT = 9                                   # nothing listens there: X-Plane "closed", never the real one
check("ACARS engine not created by the import", app.ACARS is None, True)


# ── 1. X-Plane ATC taxi route from Log_ATC.txt ─────────────────────────────────
LOG = os.path.join(FIX, "Log_ATC_taxi.txt")
raw = open(LOG, "rb").read()
cut = raw.index(b"2:01:27.927 I/ATC: Tx CC p=0")       # the Halifax clearance: everything before is CYUL
cyul_log = os.path.join(TMP, "cyul", "Log_ATC.txt"); os.makedirs(os.path.dirname(cyul_log))
open(cyul_log, "wb").write(raw[:cut])

r = taximap.parse_atc_taxi(cyul_log)
w = r.get("wpts") or [{}]
check("1 CYUL: first waypoint", (w[0].get("lon"), w[0].get("lat")), (-73.754753, 45.457481))
check("1 CYUL: clearance", r.get("clearance"), "runway 24L taxi via B W E A4 and A, hold short of runway 24L")
check("1 CYUL: ends at the 24L runway segment", (w[-1].get("name"), w[-1].get("seg"), w[-1].get("runway_seg")), ("24L", "24L", True))
check("1 CYUL: runway 24L, no gate", (r.get("runway"), r.get("gate")), ("24L", None))
check("1 CYUL: 76 waypoints (Wpt 0-75), nothing after the runway segment", len(r.get("wpts") or []), 76)
check("1 CYUL: no runway segment before the end", [x["name"] for x in w[:-1] if x.get("runway_seg")], [])
check("1 CYUL: taxi segment names kept", [x["seg"] for x in w[:2]] + [w[5]["seg"], w[6]["seg"]], ["B", "B", "W", "E"])
check("1 CYUL: seq is the byte offset of its 'Route change' line",
      raw[r.get("seq", 0):].split(b"\r\n", 1)[0], b"0:36:24.907 D/ATC: Route change for p=0 (C-GTLU)")
check("1 CYUL: the unfinished block at the end (0:38:59, no routing yet) is ignored", r.get("seq"), raw.index(b"0:36:24.907 D/ATC: Route change"))
check("1 CYUL: file mtime reported", r.get("mtime"), os.path.getmtime(cyul_log))
save_fixture("atc_taxi_cyul.json", r)

h = taximap.parse_atc_taxi(LOG)
hw = h.get("wpts") or [{}]
check("1 CYHZ: the newest block wins", (hw[0].get("lon"), hw[0].get("lat")), (-63.525655, 44.870658))
check("1 CYHZ: gate 16, no runway", (h.get("gate"), h.get("runway")), ("16", None))
check("1 CYHZ: last waypoint is the gate", (hw[-1].get("name"), len(hw)), ("16", 8))
check("1 CYHZ: clearance", h.get("clearance"), "taxi 16 via B and A")
check("1 CYHZ: seq", h.get("seq"), raw.index(b"2:01:33.116 D/ATC: Route change"))
save_fixture("atc_taxi_cyhz.json", h)

# arrival: X-Plane starts the block with runway segments (the rollout); they are kept and the route goes on
ARR = ("2:00:06.826 D/ATC: Route change for p=0 (C-GTLU)\r\n2:00:06.826 D/ATC: =====\r\n"
       "2:00:06.826 D/ATC: Routing is currently: \r\n"
       "2:00:06.826 D/ATC:   Wpt 0: ('begin_slop') lon=-63.516522, lat=44.876539\r\n"
       "2:00:06.826 D/ATC:     Seg '': Taxi\r\n2:00:06.826 D/ATC:       Taxi seg: 23, 200  rwy 23\r\n"
       "2:00:06.826 D/ATC:   Wpt 1: ('partial_begin') lon=-63.519264, lat=44.873779\r\n"
       "2:00:06.826 D/ATC:     Seg '23': Taxi\r\n2:00:06.826 D/ATC:       Taxi seg: 23, 200  rwy 23\r\n"
       "2:00:06.826 D/ATC:   Wpt 2: ('') lon=-63.521370, lat=44.874929\r\n"
       "2:00:06.826 D/ATC:     Seg 'A': Taxi\r\n2:00:06.826 D/ATC:       Taxi seg: A, 0 \r\n"
       "2:00:06.826 D/ATC:   Wpt 3: ('16') lon=-63.513927, lat=44.886386, gate = 16 (1)\r\n"
       "2:00:06.826 D/ATC: =====\r\n")
OTHER = ARR.replace("p=0 (C-GTLU)", "p=12 (N123)").replace("gate = 16", "gate = 99")
arr = os.path.join(TMP, "arr", "Log_ATC.txt"); os.makedirs(os.path.dirname(arr))
open(arr, "w", newline="").write(ARR + OTHER)
a = taximap.parse_atc_taxi(arr)
check("1 arrival: leading runway segments kept, route continues to the gate",
      ([x["runway_seg"] for x in a.get("wpts") or []], a.get("gate"), a.get("runway")), ([True, True, False, False], "16", "23"))
check("1 another aircraft's block (p=12) is ignored", a.get("seq"), 0)
none = os.path.join(TMP, "none", "Log_ATC.txt"); os.makedirs(os.path.dirname(none))
open(none, "w").write("0:00:01.000 I/ATC: nothing here\n")
check("1 no route in the file -> none", taximap.parse_atc_taxi(none), {"none": True})
check("1 no file -> none", taximap.parse_atc_taxi(os.path.join(TMP, "missing.txt")), {"none": True})
big = os.path.join(TMP, "big", "Log_ATC.txt"); os.makedirs(os.path.dirname(big))
with open(big, "wb") as fh:
    fh.write(ARR.encode() + b"x" * 3_000_000 + b"\r\n" + raw)
t0 = time.time(); bt = taximap.parse_atc_taxi(big, max_bytes=2_000_000)
check("1 only the tail is read (max 2 MB): newest route found, seq is the file offset",
      (bt.get("gate"), bt.get("seq"), bt.get("seq", 0) > 3_000_000), ("16", 3_000_000 + len(ARR) + 2 + raw.index(b"2:01:33.116 D/ATC: Route change"), True))

calls = []
real_parse = taximap.parse_atc_taxi
taximap.parse_atc_taxi = lambda p, **k: (calls.append(p), real_parse(p, **k))[1]
tc = taximap.TaxiRouteCache(lambda: arr)
tc.get(); tc.get()
check("1 cache: same size and mtime -> parsed once", len(calls), 1)
with open(arr, "a", newline="") as fh:
    fh.write("2:09:00.000 I/ATC: more\r\n")
tc.get()
check("1 cache: file grew -> parsed again", len(calls), 2)
open(arr, "w", newline="").write(ARR)                   # shorter than before: X-Plane restarted
check("1 cache: file now shorter (X-Plane restarted) -> parsed again, route still found",
      (tc.get().get("gate"), len(calls)), ("16", 3))
taximap.parse_atc_taxi = real_parse


# ── 2. airport from a hand-made apt.dat ────────────────────────────────────────
xpd = os.path.join(TMP, "xp")
for pack in ("Pack One", "Pack Two"):
    os.makedirs(os.path.join(xpd, "Custom Scenery", pack, "Earth nav data"))
open(os.path.join(xpd, "Custom Scenery", "scenery_packs.ini"), "w").write(
    "I\n1000 Version\nSCENERY\n\nSCENERY_PACK Custom Scenery/Pack One/\nSCENERY_PACK Custom Scenery/Pack Two/\n")
open(os.path.join(xpd, "Custom Scenery", "Pack One", "Earth nav data", "apt.dat"), "wb").write(
    b"I\r\n1200 other airport only\r\n\r\n1     100 0 0 OTHR Other Field\r\n"
    b"100 30.00 1 0 0.25 0 3 0 09 10.0000 10.0000 0 0 3 0 0 0 27 10.0000 10.0100 0 0 3 0 0 0\r\n99\r\n")
APT = os.path.join(xpd, "Custom Scenery", "Pack Two", "Earth nav data", "apt.dat")
open(APT, "wb").write(b"\r\n".join([
    b"I", b"1200 Generated by hand for t_taximap", b"",
    b"1     100 0 0 TEST Test Airport",
    b"1302 datum_lat 45.000000",
    b"1302 datum_lon -75.000000",
    b"100 45.00 1 0 0.25 0 3 0 07  45.00000000 -075.01000000 0 0 3 0 0 0 25  45.00000000 -074.99000000 0 0 3 0 0 0",
    b"110 2 0.25 0.00 Apron with a hole",
    b"111  45.00100000 -075.00100000",
    b"112  45.00100000 -075.00000000  45.00100000 -074.99950000",       # curved corner
    b"111  45.00200000 -075.00000000",
    b"113  45.00200000 -075.00100000",
    b"111  45.00140000 -075.00070000",                                  # hole
    b"111  45.00140000 -075.00040000",
    b"113  45.00160000 -075.00040000",
    b"120 centre line, then an edge line, then lights only",
    b"111  45.00050000 -075.00500000 1",
    b"112  45.00050000 -075.00400000  45.00080000 -075.00350000 1",
    b"111  45.00100000 -075.00300000 3 102",
    b"115  45.00100000 -075.00250000",
    b"120 miscellaneous boundary (type 2): not drawn",
    b"111  45.00300000 -075.00500000 2",
    b"115  45.00300000 -075.00400000",
    b"130 Airport Boundary",
    b"111  44.99000000 -075.02000000",
    b"111  44.99000000 -074.98000000",
    b"113  45.01000000 -074.98000000",
    b"20  45.00030000 -075.00450000 90.0 0 2 {@Y}E",
    b"1201  45.00050000 -075.00500000 both 1 n1",
    b"1201  45.00050000 -075.00300000 both 2 n2",
    b"1201  45.00120000 -075.00300000 both 3 n3",
    b"1202 1 2 twoway taxiway_E E",
    b"1204 departure 07,25",
    b"1202 2 3 oneway taxiway_C ",
    b"1202 1 3 twoway runway 07/25",
    b"1300  45.00150000 -075.00050000 90.0 gate jets|heavy GATE 1",
    b"1301 E airline aca",
    b"99", b""]))
ap = taximap.build_airport(xpd, "TEST")
check("2 found in the first active apt.dat that has it", (ap.get("icao"), ap.get("name"), ap.get("src")), ("TEST", "Test Airport", APT))
check("2 reference point from the 1302 datum", ap.get("ref"), [45.0, -75.0])
rw = (ap.get("runways") or [{}])[0]
check("2 runway: both ends, width, surface",
      ([e["id"] for e in rw.get("ends", [])], rw.get("width_m"), rw.get("surface"), rw.get("ends", [{}])[0].get("lon")), (["07", "25"], 45.0, 1, -75.01))
pv = ap.get("pavement") or [{}]
rings = pv[0].get("rings") or []
check("2 pavement: surface, outer ring and hole kept", (len(pv), pv[0].get("surface"), len(rings)), (1, 2, 2))
check("2 pavement: rings closed", [r_[0] == r_[-1] for r_ in rings], [True, True])
check("2 pavement: the bezier corner is flattened (more points than the 4 nodes + close)", len(rings[0]) > 5 if rings else False, True)
check("2 pavement: hole has its 3 nodes + close", len(rings[1]) if len(rings) > 1 else 0, 4)
ln = ap.get("lines") or []
check("2 lines: centre and edge kept; boundary type 2, lights and the airport boundary not",
      [(l["kind"], l["code"]) for l in ln], [("centre", 1), ("edge", 3)])
cl = ln[0]["pts"] if ln else []
check("2 lines: the bezier centre line has 3+ points", len(cl) >= 3, True)

def to_m(p, ref=(45.0, -75.0)):
    k = math.cos(math.radians(ref[0]))
    return ((p[1] - ref[1]) * 111319.49 * k, (p[0] - ref[0]) * 111319.49)
def seg_dist(p, a, b):
    ax, ay = a; bx, by = b; px, py = p
    dx, dy = bx - ax, by - ay
    t = 0 if dx == dy == 0 else max(0, min(1, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - ax - t * dx, py - ay - t * dy)
# the curve as the spec rows define it: node 1 (plain) to node 2 (control point C2): the segment arriving
# at node 2 uses C2 mirrored about node 2 (see taximap.py for the evidence)
P0, P3, C2 = (45.0005, -75.005), (45.0005, -75.004), (45.0008, -75.0035)
P2 = (2 * P3[0] - C2[0], 2 * P3[1] - C2[1])
def cubic(t, a, b, c, d):
    u = 1 - t
    return tuple(u**3 * a[i] + 3 * u * u * t * b[i] + 3 * u * t * t * c[i] + t**3 * d[i] for i in range(2))
poly = [to_m(p) for p in cl]
err = max(min(seg_dist(to_m(cubic(i / 400, P0, P0, P2, P3)), poly[j], poly[j + 1]) for j in range(len(poly) - 1))
          for i in range(401)) if len(poly) > 1 else 99
check("2 lines: flattened curve stays within 0.5 m of the true bezier", err <= 0.5, True)
tx = ap.get("taxi") or {}
check("2 taxi nodes", sorted(tx.get("nodes", {}).keys()), ["1", "2", "3"])
check("2 taxi edges: name (from the name field), size, runway flag, one-way flag",
      [(e["name"], e["size"], e["runway"], e["oneway"]) for e in tx.get("edges", [])],
      [("E", "E", False, False), ("", "C", False, True), ("07/25", "", True, False)])
check("2 active zone on the edge it follows", ap.get("zones"), [{"edge": 0, "kind": "departure", "rwys": ["07", "25"]}])
check("2 stand", ap.get("stands"), [{"name": "GATE 1", "lat": 45.0015, "lon": -75.0005, "hdg": 90.0, "type": "gate"}])
check("2 sign", ap.get("signs"), [{"lat": 45.0003, "lon": -75.0045, "hdg": 90.0, "size": 2, "text": "{@Y}E"}])
check("2 name clean-up: 'taxiway_' prefix and spaces go", [taximap.clean_name(s) for s in ("taxiway_E", " A 4 ", "", "B1")], ["E", "A4", "", "B1"])
check("2 airport not in any apt.dat -> None", taximap.build_airport(xpd, "ZZZZ"), None)

# cache: background build, file keyed by source path + size + mtime, failed builds never cached
builds = []
real_build = taximap.build_airport
def counting(xdir, icao):
    builds.append(icao)
    if icao == "BOOM":
        raise ValueError("broken apt.dat row")
    return real_build(xdir, icao)
taximap.build_airport = counting
cdir = os.path.join(TMP, "airports")
logged = []
def sync(fn): fn()
ac = taximap.AirportCache(lambda: xpd, lambda: cdir, logged.append, spawn=sync)
st1 = ac.get("TEST")
st2 = ac.get("TEST")
check("2 cache: first ask answers 'building', the next one the airport", (st1[0], st2[0], st2[1] and st2[1].get("icao")), ("building", "ready", "TEST"))
cfile = os.path.join(cdir, "TEST.json")
cj = json.load(open(cfile)) if os.path.exists(cfile) else {}
check("2 cache file keyed by source path, size and mtime",
      ((cj.get("key") or {}).get("src"), (cj.get("key") or {}).get("size"), (cj.get("key") or {}).get("mtime")),
      (APT, os.path.getsize(APT), os.path.getmtime(APT)))
ac2 = taximap.AirportCache(lambda: xpd, lambda: cdir, logged.append, spawn=sync)
check("2 cache: a restart reads the file, no rebuild", (ac2.get("TEST")[0], len(builds)), ("ready", 1))
os.utime(APT, (time.time() + 5, os.path.getmtime(APT) + 5))
check("2 cache: the apt.dat changed -> rebuilt", (ac2.get("TEST")[0], ac2.get("TEST")[0], len(builds)), ("building", "ready", 2))
bad = ac2.get("BOOM"); bad2 = ac2.get("BOOM")
check("2 failed build: logged, not cached, answered as an error",
      (bad[0], bad2[0], os.path.exists(os.path.join(cdir, "BOOM.json")), any("BOOM" in m for m in logged)), ("building", "error", False, True))
miss = ac2.get("ZZZZ"); miss2 = ac2.get("ZZZZ")
check("2 unknown airport: error, not cached", (miss2[0], os.path.exists(os.path.join(cdir, "ZZZZ.json"))), ("error", False))
taximap.build_airport = real_build


# ── 3. the real CYUL custom apt.dat (read only) ────────────────────────────────
t0 = time.time()
cy = taximap.build_airport(REAL_XP, "CYUL")
dt = time.time() - t0
counts = {k: len(cy.get(k) or []) for k in ("runways", "pavement", "lines", "stands", "signs", "zones")} if cy else {}
if cy:
    counts.update(nodes=len(cy["taxi"]["nodes"]), edges=len(cy["taxi"]["edges"]))
print(f"   CYUL from {cy and cy['src']}: {counts} in {dt:.2f} s, {len(json.dumps(cy)) // 1024} kB JSON")
check("3 CYUL comes from the CA-A-CYUL custom pack", bool(cy) and cy["src"].endswith(os.path.join("CA-A-CYUL Montreal Intern Airport", "Earth nav data", "apt.dat")), True)
check("3 CYUL runway ids as in the file", [e["id"] for r_ in (cy or {}).get("runways", []) for e in r_["ends"]], ["06R", "24L", "06L", "24R"])
check("3 CYUL has more than 1000 taxi edges", counts.get("edges", 0) > 1000, True)
check("3 CYUL edge names come from the name field (A4 exists, 'taxiway_' never shows)",
      ("A4" in {e["name"] for e in cy["taxi"]["edges"]}, any("taxiway" in e["name"] for e in cy["taxi"]["edges"])) if cy else None, (True, False))
n110 = sum(1 for l in open(cy["src"], "rb") if l.startswith(b"110 ")) if cy else -1
check("3 CYUL stands present; pavement count = the file's 110 rows (this pack has none)",
      (counts.get("stands", 0) > 100, counts.get("pavement", 0), n110), (True, n110, 0))
if cy:
    save_fixture("cyul_airport.json", cy)


# ── 4. the endpoints ───────────────────────────────────────────────────────────
check("4 flag 'taxiMap' in the page's switch store, on by default", app.acars.FEATURES.get("taxiMap"), True)
app.XPLANE_DIR = xpd
shutil.copy(LOG, os.path.join(xpd, "Log_ATC.txt"))
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
port = srv.server_address[1]
assert port not in (8086, 8797)
threading.Thread(target=srv.serve_forever, daemon=True).start()
def get(path):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    t0 = time.time(); c.request("GET", path); r = c.getresponse(); body = r.read(); c.close()
    return r.status, json.loads(body or b"null"), time.time() - t0

st, js, _ = get("/airport/TEST")
check("4 /airport/TEST first: 202 building", (st, js), (202, {"building": True}))
end = time.time() + 15
while st == 202 and time.time() < end:
    time.sleep(0.1); st, js, _ = get("/airport/TEST")
check("4 /airport/TEST then: 200 with the airport", (st, js.get("icao"), len(js["taxi"]["edges"])), (200, "TEST", 3))
check("4 cache folder is DATA_DIR\\airports", os.path.isfile(os.path.join(app.DATA_DIR, "airports", "TEST.json")), True)
st, js, _ = get("/airport/te.st")
check("4 /airport with a bad ICAO: 400", st, 400)
st, js, _ = get("/airport/ZZZZ")
end = time.time() + 15
while st == 202 and time.time() < end:
    time.sleep(0.1); st, js, _ = get("/airport/ZZZZ")
check("4 /airport/ZZZZ (not in any apt.dat): 404 with an error", (st, "error" in js), (404, True))
st, js, _ = get("/atc/taxi")
check("4 /atc/taxi: the CYHZ route", (st, js.get("gate"), len(js.get("wpts") or [])), (200, "16", 8))
st, js, dt = get("/xp/live")
check("4 /xp/live with X-Plane closed: ok false in under 2 s", (st, js.get("ok"), js.get("state") in ("not_running", "api_off"), dt < 2.0), (200, False, True, True))
check("4 /xp/live uses its own X-Plane connection", app.LIVE_XP is not app.XP and app.LIVE_XP is not app.FOLLOW.xp, True)

class FakeLive:
    def __init__(self, gs): self.reads, self.gs = 0, gs
    def read_named(self, n):
        self.reads += 1
        return {"sim/flightmodel/position/latitude": 45.457481, "sim/flightmodel/position/longitude": -73.754753,
                "sim/flightmodel/position/true_psi": 238.44, "sim/flightmodel/position/groundspeed": self.gs,
                "sim/flightmodel/failures/onground_any": 1}.get(n)
real_live = app.LIVE_XP
for gs, kt in ((10.0, 19.4), (0, 0.0)):
    app.LIVE_XP = FakeLive(gs); app.LIVE_CACHE["at"] = 0
    v = app.xp_live()
    check(f"4 gs_kt: {gs} m/s -> {kt} kt", (v.get("ok"), v.get("gs_kt")), (True, kt))
check("4 /xp/live fields (alt_ft, zsec, doy for the globe map)", sorted(v), ["alt_ft", "doy", "ground", "gs_kt", "hdg", "lat", "lon", "ok", "t", "zsec"])
check("4 /xp/live: no altitude or sim clock from X-Plane -> None, not 0", (v["alt_ft"], v["zsec"], v["doy"]), (None, None, None))
check("4 /xp/live values", (v["lat"], v["lon"], v["hdg"], v["ground"]), (45.457481, -73.754753, 238.4, True))
fake = app.LIVE_XP; n0 = fake.reads
for _ in range(20):
    app.xp_live()
NREF = len(app.LIVE_REFS)
check("4 /xp/live cached 200 ms: 20 asks at once read X-Plane at most once", fake.reads - n0 in (0, NREF), True)
app.LIVE_CACHE["at"] = 0; t_end = time.time() + 1.0; n0 = fake.reads
while time.time() < t_end:
    app.xp_live(); time.sleep(0.01)
check("4 /xp/live: at most 5 reads a second (x 8 datarefs)", (NREF, (fake.reads - n0) // NREF <= 6), (8, True))
app.LIVE_XP = real_live

class Off:
    def features(self): return dict(app.acars.FEATURES, taxiMap=False)
app.ACARS = Off()
check("4 taxiMap off: all three endpoints answer 404 {off: true}",
      [get(p)[:2] for p in ("/airport/TEST", "/atc/taxi", "/xp/live")], [(404, {"off": True})] * 3)
app.ACARS = None


# ── 5. a finished route is marked "done" (Log_ATC.txt size stored at OFF and IN) ──
marks = os.path.join(app.DATA_DIR, "atc_marks.json")
def view(): return app.atc_taxi_view()
xlog = os.path.join(xpd, "Log_ATC.txt")
open(xlog, "wb").write(raw[:cut])                         # the CYUL part only: departure route, no gate
check("5 no OFF/IN stored yet: departure route not done", (view().get("gate"), view().get("done")), (None, False))
app.atc_mark("off")
check("5 OFF stores the Log_ATC.txt size", json.load(open(marks)).get("off"), cut)
check("5 after OFF the departure route (block before that size) is done", view().get("done"), True)
open(xlog, "wb").write(raw)                               # landed at CYHZ: the arrival route (gate 16) follows
check("5 arrival route issued after OFF, before IN: not done", (view().get("gate"), view().get("done")), ("16", False))
app.atc_mark("in")
check("5 after IN the arrival route is done", view().get("done"), True)
check("5 GET /atc/taxi carries done", get("/atc/taxi")[1].get("done"), True)
with open(xlog, "ab") as fh:                              # next departure: a new route after IN, no gate
    fh.write(raw[raw.index(b"0:36:24.907 D/ATC: Route change"):cut])
check("5 a new departure route after IN: not done (OFF mark is older)", (view().get("gate"), view().get("done")), (None, False))
open(xlog, "w", newline="").write(ARR)                     # X-Plane restarted: a fresh, short Log_ATC.txt
v5 = view()
check("5 file shorter than the stored sizes: X-Plane restarted, marks reset, new route not done",
      (v5.get("gate"), v5.get("done"), json.load(open(marks)).get("in"), json.load(open(marks)).get("off")), ("16", False, None, None))
open(xlog, "wb").write(b"")
check("5 an empty Log_ATC.txt: none, marks reset", (view(), json.load(open(marks)).get("off")), ({"none": True}, None))

# the flight-following loop stores the size when it logs OFF and IN
open(xlog, "wb").write(raw)
os.remove(marks)
fo = app.Follower(app.XPlane())
fo.armed = {"id": "R5"}; fo.times = {"out": {"z": "2000"}}
air = {"pb": 0, "gs": 60.0, "gnd": 0, "bcn": 1, "zt": 3600, "zd": 336, "paused": 0}
for _ in range(app.HOLD):
    fo.step(dict(air), time.time())
check("5 Follower OFF -> size stored", ("off" in fo.times, json.load(open(marks)).get("off")), (True, len(raw)))
fo.times.update(on={"z": "2200"})
gate = dict(air, gs=0.0, gnd=1, pb=1, bcn=0)
for _ in range(app.HOLD):
    fo.step(dict(gate), time.time())
check("5 Follower IN -> size stored", ("in" in fo.times, json.load(open(marks)).get("in")), (True, len(raw)))
# ── 6. a mark only counts in the X-Plane session (Log_ATC.txt creation time) it was taken in (3 Dec 2026) ──
def sess_of(d):
    try:
        return app.acars.log_atc_session(d)
    except AttributeError:
        return None
filler = b"".join(b"0:00:%02d.000 D/ATC: (padding, no route)\r\n" % (i % 60) for i in range(400))
xpA = os.path.join(TMP, "xp_sessA"); os.makedirs(xpA)
open(os.path.join(xpA, "Log_ATC.txt"), "wb").write(raw[:cut])            # session A: the CYUL departure route
app.XPLANE_DIR = xpA
if os.path.exists(marks): os.remove(marks)
app.atc_mark("off")
mA = json.load(open(marks))
check("6 OFF stores the size and the file's session", (mA.get("off"), mA.get("offSess") is not None and mA.get("offSess") == sess_of(xpA)), (cut, True))
time.sleep(0.05)
xpB = os.path.join(TMP, "xp_sessB"); os.makedirs(xpB)                    # X-Plane restarted: a new Log_ATC.txt ...
open(os.path.join(xpB, "Log_ATC.txt"), "wb").write(raw[:cut] + filler)   # ... that grew past the old mark
app.XPLANE_DIR = xpB
check("6 the two files are two sessions", sess_of(xpA) is not None and sess_of(xpA) != sess_of(xpB), True)
vB = view()
check("6 session-A mark, larger than session B's route: that route is NOT done", (vB.get("gate"), vB.get("seq", 0) < cut, vB.get("done")), (None, True, False))
check("6 the session-A mark is dropped from atc_marks.json", json.load(open(marks)).get("off"), None)
app.atc_mark("off")
check("6 same session: OFF in session B marks session B's route done (unchanged)", view().get("done"), True)
check("6 an old mark without a session counts as absent",
      (json.dump({"off": cut + len(filler)}, open(marks, "w")), view().get("done"))[1], False)
app.XPLANE_DIR = xpd


# ── 7. the ATC route for the ToLiss OANS plugin: acd_route.txt (3 Dec 2026) ─────
OANS_SUB = os.path.join("plugins", "00_ToLissOANS", "assets", "a350")
cyul_v = dict(json.load(open(os.path.join(FIX, "atc_taxi_cyul.json"))), done=False)
cyhz_v = dict(json.load(open(os.path.join(FIX, "atc_taxi_cyhz.json"))), done=False)
want_cyul = "".join("%.6f %.6f\n" % (p["lat"], p["lon"]) for p in cyul_v["wpts"]) + "END 24L\n"
check("7 flag 'oansRoute' in the page's switch store, on by default", app.acars.FEATURES.get("oansRoute"), True)
oc = getattr(app, "oans_content", lambda v: None)
txt = oc(cyul_v)
check("7 CYUL fixture route -> the exact file text", txt, want_cyul)
ln = (txt or "x").splitlines()
check("7 CYUL first and last line, 76 waypoints + END", (ln[0], ln[-1], len(ln)), ("45.457481 -73.754753", "END 24L", 77))
check("7 CYHZ fixture (arrival) -> last line END 16", (oc(cyhz_v) or "x").splitlines()[-1], "END 16")
check("7 a done route -> empty", oc(dict(cyul_v, done=True)), "")
check("7 no route -> empty", oc({"none": True}), "")
check("7 label at most 8 characters", (oc(dict(cyhz_v, gate="GATE 16 WEST")) or "x").splitlines()[-1], "END GATE 16")

ox = os.path.join(TMP, "xp_oans")
tgtA = os.path.join(ox, "Aircraft", "A321", OANS_SUB); os.makedirs(tgtA)
tgtB = os.path.join(ox, "Aircraft", "A340", OANS_SUB); os.makedirs(tgtB)
os.makedirs(os.path.join(ox, "Aircraft", "C172", "plugins"))            # no OANS plugin: never written to
open(os.path.join(tgtA, "map_engine.lua"), "wb").write(b"-- not ours")
fA, fB = os.path.join(tgtA, "acd_route.txt"), os.path.join(tgtB, "acd_route.txt")
def rd(p):
    try: return open(p, "rb").read().decode()
    except OSError: return None
state = {"view": cyul_v, "on": True}
logs = []
Writer = getattr(app, "OansRoute", None)
if Writer is None:
    check("7 app.OansRoute exists", None, "class")
else:
    w = Writer(lambda: ox, lambda: state["view"], lambda: state["on"], logs.append)
    t0 = 1000000.0
    w.step(t0)
    check("7 both OANS folders get the CYUL route", (rd(fA), rd(fB)), (want_cyul, want_cyul))
    check("7 nothing else written: no .tmp left, map_engine.lua untouched, no file in the C172",
          (sorted(os.listdir(tgtA)), rd(os.path.join(tgtA, "map_engine.lua")),
           sorted(os.listdir(os.path.join(ox, "Aircraft", "C172", "plugins")))),
          (["acd_route.txt", "map_engine.lua"], "-- not ours", []))
    os.utime(fA, (1500000000, 1500000000))
    w.step(t0 + 2)
    check("7 unchanged content -> no rewrite (mtime same)", os.path.getmtime(fA), 1500000000)
    state["view"] = cyhz_v
    lock = open(fA, "rb")                                                # the plugin has the file open
    try:
        w.step(t0 + 4)
        a1, b1 = rd(fA), rd(fB)
        w.step(t0 + 6)
        n_logs = len([m for m in logs if "acd_route" in m or "OANS" in m])
    except Exception as e:
        a1 = b1 = n_logs = f"{type(e).__name__}: {e}"
    finally:
        lock.close()
    check("7 locked target: no crash, old route kept there, the other folder updated", (a1, (b1 or "x").splitlines()[-1]), (want_cyul, "END 16"))
    check("7 locked twice within a minute: logged once", n_logs, 1)
    w.step(t0 + 8)
    check("7 the locked target is written next cycle", (rd(fA) or "x").splitlines()[-1], "END 16")
    tgtC = os.path.join(ox, "Aircraft", "A330", OANS_SUB); os.makedirs(tgtC)
    w.step(t0 + 10)
    c_early = rd(os.path.join(tgtC, "acd_route.txt"))
    w.step(t0 + 70)
    check("7 folder list refreshed every 60 s (not at +10 s, yes at +70 s)",
          (c_early, (rd(os.path.join(tgtC, "acd_route.txt")) or "x").splitlines()[-1]), (None, "END 16"))
    state["view"] = dict(cyhz_v, done=True)
    w.step(t0 + 72)
    check("7 route done -> empty file", rd(fA), "")
    state["view"] = cyhz_v
    w.step(t0 + 74)
    state["on"] = False
    w.step(t0 + 76)
    check("7 flag turned off -> empty files", (rd(fA), rd(fB)), ("", ""))
    state["on"] = True
    w.step(t0 + 78)
    check("7 flag on again -> route back", (rd(fA) or "x").splitlines()[-1], "END 16")
    w2 = Writer(lambda: ox, lambda: state["view"], lambda: state["on"], logs.append)
    w2.start(interval=30)
    started_empty = (rd(fA), rd(fB))
    w2.stop()
    check("7 start() writes empty content at once (no stale route survives a restart)", started_empty, ("", ""))
    check("7 stop() ends the thread", w2.thread.is_alive(), False)
    w3 = Writer(lambda: ox, lambda: state["view"], lambda: state["on"], logs.append)
    w3.start(interval=0.05)
    end = time.time() + 5
    while rd(fA) == "" and time.time() < end:
        time.sleep(0.05)
    running = (rd(fA) or "x").splitlines()[-1]
    w3.stop()
    check("7 background thread writes the route, stop() (shutdown) empties it", (running, rd(fA), rd(fB)), ("END 16", "", ""))
    w4 = Writer(lambda: os.path.join(TMP, "no_such_xp"), lambda: 1 / 0, lambda: True, logs.append)
    try:
        w4.step(t0); ok4 = True
    except Exception as e:
        ok4 = f"{type(e).__name__}: {e}"
    check("7 no X-Plane folder and a failing route view: no crash", ok4, True)
src = open(os.path.join(APP, "Dispatcher.pyw"), encoding="utf-8").read()
mn = src[src.find("def main():"):]
check("7 main() starts the writer and stops it at every shutdown",
      (mn.count("OANS.start("), mn.count("OANS.stop()") >= 2), (1, True))

# ── 9 the route goes past a hold short / a runway crossing (last flight, KPHX 10 Dec 2026) ──
# Cut from Log_ATC-2026-12-10-1558.txt. The parser used to stop at "Ground hold - Hold Short" and
# "Cleared to enter", so the route shrank to nothing at 07L and again at 07R.
HRAW = open(os.path.join(FIX, "Log_ATC_hold.txt"), "rb").read()
def upto(stamp):
    """The log as it stood right after the route change written at this time."""
    at = HRAW.rindex(stamp + b" D/ATC: Route change for p=0"); nx = HRAW.find(b"Route change for p=0", at + 40)
    p = os.path.join(TMP, "hold.txt"); open(p, "wb").write(HRAW[:HRAW.rfind(b"\n", 0, nx) + 1 if nx > 0 else len(HRAW)])
    return taximap.parse_atc_taxi(p)
h = upto(b"0:34:49.496"); check("9 taxi clearance: whole route to 07R", (len(h["wpts"]), h["runway"], h["wpts"][-1]["seg"]), (24, "07R", "07R"))
h = upto(b"0:40:14.368")
check("9 tower contact, 3 points before the hold: route goes on to 07R", (len(h["wpts"]), h.get("runway"), h["wpts"][-1]["runway_seg"]), (13, "07R", True))
check("9 the hold is marked once, on the point after it, with its runway", [(i, w.get("hold")) for i, w in enumerate(h["wpts"]) if w.get("hold")], [(3, "07L/25R")])
check("9 no doubled point at the hold", [i for i in range(1, len(h["wpts"])) if (h["wpts"][i]["lat"], h["wpts"][i]["lon"]) == (h["wpts"][i-1]["lat"], h["wpts"][i-1]["lon"])], [])
h = upto(b"0:40:47.182"); check("9 cleared to cross: route still there, no hold", (len(h["wpts"]), h.get("runway"), [w for w in h["wpts"] if w.get("hold")]), (10, "07R", []))
h = upto(b"0:43:24.466"); check("9 holding short of 07R: last two points and the hold", (len(h["wpts"]), h.get("runway"), h["wpts"][0].get("hold")), (2, "07R", "07R/25L"))
gl = os.path.join(TMP, "gate.txt"); open(gl, "wb").write(HRAW[:HRAW.index(b"0:34:49.496")])
check("9 waiting at the gate before the taxi clearance: no taxi route yet", taximap.parse_atc_taxi(gl), {"none": True})

# ── 8 touchdown on the runway (landing report, 8 Dec 2026) ──
RW = [{"width_m": 45.72, "ends": [{"id": "07", "lat": 17.5369095, "lon": -88.3181570, "disp": 0.0},
                                  {"id": "25", "lat": 17.5428780, "lon": -88.2910025, "disp": 0.0}]}]
g = taximap.touchdown_geometry(RW, 17.537818, -88.314229, 79.1)      # the 7 Dec MZBZ landing
check("8 MZBZ landing: runway 07, 429 m past, 4.9 m left, nose 2.0 deg right", (g["rwy"], g["pastM"], g["offM"], g["alignDeg"]), ("07", 429, -4.9, 2.0))
check("8 runway length from the ends (published 2,950 m; apt.dat ends 2,958 m apart)", g["lenM"], 2958)
check("8 heading 40 deg off the runway: no runway", taximap.touchdown_geometry(RW, 17.537818, -88.314229, 120), None)
check("8 opposite direction: runway 25", taximap.touchdown_geometry(RW, 17.542, -88.2950, 257)["rwy"], "25")
check("8 off the side of the runway (200 m): no runway", taximap.touchdown_geometry(RW, 17.5396, -88.3142, 79.1), None)
RD = [{"width_m": 45, "ends": [dict(RW[0]["ends"][0], disp=150.0), RW[0]["ends"][1]]}]
check("8 displaced threshold: distance counted from it (429 - 150 = 279)", taximap.touchdown_geometry(RD, 17.537818, -88.314229, 79.1)["pastM"], 279)
check("8 bad input: None", (taximap.touchdown_geometry(RW, None, 1, 2), taximap.touchdown_geometry(RW, float("nan"), 1, 2), taximap.touchdown_geometry([], 1, 2, 3)), (None, None, None))
check("8 displaced threshold field read (row 100 field 12/21), bad -> 0", (taximap._disp("73.15"), taximap._disp("x"), taximap._disp("-3"), taximap._disp(None)), (73.15, 0.0, 0.0, 0.0))

srv.shutdown()

finish()
