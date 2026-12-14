"""Crew aboard, installed aircraft and the troubleshooter (10 Dec 2026).
No network, no X-Plane; files go to TEMP. Run:  python tests/t_crew.py
"""
import base64, importlib.machinery, importlib.util, itertools, os, shutil, sys, tempfile, time
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__)); APP = os.path.dirname(HERE); sys.path.insert(0, APP)
passes, fails = [], []
def check(name, got, want=True):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + name + f": {got!r}"[:400] + ("" if ok else f"  (want {want!r})"))
    (passes if ok else fails).append(name)
TMP = tempfile.mkdtemp(prefix="acd_crew_"); os.environ["LOCALAPPDATA"] = TMP
import acars, doctor, xplink  # noqa: E402
l = importlib.machinery.SourceFileLoader("dispatcher", os.path.join(APP, "Dispatcher.pyw"))
app = importlib.util.module_from_spec(importlib.util.spec_from_loader("dispatcher", l)); l.exec_module(app); app.log = lambda m: None

# ── 1. crew aboard ──
LAT, LON = app.CREW_LL
BATT, BCN, NAV, VOLT = "sim/cockpit2/electrical/battery_on", "sim/cockpit2/switches/beacon_on", "sim/cockpit2/switches/navigation_lights_on", app.CREW_VOLTS
COM, XPDR, ALT, HDG = app.CREW_DIAL
b64 = lambda s: base64.b64encode(s.encode() + b"\0").decode()


class Seat:
    """The cockpit of an aircraft at CYYZ; look() is one look of the follower."""
    def __init__(self, live=None, **rel):
        f = self.f = app.Follower.__new__(app.Follower)
        f.armed, f.crew, f.crew_base, f.crew_old, f.crew_new, f.times = dict({"id": "r", "cs": "ACA848", "depLL": [43.677, -79.63]}, **rel), None, None, set(), True, {}
        self.raw = {LAT: 43.68, LON: -79.62, BATT: [0] * 8, VOLT: [0.0] * 6, COM: 121800, XPDR: 2000, ALT: 5000.0, HDG: 0.0}
        self.live, self.ft, self.eng, self.atc = dict({"onGround": True}, **(live or {})), 100.0, [0, 0], None
    def look(self, ft=None, eng=None, atc=None, **live):
        self.live.update(live); self.ft = self.ft + 2 if ft is None else ft
        self.eng = eng or self.eng; self.atc = atc or self.atc
        return self.f.crew_step(dict(self.raw), self.live, self.ft, self.eng, self.atc)
    def set(self, **kw):
        for k, v in kw.items(): self.raw[globals()[k]] = v
        return self


