"""X-Plane connection settings, flight route sources and company messages without a datalink (10 Dec 2026).
No network: X-Plane and Hoppie are fakes or a closed port (never 8086 or 8797); files go to TEMP folders.
Run:  python tests/t_xplink.py
"""
import base64, http.client, http.server, importlib.machinery, importlib.util, json, os, shutil, sys, tempfile, threading, time, types
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__)); APP = os.path.dirname(HERE); FIX = os.path.join(HERE, "fixtures")
sys.path.insert(0, APP)
passes, fails = [], []


def check(name, got, want):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + name + f": {got!r}" + ("" if ok else f"  (want {want!r})"))
    (passes if ok else fails).append(name)


import acars, xplink  # noqa: E402
TMP = tempfile.mkdtemp(prefix="acd_xplink_")


def make_xp(name):
    d = os.path.join(TMP, name)
    os.makedirs(os.path.join(d, "Output", "FMS plans"))
    open(os.path.join(d, "X-Plane.exe"), "w").close()
    return d


XA, XB = make_xp("X-Plane A"), make_xp("X-Plane B")

# ── 1. settings ──
cfg = os.path.join(TMP, "xplane.json")
S = xplink.Settings(lambda: cfg, XA, lambda: [XB])
check("1 no file: the defaults", S.load(), xplink.defaults())
check("1 the usual folder is used", S.xplane_dir(), (XA, "auto"))
check("1 a folder without X-Plane.exe is refused", S.set("xplaneDir", TMP), "X-Plane.exe is not in that folder")
check("1 a pasted path in quotes is taken", (S.set("xplaneDir", '"' + XB + '"'), S.xplane_dir()), ("", (XB, "set")))
check("1 saved and read again", xplink.Settings(lambda: cfg, XA).load()["xplaneDir"], XB)
check("1 empty: back to automatic", (S.set("xplaneDir", ""), S.xplane_dir()[1]), ("", "auto"))
check("1 port: text number taken, nonsense refused", (S.set("port", "8090"), S.v["port"], bool(S.set("port", "80")), bool(S.set("port", True)), S.v["port"]), ("", 8090, True, True, 8090))
check("1 unknown choice and unknown setting refused", (S.set("routeSrc", "x"), S.set("nope", 1)), ("Unknown choice", "Unknown setting"))
check("1 one aircraft switched off, the others stay", (S.set("links", {"A330": False}), S.v["links"]), ("", {"A321": True, "XLR": True, "A330": False, "Q400": False}))
check("1 the Dash 8 cannot be switched on (no datalink in its FMS)", (S.set("links", {"Q400": True}), S.v["links"]["Q400"]), ("", False))
open(cfg, "w").write('{"port": 99999999, "gateSrc": "tg", "links": 3, "junk": 1}')
check("1 a damaged file: good values kept, the rest default", (S.load()["port"], S.v["gateSrc"], S.v["links"], "junk" in S.v), (8086, "tg", xplink.LINKS, False))
check("1 no X-Plane at the usual place: the installer's record", xplink.Settings(lambda: cfg, os.path.join(TMP, "none"), lambda: [XB]).xplane_dir(), (XB, "auto"))
check("1 none at all: said so", xplink.Settings(lambda: cfg, os.path.join(TMP, "none"), lambda: []).xplane_dir()[1], "missing")
open(os.path.join(TMP, "x-plane_install_12.txt"), "w").write(XA.replace("\\", "/") + "/\nC:/gone/\n")
check("1 installer file: mixed slashes, missing folders dropped", xplink.detect(TMP), [XA])

# ── 2. the route from X-Plane's own .fms plans ──
FMS = """I
1100 Version
CYCLE 2612
ADEP KPHX
DEPRWY RW07L
SID FORPE1
ADES CYYZ
NUMENR 4
1 KPHX ADEP 1135.000000 33.434278 -112.011583
3 ABQ DRCT 35000.000000 35.043794 -106.816311
11 QWERI DRCT 35000.000000 42.681944 -82.258611
1 CYYZ ADES 3100.000000 43.676072 -79.630475
"""
pl = os.path.join(XA, "Output", "FMS plans")
open(os.path.join(pl, "KPHXCYYZ01.fms"), "w").write(FMS.replace("ABQ", "OLD"))
open(os.path.join(pl, "new.fms"), "w").write(FMS)
open(os.path.join(pl, "KPHXCYYZ01.fms.bak"), "w").write(FMS.replace("ABQ", "BAK"))
open(os.path.join(pl, "other.fms"), "w").write(FMS.replace("CYYZ", "CYUL"))
os.utime(os.path.join(pl, "KPHXCYYZ01.fms"), (1000, 1000)); os.utime(os.path.join(pl, "new.fms"), (2000, 2000))
r = xplink.fms_route(XA, "KPHX", "CYYZ")
check("2 the newest plan of this leg, without the airports", (r["file"], r["pts"]), ("new.fms", [["ABQ", 35.043794, -106.816311], ["QWERI", 42.681944, -82.258611]]))
check("2 no plan for the leg / no folder", (xplink.fms_route(XA, "CYYZ", "KPHX"), xplink.fms_route(TMP, "KPHX", "CYYZ")), (None, None))

