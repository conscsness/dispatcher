"""Tests for "start from where I am" (nearest network station to the X-Plane position).
Reads index.html (ROUTES, COORD) and the apt.dat files X-Plane loads; writes nothing.
Run:  python tests/t_position.py
"""
import http.client, http.server, importlib.machinery, importlib.util, json, math, os, re, sys, threading
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
import acars                                                    # active_aptdats(): scenery_packs.ini order

loader = importlib.machinery.SourceFileLoader("dispatcher", os.path.join(APP, "Dispatcher.pyw"))
spec = importlib.util.spec_from_loader("dispatcher", loader)
app = importlib.util.module_from_spec(spec); loader.exec_module(app)   # main() is not run

XP_DIR = app.XPLANE_DIR = os.environ.get("ACD_XPLANE", "")   # an X-Plane 12 folder on this computer, read only
fails, passes = [], []
def check(name, got, want):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + name + f": {got!r}" + ("" if ok else f"  (want {want!r})"))
    (passes if ok else fails).append(name)

# the page's own data: stations = ROUTES keys, coordinates = COORD (what the page sends)
page = open(os.path.join(APP, "index.html"), encoding="utf-8").read()
routes = page[page.index("const ROUTES={"):page.index("const COORD={")]
STATIONS = sorted(set(re.findall(r"^\s{2}([A-Z0-9]{4}):\{", routes, re.M)))
cblock = page[page.index("const COORD={"):page.index("};", page.index("const COORD={"))]
COORD = {k: [float(a), float(b)] for k, a, b in re.findall(r"([A-Z0-9]{4}):\[(-?[\d.]+),(-?[\d.]+)\]", cblock)}
NET = {s: COORD[s] for s in STATIONS if s in COORD}
check("every network station has a COORD entry", sorted(set(STATIONS) - set(COORD)), [])

# where X-Plane has each station: the first loaded apt.dat with it; 1302 datum, else runway midpoint
def xp_airports(icaos):
    need, found = set(icaos), {}
    for path in acars.active_aptdats(XP_DIR):
        if not need: break
        cur, dlat, dlon, rw, gates = None, None, None, [], {}
        def done():
            if cur in need and (rw or dlat is not None):
                ref = (dlat, dlon) if dlat is not None and dlon is not None else \
                      (sum(p[0] for p in rw) / len(rw), sum(p[1] for p in rw) / len(rw))
                found[cur] = {"ref": ref, "src": "datum" if dlat is not None and dlon is not None else "runway midpoint",
                              "file": path, "gates": dict(gates)}
                need.discard(cur)
        with open(path, "rb") as f:
            for raw in f:
                if raw.startswith((b"1 ", b"16 ", b"17 ")):
                    done(); sp = raw.split(None, 5)
                    cur = sp[4].decode("latin-1") if len(sp) >= 5 else None
                    dlat = dlon = None; rw = []; gates = {}
                    continue
                if cur not in need: continue
                sp = raw.split()
                if raw.startswith(b"1302 datum_lat ") and len(sp) > 2: dlat = float(sp[2])
                elif raw.startswith(b"1302 datum_lon ") and len(sp) > 2: dlon = float(sp[2])
                elif sp[:1] == [b"100"] and len(sp) > 19:
                    rw += [(float(sp[9]), float(sp[10])), (float(sp[18]), float(sp[19]))]
                elif sp[:1] == [b"1300"] and len(sp) > 6:
                    gates[b" ".join(sp[6:]).decode("latin-1")] = (float(sp[1]), float(sp[2]))
            done()
    return found

APT = xp_airports(STATIONS)
check("every network station is in an apt.dat X-Plane loads", sorted(set(STATIONS) - set(APT)), [])
off = sorted((round(app.gc_nm(NET[s][0], NET[s][1], *APT[s]["ref"]), 2), s) for s in NET if s in APT)
far = [s for d, s in off if d > 1.0]
# St Lucia is Hewanorra, TLPL (renamed from TLPC 2026-11-27).
check("COORD within 1 NM of X-Plane's airport for every station", far, [])
print("   largest differences (NM):", off[-3:])

def offset(lat, lon, nm, bearing_deg):
    """Point nm away on a bearing (spherical earth, same radius as the app)."""
    d, b = nm / app.EARTH_NM, math.radians(bearing_deg)
    p1, l1 = math.radians(lat), math.radians(lon)
    p2 = math.asin(math.sin(p1) * math.cos(d) + math.cos(p1) * math.sin(d) * math.cos(b))
    l2 = l1 + math.atan2(math.sin(b) * math.sin(d) * math.cos(p1), math.cos(d) - math.sin(p1) * math.sin(p2))
    return math.degrees(p2), math.degrees(l2)

def at(lat, lon, ground=True):
    return app.locate({"state": "ground" if ground else "airborne", "lat": lat, "lon": lon}, NET, enabled=True)

# 1. at KMIA (X-Plane's own KMIA reference point)
kmia = APT["KMIA"]["ref"]
r = at(*kmia)
check("at KMIA: station", (r["state"], r["icao"]), ("ground", "KMIA"))
check("at KMIA: within 1 NM of COORD", r["nm"] < 1.0, True)