s = Seat(); check("1 standing still with nothing touched: nobody aboard", [s.look() for _ in range(5)], [None] * 5)
check("1 battery on", s.set(BATT=[1] + [0] * 7).look(), "batt")
s = Seat().set(BATT=[1, 1] + [0] * 6, BCN=1, VOLT=[28.0] * 6); check("1 aircraft already powered at the first look: no sign", [s.look() for _ in range(3)], [None] * 3)
check("1 ... shutting down after the last leg is no sign", [s.set(BCN=0).look(), s.set(BATT=[0] * 8, VOLT=[0.0] * 6).look()], [None, None])
check("1 ... but switching on again is", s.set(BCN=1).look(), "beacon")
s = Seat(); s.look(ft=2.0); check("1 switches that move while the flight loads do not count", [s.set(BATT=[1] * 8).look(ft=10.0), s.set(NAV=1).look(ft=25.0), s.look(ft=40.0)], [None] * 3)
s = Seat(); s.look(); check("1 one dial is not enough, two are", [s.set(COM=124350).look(), s.set(XPDR=4521).look()], [None, "dial"])
s = Seat(); s.look(); check("1 ground power, engines", s.set(VOLT=[28.0] * 6).look(), "power")
s = Seat(); s.look(); check("1 engine start", s.look(eng=[1, 0]), "eng")
s = Seat(live={"replay": True}); check("1 a replay: nothing", [s.look(), s.set(BATT=[1] * 8).look()], [None, None])
s = Seat(); s.look(); check("1 paused: nothing until it runs", [s.set(BATT=[1] * 8).look(paused=True), s.look(paused=False)], [None, "batt"])
s = Seat(); s.raw[LAT] = 49.19; s.raw[LON] = -123.18; s.look(); check("1 at another airport: nothing", s.set(BATT=[1] * 8).look(), None)
s.raw[LAT], s.raw[LON] = 43.68, -79.62; check("1 ... moved to the departure: that is the new start", [s.look(), s.set(BCN=1).look()], [None, "beacon"])
s = Seat(); s.look(); s.raw[app.CREW_FLT] = b64("ACA84"); a = s.look(); s.raw[app.CREW_FLT] = b64("ACA848"); check("1 the flight number typed in the ToLiss MCDU", [a, s.look()], [None, "flt"])
s = Seat(); s.raw[app.CREW_FLT] = b64("ACA848"); check("1 the same number left from the last flight: no sign", [s.look(), s.look()], [None, None])
s = Seat(); check("1 an ATC plan from before the release: no sign; a new one is", [s.look(atc="1 FP"), s.look(), s.look(atc="900 FP")], [None, None, "atc"])
s = Seat(); s.raw = {LAT: 43.68, LON: -79.62}; check("1 an aircraft without any of these values", [s.look(), s.look()], [None, None])
check("1 every value name is on the list X-Plane or the aircraft publishes", all("/" in n for n in app.CREW_NAMES) and len(set(app.CREW_NAMES)) == len(app.CREW_NAMES))
REFS = os.path.join(os.environ.get("ACD_XPLANE", ""), "Resources", "plugins", "DataRefs.txt")
if os.path.isfile(REFS):
    known = {x.split("\t")[0] for x in open(REFS, encoding="latin-1")}
    check("1 the sim/ names exist in the installed X-Plane", [n for n in app.CREW_NAMES if n.startswith("sim/") and n not in known], [])

F = app.FOLLOW
F.disarm(); F.arm({"id": "c1", "cs": "ACA848", "dep": "CYYZ", "dest": "KPHX", "stamp": time.time() * 1000})
check("1 a release without a crew", F.snapshot()["crew"], None)
F.crew_sign("batt", 1000); F.crew_sign("eng", 2000); check("1 the first sign stands", F.snapshot()["crew"], {"at": 1000, "by": "batt"})
F.arm({"id": "c1", "cs": "ACA848"}); check("1 the same release again: kept", F.snapshot()["crew"], {"at": 1000, "by": "batt"})
F.crew_reset(); check("1 Change flight: cleared", (F.snapshot()["crew"], F.crew_new), (None, True))
F.arm({"id": "c2", "cs": "ACA1", "crew": {"at": 5, "by": "atc"}}); check("1 after a restart the page brings it back", F.snapshot()["crew"], {"at": 5, "by": "atc"})
F.arm({"id": "c3", "cs": "ACA1", "times": {"out": {"z": "10:00"}}}); F.crew_sign("batt"); check("1 after OUT it no longer matters", F.snapshot()["crew"], None)
F.disarm(); F.crew_sign("batt"); check("1 no release: nothing", F.snapshot()["crew"], None)
app.feature = lambda k: k != "crewSeat"; F.arm({"id": "c4", "cs": "X"}); F.crew_sign("batt"); check("1 switch off: nothing", F.snapshot()["crew"], None)
app.feature = lambda k: True; F.disarm()

# ── 2. ATC filing id ──
log = os.path.join(TMP, "Log_ATC.txt"); line = None
src = open(os.path.join(APP, "xplink.py"), encoding="utf-8").read()
fx = [os.path.join(HERE, "fixtures", n) for n in os.listdir(os.path.join(HERE, "fixtures")) if "atc" in n.lower()]
body = next((open(p, "rb").read() for p in fx if b"FP filed" in open(p, "rb").read()), None)
if body:
    open(log, "wb").write(body); a = xplink.atc_plan(log)
    open(log, "ab").write(b"\n0 something else\n" * 50); b = xplink.atc_plan(log)
    open(log, "ab").write(b"\n" + body); c = xplink.atc_plan(log)
    check("2 one filing keeps its id while the log grows; filing again is a new one", (a["id"] == b["id"], a["id"] == c["id"]), (True, False))