# ── 3. the plan filed with X-Plane's own ATC (last flight's log) ──
hold = os.path.join(FIX, "Log_ATC_hold.txt")
head = b"".join(open(hold, "rb").read().splitlines(keepends=True)[:1])
blk = head + b"""0:12:24.489 D/ATC: Route change for p=0 (C-GTLU)
0:12:24.489 D/ATC: ====
0:12:24.489 D/ATC: Routing is currently:
0:12:24.489 D/ATC:   Wpt 0: ('MAXXO') lon=-106.696602, lat=34.393978, Nav type = FIX
0:12:24.489 D/ATC:     Seg '': IFR - Normal
0:12:24.489 D/ATC:   Wpt 1: ('PNH') lon=-101.699028, lat=35.235062, Nav type = VOR
0:12:24.489 D/ATC: ====
"""
lg = os.path.join(XA, "Log_ATC.txt"); open(lg, "wb").write(blk)
a = xplink.atc_plan(lg)
check("3 filed plan: leg, level, fixes", (a["dep"], a["dest"], a["alt"], [p[0] for p in a["pts"]], a["pts"][0][1:]), ("KPHX", "CYYZ", 35000, ["MAXXO", "PNH"], [34.393978, -106.696602]))
open(lg, "ab").write(b"2:06:04.414 I/ATC: p=0 (C-GTLU) Popup FP filed to CYYZ at 35000 via LBL DCT IRK, type=2\n2:06:04.5 D/ATC: Routing is currently: \n2:06:04.5 D/ATC:   Wpt 0: ('LBL') lon=-100.9, lat=37.0, Nav type = VOR\n2:06:04.5 D/ATC: ====\n")
a = xplink.atc_plan(lg)
check("3 a plan filed in the air replaces it", (a["dep"], a["dest"], [p[0] for p in a["pts"]]), (None, "CYYZ", ["LBL"]))
check("3 other aircraft's plans are not ours", xplink.atc_plan(os.path.join(TMP, "x-plane_install_12.txt")), None)
check("3 no log", xplink.atc_plan(os.path.join(TMP, "nope")), None)


# ── 4. company messages: aircraft without a datalink, desk requests, stand without Traffic Global ──
class NoThread:
    def __init__(self, *a, **k): pass
    def start(self): pass


class Sync:
    def __init__(self, target=None, args=(), kwargs=None, **k): self.t, self.a = target, args
    def start(self): self.t(*self.a)


class FakeXP:
    def __init__(self): self.v, self.writes = {}, []
    def read_named(self, n): return self.v.get(n)
    def write_named(self, n, x): self.writes.append(n); return True
    def reachable(self): return True


class FakeFollow:
    def __init__(self): self.s = {"armed": "R1", "times": {}, "live": {}, "xp": {"state": "connected"}}
    def snapshot(self): return self.s


real = acars.threading
ns = lambda T: types.SimpleNamespace(Thread=T, RLock=real.RLock, Lock=real.Lock)
def engine(name, opts, logon=False):
    d = os.path.join(TMP, name); os.makedirs(d)
    acars.threading = ns(NoThread)
    a = acars.Acars(FakeXP(), FakeFollow(), d, XA, lambda m: None)
    acars.threading = ns(Sync)
    a.opts = lambda: dict(xplink.defaults(), **opts)
    a.sim_up = True
    a.sent = []
    a._hoppie = lambda to, typ, packet, **k: (a.sent.append((to, typ)), packet)[1]
    a.logon = (lambda: "CODE") if logon else (lambda: "")
    a._prepare = lambda icao: None
    return a