# 2. at CYOW: its reference point and a real gate (from the CYOW apt.dat X-Plane loads)
check("CYOW comes from the ACflows pack", "ACflows - CYOW" in APT["CYOW"]["file"], True)
check("at CYOW: station", at(*APT["CYOW"]["ref"])["icao"], "CYOW")
g16 = APT["CYOW"]["gates"].get("Gate 16")
check("at CYOW Gate 16: station", at(*g16)["icao"] if g16 else None, "CYOW")

# 3. 10 NM away from CYOW: no station (and the 5 NM edge)
lat10, lon10 = offset(*APT["CYOW"]["ref"], 10.0, 0)
r = at(lat10, lon10)
check("10 NM north of CYOW: no station", (r["state"], r["icao"], r["nm"]), ("ground", None, None))
c = COORD["CYOW"]
check("4.9 NM from CYOW's COORD: CYOW", at(*offset(c[0], c[1], 4.9, 90))["icao"], "CYOW")
check("5.1 NM from CYOW's COORD: no station", at(*offset(c[0], c[1], 5.1, 90))["icao"], None)

# 4. airborne over KMIA: nothing is matched
r = at(*kmia, ground=False)
check("airborne over KMIA: no station", (r["state"], r["icao"]), ("airborne", None))

# 5. X-Plane not running
class NoXP:
    def read_named(self, name): return None
    def reachable(self): return False
p = app.sim_position(NoXP(), running=lambda: False)
check("X-Plane not running: state", p, {"state": "not_running"})
check("X-Plane not running: no station", app.locate(p, NET, enabled=True)["icao"], None)
check("X-Plane closed but its process alive: api_off", app.sim_position(NoXP(), running=lambda: True)["state"], "api_off")
live = app.sim_position(app.XP)               # the real X-Plane API, read only
check("real X-Plane right now: not running", live["state"] in ("not_running", "api_off") if not app.process_running("X-Plane.exe") else True, True)

class FakeXP:                                  # X-Plane answering, on the ground at CYOW Gate 16
    def __init__(self, vals): self.vals = vals
    def read_named(self, name): return self.vals.get(name)
    def reachable(self): return True
fx = FakeXP({app.POS_REFS["lat"]: g16[0], app.POS_REFS["lon"]: g16[1], app.POS_REFS["gnd"]: 1})
p = app.sim_position(fx)
check("X-Plane on the ground: read", (p["state"], round(p["lat"], 4), round(p["lon"], 4)), ("ground", round(g16[0], 4), round(g16[1], 4)))
check("X-Plane on the ground: located", app.locate(p, NET, enabled=True)["icao"], "CYOW")
fx.vals[app.POS_REFS["gnd"]] = 0
check("X-Plane airborne: read", app.sim_position(fx)["state"], "airborne")
fx.vals.pop(app.POS_REFS["lat"])
check("X-Plane answering without a position: unknown", app.sim_position(fx), {"state": "unknown"})

# 6. the rules around it
check("setting off: old behaviour, nothing located", app.locate({"state": "ground", "lat": kmia[0], "lon": kmia[1]}, NET, enabled=False), {"enabled": False})
check("flag is on by default", app.USE_SIM_POSITION, True)
check("closest of two stations wins", app.nearest_station(45.0, -75.0, {"AAAA": [45.0, -75.05], "BBBB": [45.0, -75.02]})[0], "BBBB")
check("bad station entries are skipped", app.nearest_station(45.0, -75.0, {"X": None, "Y": ["a", 1], "Z": [45.0, -75.0]})[0], "Z")
leg = re.search(r"CYAM:\{.*?\['CYYZ','[^']*',(\d+),", routes, re.S)       # distance stored in ROUTES
check("great circle CYAM-CYYZ matches the ROUTES distance (" + leg.group(1) + " NM) within 2 NM",
      abs(app.gc_nm(*COORD["CYAM"], *COORD["CYYZ"]) - int(leg.group(1))) <= 2, True)

# 7. the endpoint the page calls (on a spare port; X-Plane is not running now)
_free = __import__("socket").socket(); _free.bind(("127.0.0.1", 0)); app.XP_PORT = _free.getsockname()[1]; _free.close()   # never the real X-Plane, even when it is open
for _c in [v for v in vars(app).values() if hasattr(v, "conn") and hasattr(v, "read_named")]: _c.conn = None
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=20)
conn.request("POST", "/position", body=json.dumps({"stations": NET}), headers={"Content-Type": "application/json"})
resp = conn.getresponse(); body = json.loads(resp.read())
check("POST /position answers", (resp.status, body.get("enabled"), body.get("icao")), (200, True, None))
check("POST /position reports X-Plane's state", body.get("state") in ("not_running", "api_off"), True)
conn.request("POST", "/position", body=json.dumps({"stations": NET}),
             headers={"Content-Type": "application/json", "Origin": "http://evil.example"})
r2 = conn.getresponse(); r2.read()
check("POST /position refuses other origins", r2.status, 403)
srv.shutdown()

print(f"{len(passes)} passed, {len(fails)} failed" + (f": {fails}" if fails else ""))
print("ALL PASS" if not fails else "FAILURES")
sys.exit(1 if fails else 0)