else:
    check("2 a log fixture with a filed plan exists", False)

# ── 3. installed aircraft ──
X = os.path.join(TMP, "XP")
def acf(path, icao, pad=0):
    p = os.path.join(X, "Aircraft", *path.split("/")); os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "wb").write(b"I\n1200 Version\nACF\n" + b"P acf/_x 1\n" * pad + (b"P acf/_ICAO " + icao.encode() + b"\n" if icao else b""))
acf("ToLiss/a321.acf", "A321", 20000); acf("ToLiss/a321_XP11.acf", "A321"); acf("Q4/Q4XP.acf", "DH8D"); acf("Laminar/b738.acf", "B738"); acf("Laminar/nothing.acf", "")
acf("Laminar/A330_AI.acf", "A339"); acf("Traffic Global/x.acf", "A388")
fl = xplink.Fleet(); check("3 types from the aircraft files; AI aircraft and Traffic Global are not yours to fly", fl.scan(X), ["A321", "B738", "DH8D"])
reads = []; real = open
xplink.open = lambda *a, **k: (reads.append(a[0]), real(*a, **k))[1]
fl.scan(X); check("3 the second look reads no file again", reads, [])
time.sleep(0.02); acf("Laminar/b738.acf", "B38M", 1); fl.scan(X); check("3 only a changed one", ([os.path.basename(p) for p in reads], fl.scan(X)), (["b738.acf"], ["A321", "B38M", "DH8D"]))
del xplink.open
fl = xplink.Fleet(); first = fl.get(X); end = time.time() + 5
while fl.get(X) is None and time.time() < end: time.sleep(0.02)
check("3 in the background: not known yet, then the list", (first, fl.get(X)), (None, ["A321", "B38M", "DH8D"]))
check("3 another folder is never answered with the old list", fl.get(os.path.join(TMP, "none")), None)

# ── 4. troubleshooter ──
FL = {"id": "r", "ac": "A321", "cs": "ACA848", "flt": "848", "dep": "CYYZ", "dest": "KPHX"}
GOOD = {"stale": False, "dataOk": True, "data": "D", "dir": "X", "dirOk": True, "found": None, "state": "connected", "version": "12.4.5", "port": 8086, "otherPort": None, "icao": "A321",
        "plugin": {"file": "ok", "on": True, "live": True}, "flight": FL, "phase": "gate", "live": {}, "depNm": 0.4, "ofp": "filed", "fmsDir": True, "fmsFile": "CYYZKPHX.fms",
        "features": {}, "deskWhy": "", "canLink": True, "logonSaved": True, "callsignSrc": "auto", "toliss": True, "callsign": "ACA848", "online": True, "weather": 1}
run = lambda **k: doctor.run(dict(GOOD, **k))
st = lambda q: {x["id"]: x["st"] for x in q}
def one(i, **k): return next(x for x in run(**k) if x["id"] == i)
check("4 everything in order: every check is ok", set(st(run()).values()), {"ok"})
check("4 the order runs from the program to the messages", [x["id"] for x in run()], ["app", "dir", "xp", "plug", "load", "rel", "ac", "pos", "time", "plan", "fms", "msg"])
FIXED = {"dir": ("dir", dict(dirOk=False, found="D:\\X")), "port": ("xp", dict(state="api_off", port=8099, otherPort=8086, plugin={"file": "absent", "on": True, "live": False})),
         "plugin_on": ("xp", dict(state="blocked", plugin={"file": "ok", "on": False, "live": False})), "plugin_put": ("plug", dict(state="not_running", plugin={"file": "absent", "on": True, "live": False})),
         "boardHold": ("time", dict(live={"gated": True})), "mcduTx": ("msg", dict(features={"mcduTx": False}, deskWhy="off")), "twoway": ("ask", dict(features={"twoway": False})),
         "link": ("msg", dict(deskWhy="aircraft")), "callsign": ("msg", dict(callsignSrc="toliss", toliss=False)), "page_ofp": ("plan", dict(ofp="error")), "page_fms": ("fms", dict(fmsFile=None))}