def flight(ac, **k): return dict({"id": "R1", "flt": "AC103", "cs": "ACA103", "dep": "CYOW", "dest": "CYYZ", "ac": ac, "acName": ac,
                                  "blockMin": 60, "pax": 70, "cap": 78, "remarks": [], "filed": True, "release": 1, "std": time.time() + 3600, "schedOut": None}, **k)
b64 = lambda s: base64.b64encode(s.encode() + b"\0").decode()

q = engine("q400", {}, logon=True); q.set_flight(flight("DH8D")); q._tick(0)
check("4 Dash 8: the release is shown here, nothing goes to Hoppie", ([(m["type"], m["status"], m["to"]) for m in q.msgs], q.sent), ([("RLS", "desk", "DESK")], []))
q._tick(0); check("4 ... once", len(q.msgs), 1)
check("4 state says why", (q.state()["desk"], q.state()["deskWhy"]), (True, "aircraft"))
n = engine("nologon", {}); n.set_flight(flight("A321")); n._tick(0)
check("4 no Hoppie code: shown here", ([m["status"] for m in n.msgs], n.state()["deskWhy"]), (["desk"], "logon"))
n.cfg["features"] = {"desk": False}; n.msgs = []; n._tick(0); check("4 switched off: as before, nothing", n.msgs, [])
t = engine("toliss", {}, logon=True); t.set_flight(flight("A321")); t._tick(0)
check("4 A321 before the MCDU flight number: waits", (t.callsign, t.msgs), ("", []))
t.xp.v["toliss_airbus/init/flight_no"] = b64("ACA60T"); t._tick(0)
check("4 A321: to the MCDU's own flight number", [(m["type"], m["to"], m["status"]) for m in t.msgs], [("RLS", "ACA60T", "sent")])
t.cfg["features"] = {"mcduTx": False}; t.msgs = []; t._tick(0)
check("4 sending to the MCDU off: shown here", ([m["status"] for m in t.msgs], t.state()["deskWhy"]), (["desk"], "off"))
l = engine("a330", {}, logon=True); l.set_flight(flight("A333")); l._tick(0)
check("4 A330: to the release's callsign", [(m["type"], m["to"]) for m in l.msgs], [("RLS", "ACA103")])
l2 = engine("a330id", {"callsignSrc": "flightid"}, logon=True); l2.set_flight(flight("A333")); l2.xp.v["sim/cockpit2/radios/actuators/flight_id"] = b64("ACA9"); l2._tick(0)
check("4 A330 with X-Plane's flight ID chosen", [m["to"] for m in l2.msgs], ["ACA9"])
l3 = engine("a330off", {"links": dict(xplink.LINKS, A330=False)}, logon=True); l3.set_flight(flight("A333")); l3._tick(0)
check("4 A330 switched off: shown here", [m["status"] for m in l3.msgs], ["desk"])

check("4 ask from the desk: unknown code", q.desk_request("ABC"), "Unknown request")
check("4 delay from the desk", (q.desk_request("dly20"), [(m["type"], m["status"]) for m in q.msgs[1:]], q.flight["_pilotDelay"]["min"]), ("", [("REQ", "received"), ("ACK", "desk")], 20))
check("4 the request and its answer belong to the flight", {m["rel"] for m in q.msgs}, {"R1"})
check("4 the same question within a minute", q.desk_request("DLY20"), "Already asked less than a minute ago")
check("4 the desk never sends to Hoppie", q.sent, [])
q.set_flight(None); check("4 no flight open", q.desk_request("WX"), "No flight open")

STANDS = {"CYYZ": {"stands": [{"name": "Gate 5", "kind": "gate", "equip": {"jets"}, "size": "D", "ops": "airline", "airlines": ["ACA"], "lat": 43.6, "lon": -79.6}], "lat": 43.6, "lon": -79.6}}
g = engine("gate", {"gateSrc": "auto"}); g.stands = dict(STANDS)
check("4 stand without Traffic Global: from the airport data, nothing written", (g._choose_gate(flight("A321"))[0], g.xp.writes), ("Gate 5", []))
os.makedirs(os.path.join(XA, "Resources", "plugins", "Traffic Global"))
check("4 Traffic Global installed but not answering yet: wait first", g._choose_gate(flight("A321")), (None, "Traffic Global not readable"))
check("4 ... then the airport data", g._choose_gate(flight("A321", _gateRetryAt=1))[0], "Gate 5")
g.opts = lambda: {"gateSrc": "off"}; check("4 stand off", g._choose_gate(flight("A321"))[0], None)
check("4 plugins found by folder", xplink.plugins(XA), {"tg": True, "slm": False, "fwl": False, "landing": False})
acars.threading = real

