"""Tests for the touchdown rate in the logbook (Dispatcher.pyw touchdown_rows / touchdown_for and
the "landing" key of Follower.snapshot). Everything happens in TEMP; X-Plane's own
Output\\acd_touchdowns.jsonl is never opened. Run:  python "...\\AC dispatch\\tests\\t_touchdown.py"
"""
import importlib.machinery, importlib.util, json, os, sys, tempfile, time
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

check("the real file path (never opened here)", app.TOUCHDOWN_FILE,
      os.path.join(app.XPLANE_DIR, "Output", "acd_touchdowns.jsonl"))

tmp = tempfile.mkdtemp(prefix="acd_td_")
P = os.path.join(tmp, "acd_touchdowns.jsonl")
app.TOUCHDOWN_FILE = P                                  # every default-path call below uses TEMP

def line(**k):
    r = {"v": 1, "wall": 1796309878, "icao": "A321", "tail": "C-FGKN", "fpm": -182, "fpmVy": -175, "method": "agl",
         "samples": 7, "g": 1.21, "bounces": 0, "goAround": False, "ok": True}
    r.update(k)
    return json.dumps(r)

def write(*lines, mode="w"):
    with open(P, mode, encoding="utf-8", newline="\n") as f:
        f.write("".join(l + "\n" for l in lines))
    t = time.time() + len(lines) + (1 if mode == "a" else 0)
    os.utime(P, (t, t))                                  # a new mtime even within one second

ON = 1796309880
check("no file -> no rows, no landing", (app.touchdown_rows(), app.touchdown_for(ON)), ([], None))

write(line())
check("contact 2 s before ON -> matched", app.touchdown_for(ON), {"fpm": -182, "g": 1.21, "bounces": 0, "wall": 1796309878, "lat": None, "lon": None, "hdg": None, "pitch": None, "roll": None, "ias": None, "gsKt": None})
check("ON missing / not a number -> None", (app.touchdown_for(None), app.touchdown_for("1796309880"), app.touchdown_for(True)), (None, None, None))
check("window edges: 120 s before and 15 s after ON match", (app.touchdown_for(1796309878 + 120) is not None, app.touchdown_for(1796309878 - 15) is not None), (True, True))
check("window edges: 121 s before and 16 s after ON do not", (app.touchdown_for(1796309878 + 121), app.touchdown_for(1796309878 - 16)), (None, None))

write(line(wall=ON - 300, fpm=-500), line(wall=ON - 30, fpm=-410, goAround=True), line(wall=ON - 4, fpm=-260, bounces=1, g=1.456))
check("an older landing and a go-around in the window are skipped; the latest landing wins",
      app.touchdown_for(ON), {"fpm": -260, "g": 1.46, "bounces": 1, "wall": ON - 4, "lat": None, "lon": None, "hdg": None, "pitch": None, "roll": None, "ias": None, "gsKt": None})

write(line(wall=ON - 2, fpm=-9000, ok=False))
check("a line marked ok=false is never used", app.touchdown_for(ON), None)

write(line(wall=ON - 2), '{"v":1,"wall":1796309879,"fpm":-1', mode="w")
check("a half-written last line is skipped, the complete one kept", app.touchdown_for(ON)["fpm"], -182)
write(line(wall=ON - 1, fpm=-150), mode="a")
check("once that line is finished the next change is read", [r["fpm"] for r in app.touchdown_rows()], [-182, -150])

write("not json", "[1,2]", line(fpm="x"), line(fpm=-182.5), line(wall="t"), line(fpm=True), line(wall=ON - 3, fpm=-201))
check("bad lines ignored (text, list, non-integer fpm, bool, text wall)", [r["fpm"] for r in app.touchdown_rows()], [-201])

write(line(wall=ON - 3, fpm=-201, g="x", bounces=-1))
check("bad g -> None, bad bounces -> 0", app.touchdown_for(ON), {"fpm": -201, "g": None, "bounces": 0, "wall": ON - 3, "lat": None, "lon": None, "hdg": None, "pitch": None, "roll": None, "ias": None, "gsKt": None})

big = [line(wall=ON - 100000 - i, fpm=-100) for i in range(800)] + [line(wall=ON - 5, fpm=-333)]
write(*big)
check("a file past 64 KB: only the end is read, the newest landing found",
      (os.path.getsize(P) > app.TOUCHDOWN_TAIL_BYTES, app.touchdown_for(ON)["fpm"], len(app.touchdown_rows()) < len(big)), (True, -333, True))

# Follower.snapshot carries "landing" once ON is set (read outside the lock)
class FakeXP:
    state, detail, info = "connected", "", {"icao": "A321", "tail": "C-FGKN"}
    def sample(self): return None
f = app.Follower(FakeXP())
write(line(wall=ON - 2, fpm=-170, g=1.18))
check("snapshot before ON: landing None", f.snapshot()["landing"], None)
f.times = {"off": {"z": "14:12", "sim": 1, "wall": ON - 2760}, "on": {"z": "14:58", "sim": 2, "wall": ON}}
check("snapshot after ON: landing matched", f.snapshot()["landing"], {"fpm": -170, "g": 1.18, "bounces": 0, "wall": ON - 2, "lat": None, "lon": None, "hdg": None, "pitch": None, "roll": None, "ias": None, "gsKt": None, "rwy": None, "pastM": None, "offM": None, "alignDeg": None})
f.times = {"on": {"z": "14:58", "sim": 2}}
check("ON without a wall time (older saved release): None", f.snapshot()["landing"], None)
check("other snapshot keys unchanged", sorted(f.snapshot()), ["armed", "crew", "landing", "live", "phase", "skipGate", "times", "xp"])

# 8 Dec 2026: position at contact is passed on; the runway place is added when the airport is read
write(line(wall=ON - 2, fpm=-325, lat=17.537818, lon=-88.314229, hdg=79.1, pitch=3.6, roll=1.6, ias=131.4, gsKt=111.2))
td = app.touchdown_for(ON)
check("position at contact passed on", [td[k] for k in ("lat", "lon", "hdg", "pitch", "roll", "ias", "gsKt")], [17.537818, -88.314229, 79.1, 3.6, 1.6, 131.4, 111.2])
RW = [{"width_m": 45.72, "ends": [{"id": "07", "lat": 17.5369095, "lon": -88.3181570, "disp": 0.0}, {"id": "25", "lat": 17.5428780, "lon": -88.2910025, "disp": 0.0}]}]
class _AP:
    def __init__(self, st): self.st = st
    def get(self, icao, raw=False): return (self.st, {"runways": RW}) if self.st == "ready" else (self.st, None)
real = app.AIRPORTS
try:
    app.AIRPORTS = _AP("ready")
    p = app.landing_place(td, "MZBZ")
    check("landing place on MZBZ runway 07 (MZBZ apt.dat ends)", (p["rwy"], p["pastM"], p["offM"], p["alignDeg"]), ("07", 429, -4.9, 2.0))
    app.AIRPORTS = _AP("building")
    p = app.landing_place(td, "MZBZ")
    check("airport still being read: place None, landing kept", (p["rwy"], p["pastM"], p["fpm"]), (None, None, -325))
    check("no landing: None (the airport read is still started)", app.landing_place(None, "MZBZ"), None)
    check("bad destination code: place None", app.landing_place(td, "../x")["rwy"], None)
finally:
    app.AIRPORTS = real

print(f"{len(passes)} passed, {len(fails)} failed" + (f": {fails}" if fails else ""))
print("FAILURES" if fails else "ALL PASS")
sys.exit(1 if fails else 0)