check("4 updates are no longer in the troubleshooter (the chip beside the clock)", ("update" in doctor.FIXES, any(x["id"] == "update" for x in run(update={"version": "9.0.0"}))), (False, False))
OLDXP = dict(state="api_off", plugin={"file": "ok", "on": True, "live": False})
check("4 an X-Plane too old for the web interface is named, with what to do", [(one("xp", version=v, **OLDXP)["say"].startswith("This X-Plane is version"), "Update X-Plane" in " ".join(one("xp", version=v, **OLDXP)["steps"])) for v in ("12.0.9", "12.1.3", "12.1.4", "12.4.5", None, "junk")],
      [(True, True), (True, True), (False, False), (False, False), (False, False), (False, False)])
NOPLUG = dict(state="not_running", plugin={"file": "absent", "on": True, "live": False})
check("4 the plugin could not be installed by itself: the reason is said, the button stays", ("Access is denied" in one("plug", pluginWhy="Not installed: Access is denied", **NOPLUG)["say"], one("plug", pluginWhy="Not installed: Access is denied", **NOPLUG)["fix"]["id"], "could not" in one("plug", **NOPLUG)["say"]), (True, "plugin_put", False))
check("4 a repair that failed is never listed as a repair", [x["id"] for x in run(repairs=[])].count("rep"), 0)
check("4 started from the downloaded folder, its own window blocked: Install is the way, nothing is called broken", [(one("app", win=True, windowFailed=True, installed=i)["st"], "double-click Install" in " ".join(one("app", win=True, windowFailed=True, installed=i)["steps"])) for i in (False, True)] + [one("app", win=False, windowFailed=True)["st"], doctor.first(run(win=True, windowFailed=True))],
      [("tip", True), ("tip", False), "ok", None])
check("4 every change the program may make is offered where it helps", {k: (one(i, **f)["fix"] or {}).get("id") for k, (i, f) in FIXED.items()}, {k: k for k in doctor.FIXES})
check("4 X-Plane running: the plugin is never offered as a click, the steps start with closing it", (one("plug", plugin={"file": "absent", "on": True, "live": False})["fix"], one("plug", plugin={"file": "absent", "on": True, "live": False})["steps"][0]), (None, "Close X-Plane."))
check("4 before X-Plane starts nothing is called broken", doctor.first(run(state="not_running", icao="", version=None, plugin={"file": "ok", "on": True, "live": False}, callsign=None, online=None, depNm=None, weather=None)), None)
check("4 without a release nothing is called broken", doctor.first(run(flight={}, phase=None, depNm=None, ofp="none", deskWhy="")), None)
check("4 wrong aircraft: the release and X-Plane are both named", one("ac", icao="B738")["say"], "The release is for the A321-200. X-Plane has B738 loaded.")
check("4 the XLR is flown with the A321 model", one("ac", flight=dict(FL, ac="A21N"))["st"], "ok")
check("4 once under way nobody is sent back to the gate", [one("pos", phase="off", depNm=900)["st"], one("ac", phase="off", icao="B738")["st"], one("plan", phase="off", ofp="none")["st"]], ["ok", "tip", "tip"])
check("4 a typing error in the MCDU", [one("msg", callsign="ACA884")["say"], one("msg", callsign="ACA884")["steps"][1]], ["The aircraft says ACA884. The release says ACA848.", "Type ACA848 in FLT NBR."])
check("4 the Dash 8 is not a fault", one("msg", flight=dict(FL, ac="DH8D"), deskWhy="aircraft", canLink=False)["st"], "ok")
bad = []
axes = dict(state=["connected", "no_flight", "not_running", "api_off", "blocked"], phase=["gate", "out", "off", "on", "in"], ofp=["filed", "none", "other", "error"], deskWhy=["", "off", "aircraft", "logon"],
            plugin=[{"file": f, "on": o, "live": v} for f in ("ok", "old", "absent", "none") for o in (True, False) for v in (True, False) if not (v and (f in ("absent", "none") or not o))], flight=[FL, {}], dirOk=[True, False], callsign=["ACA848", None])