# ── 5. the server ──
loader = importlib.machinery.SourceFileLoader("dispatcher", os.path.join(APP, "Dispatcher.pyw"))
spec = importlib.util.spec_from_loader("dispatcher", loader); app = importlib.util.module_from_spec(spec); loader.exec_module(app)
app.DATA_DIR = os.path.join(TMP, "data"); os.makedirs(app.DATA_DIR); app.LOG_FILE = os.path.join(TMP, "log.txt")
app.XP_PORT = 9; app.SETTINGS.builtin = XA; app.SETTINGS.v = dict(xplink.defaults(), port=9)
app.process_running = lambda n=None: False
app.apply_settings()
check("5 folder taken over everywhere", (app.XPLANE_DIR, app.FMS_DIR, app.TOUCHDOWN_FILE), (XA, os.path.join(XA, "Output", "FMS plans"), os.path.join(XA, "Output", "acd_touchdowns.jsonl")))
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler); P = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
def call(m, p, b=None):
    c = http.client.HTTPConnection("127.0.0.1", P, timeout=20); c.request(m, p, json.dumps(b) if b is not None else None, {"Content-Type": "application/json"})
    r = c.getresponse(); d = r.read(); c.close(); return r.status, json.loads(d) if d[:1] in (b"{", b"[") else d
st, j = call("GET", "/xp/settings"); check("5 settings read", (st, j["settings"]["routeSrc"], j["dir"], j["dirSrc"]), (200, "auto", XA, "auto"))
st, j = call("POST", "/xp/settings", {"key": "xplaneDir", "value": XB}); check("5 folder changed while running", (j["error"], app.XPLANE_DIR, app.FMS_DIR), ("", XB, os.path.join(XB, "Output", "FMS plans")))
st, j = call("POST", "/xp/settings", {"key": "xplaneDir", "value": "C:\\Windows"}); check("5 wrong folder: said, nothing changed", (j["error"], app.XPLANE_DIR), ("X-Plane.exe is not in that folder", XB))
call("POST", "/xp/settings", {"key": "xplaneDir", "value": ""})
st, j = call("GET", "/xp/route?dep=KPHX&dest=CYYZ"); check("5 route sources", (j["fms"]["file"], j["atc"]["dest"], j["atc"]["pts"][0][0]), ("new.fms", "CYYZ", "LBL"))
st, j = call("GET", "/xp/route?dep=KPHX&dest=CYOW"); check("5 ATC plan of another leg is not used", (j["fms"], j["atc"]), (None, None))
check("5 bad airports", call("GET", "/xp/route?dep=../x&dest=CYOW")[0], 400)
st, j = call("GET", "/xp/status"); check("5 status without X-Plane", (j["state"], j["dirOk"], j["fmsDir"], j["atcLog"], j["plugins"]["tg"]), ("not_running", True, True, True, True))
check("5 no port leaks: the test never used 8086", app.XP_PORT, 9)
srv.shutdown()

f = app.Follower.__new__(app.Follower); f.times, f.skip_gate, f.cand, f.armed = {}, False, None, {"id": "x"}
v = {"pb": 0, "gs": 5, "gnd": 1, "bcn": 1, "board": 0, "zt": 0, "zd": 1}
f.step(v, time.time()); check("5 boarding hold: no OUT while SimLoad boards", (f.live["gated"], f.cand), (True, None))
f.step({**v, "slmPax": 144}, time.time()); check("5 boarding hold: SimLoad with passengers planned waits", f.live["gated"], True)
f.cand = None; f.step({**v, "slmPax": 0}, time.time()); check("5 SimLoad installed, no flight set up: OUT goes ahead (11 Dec 2026)", (f.live["gated"], f.cand[0]), (False, "out"))
check("5 the planned passengers are read, optionally", (app.REFS.get("slmPax"), "slmPax" in app.OPTIONAL), ("SimLoadManager/pax_total", True))
f.cand = None; app.feature = lambda k: False; f.step(v, time.time()); check("5 boarding hold off: OUT goes ahead", (f.live["gated"], f.cand[0]), (False, "out"))

shutil.rmtree(TMP, ignore_errors=True)
print(f"{len(passes)} passed, {len(fails)} failed" + (f": {fails}" if fails else "")); print("ALL PASS" if not fails else "FAILURES")
sys.exit(1 if fails else 0)