n = 0
for v in itertools.product(*axes.values()):
    k = dict(zip(axes, v)); n += 1
    if k["deskWhy"] == "off": k["features"] = {"mcduTx": False}
    if k["state"] != "connected": k.update(icao="", depNm=None, callsign=None, online=None, weather=None)
    q = run(**k)
    for x in q:
        if x["st"] not in ("ok", "bad", "tip", "wait") or not x["say"] or (x["st"] == "bad" and not (x["steps"] or x["fix"])) or (x["fix"] and x["fix"]["id"] not in doctor.FIXES) \
           or (x["st"] == "ok" and (x["steps"] or x["fix"])) or (x["st"] == "bad" and not x["steps"] and not x["alt"]) or any(not t.endswith(".") for t in x["steps"] + x["alt"]) or "None" in x["say"].replace("None open", "").replace("None is loaded", ""):
            bad.append((x, k))
check(f"4 {n} situations: every fault has a fix or steps, every fix is allowed", bad[:1], [])

# a whole repair: the pilot does exactly what the first fault says, again and again, until nothing is left
world = dict(GOOD, stale=True, dirOk=False, found="D:\\X", state="blocked", plugin={"file": "absent", "on": True, "live": False}, icao="B738", depNm=1700.0, ofp="error", fmsFile=None, features={"twoway": False}, callsign="ACA1", online=False)
DO = {"app": dict(stale=False), "dir": dict(dirOk=True), "xp": dict(state="connected"), "ac": dict(icao="A321"), "pos": dict(depNm=0.1), "plan": dict(ofp="filed"), "fms": dict(fmsFile="A.fms")}
path = []
while len(path) < 20:
    x = doctor.first(doctor.run(world))
    if not x: break
    path.append(x["id"])
    if x["id"] == "msg": world.update(dict(features={"twoway": world["features"].get("twoway", True)}, deskWhy="") if not world["features"].get("mcduTx", True) else dict(callsign="ACA848") if world["callsign"] != "ACA848" else dict(online=True))
    elif x["id"] == "ask": world["features"] = {}
    else: world.update(DO[x["id"]])
check("4 a whole repair, from the first fault to the last", path, ["app", "dir", "xp", "ac", "pos", "plan", "fms", "msg", "msg"])
check("4 ... and then only the plugin and the switched-off requests are left as suggestions", {k: v for k, v in st(doctor.run(world)).items() if v != "ok"}, {"plug": "tip", "ask": "tip"})
check("4 a choice of the pilot is not a fault", [one("msg", deskWhy="off", features={"mcduTx": False})["st"], one("msg", deskWhy="aircraft")["st"], one("msg", deskWhy="logon", logonSaved=False)["st"], one("msg", deskWhy="logon", logonSaved=True)["st"]], ["tip", "tip", "tip", "bad"])

# the changes themselves
class Ac:
    flight, on = {"ac": "A321"}, []
    def set_feature(self, k, v): self.on.append((k, v)); return ""
saved = []
app.ACARS, app.apply_settings = Ac(), lambda: saved.append("applied")
app.SETTINGS = type("S", (), {"v": {"links": {"A321": False, "A330": True}, "callsignSrc": "toliss"}, "detect": staticmethod(lambda: ["D:\\X"]), "set": lambda s, k, v: (saved.append((k, v)), "")[1]})()
app.process_running = lambda *a: True
check("4 only listed changes are made", [app.doctor_fix(x) for x in ("", "rm", "page_ofp")], ["Unknown change"] * 3)
check("4 the plugin is never copied while X-Plane runs", app.doctor_fix("plugin_put"), "Close X-Plane first")
saved.clear(); app.ACARS.on.clear()
check("4 folder, callsign, link, switch", ([app.doctor_fix(x) for x in ("dir", "callsign", "link", "mcduTx")], [x for x in saved if x != "applied"], app.ACARS.on),
      ([""] * 4, [("xplaneDir", "D:\\X"), ("callsignSrc", "auto"), ("links", {"A321": True, "A330": True})], [("mcduTx", True)]))

shutil.rmtree(TMP, ignore_errors=True)
print(f"{len(passes)} passed, {len(fails)} failed" + (": " + "; ".join(fails) if fails else ""))
print("FAILURES" if fails else "ALL PASS")
sys.stdout.flush()
os._exit(1 if fails else 0)
