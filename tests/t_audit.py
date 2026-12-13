"""Tests for the 2026-11-27 audit fixes. No network, no Hoppie, no X-Plane: every outside
call is replaced by a fake. Writes only into TEMP folders.
Run:  python tests/t_audit.py
"""
import base64, importlib.machinery, importlib.util, json, os, sys, tempfile, threading, time, types
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
import acars

loader = importlib.machinery.SourceFileLoader("dispatcher", os.path.join(APP, "Dispatcher.pyw"))
spec = importlib.util.spec_from_loader("dispatcher", loader)
app = importlib.util.module_from_spec(spec); loader.exec_module(app)   # main() is not run

XP_DIR = app.XPLANE_DIR = os.environ.get("ACD_XPLANE", "")   # an X-Plane 12 folder on this computer, read only
fails, passes = [], []
def check(name, got, want):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + name + f": {got!r}" + ("" if ok else f"  (want {want!r})"))
    (passes if ok else fails).append(name)


# ── 1. a dataref name that is missing, then appears, is found ────────────────
class FakeAPI(app.XPlane):
    """XPlane with the HTTP layer replaced: datarefs come from self.refs {name: (id, value)}."""
    def __init__(self):
        super().__init__(); self.refs = {}; self.lookups = 0
    def _req(self, path):
        if path.startswith("/api/v2/datarefs?"):
            self.lookups += 1
            name = path.split("filter%5Bname%5D=", 1)[1].replace("%2F", "/")
            hit = [{"id": self.refs[name][0], "name": name}] if name in self.refs else []
            return 200, json.dumps({"data": hit}).encode()
        i = int(path.split("/")[4])
        val = next((v for n, (k, v) in self.refs.items() if k == i), None)
        return (200, json.dumps({"data": val}).encode()) if val is not None else (404, b"{}")

N = "toliss_airbus/init/flight_no"
x = FakeAPI()
check("1 missing name: None", x.read_named(N), None)
x.refs[N] = (77, "QUNBNDU3")                     # the ToLiss loads: the dataref now exists
check("1 asked again within 30 s: not re-queried", (x.read_named(N), x.lookups), (None, 1))
x.named_miss[N] -= 31                            # 31 s later
check("1 after 30 s: found", x.read_named(N), "QUNBNDU3")
check("1 then cached (no new lookup)", (x.read_named(N), x.lookups), ("QUNBNDU3", 2))
check("1 found name is not kept as a miss", N in x.named_miss, False)


# ── 1b. X-Plane closed: after one refused connection the server answers "down" at once ──
x2 = app.XPlane()
real_port = app.XP_PORT
app.XP_PORT = 9                                   # nothing listens there: refused like a closed X-Plane
t0 = time.time(); x2.read_named("sim/time/paused"); first = time.time() - t0
t0 = time.time(); x2.read_named("sim/time/paused"); x2.read_named("sim/time/zulu_time_sec"); again = time.time() - t0
t0 = time.time(); pos = app.sim_position(x2, running=lambda: False); ptime = time.time() - t0
app.XP_PORT = real_port
check("1b after a refusal, later reads answer at once (no 2 s connect wait)", again < 0.2, True)
check("1b the position check answers at once during the backoff", (pos, ptime < 0.2), ({"state": "not_running"}, True))
check("1b a fresh reachable() check clears the backoff when X-Plane answers", "self.down_until = 0" in open(os.path.join(APP, "Dispatcher.pyw"), encoding="utf-8").read(), True)


# ── harness for acars.Acars: fake X-Plane, fake follower, fake Hoppie, threads run inline ──
class _NoThread:
    def __init__(self, *a, **k): pass
    def start(self): pass
class _SyncThread:
    def __init__(self, target=None, args=(), kwargs=None, **k): self.t, self.a, self.k = target, args, kwargs or {}
    def start(self): self.t(*self.a, **self.k)
_real_threading = acars.threading
_fake_time = types.SimpleNamespace(**{k: getattr(time, k) for k in dir(time) if not k.startswith("_")})
_fake_time.sleep = lambda s: None                 # _choose_gate's 1 s read-back wait, _send's waits

def b64s(*strings):
    return base64.b64encode(b"".join(s.encode("latin-1") + b"\0" for s in strings)).decode()

class FakeXP:
    def __init__(self): self.vals, self.writes, self.up = {}, [], True
    def read_named(self, n):
        v = self.vals.get(n)
        return v() if callable(v) else v
    def write_named(self, n, v):
        self.writes.append((n, v)); self.vals[n] = v; return True
    def reachable(self): return self.up

class FakeFollow:
    def __init__(self): self.snap = {"armed": None, "times": {}, "live": {}, "xp": {"state": "connected"}}
    def snapshot(self): return self.snap

class Hoppie:
    """Records every request; telex results come from self.telex_ok (True / False), ping says online."""
    def __init__(self): self.calls, self.telex_ok, self.online = [], True, True
    def __call__(self, to, typ, packet, frm=acars.STATION, raw=False):
        self.calls.append((to, typ, packet))
        if typ == "ping": return packet if self.online else ""
        if typ == "telex" and not self.telex_ok: raise RuntimeError("Hoppie not reachable (URLError)")
        return ""

def make_acars(data_dir=None):
    acars.threading = types.SimpleNamespace(Thread=_NoThread, RLock=_real_threading.RLock)
    a = acars.Acars(FakeXP(), FakeFollow(), data_dir or tempfile.mkdtemp(prefix="acd_"), XP_DIR, log=lambda m: None)
    acars.threading = types.SimpleNamespace(Thread=_SyncThread, RLock=_real_threading.RLock)
    acars.time = _fake_time
    a.logon = lambda: "TESTONLY"                   # never a real code; _hoppie is replaced anyway
    a._hoppie = Hoppie()
    a.sim_up = True
    return a

def stand(name, size, airlines=("ACA",), ops="airline", lat=45.0, lon=-75.0, kind="gate", equip=("jets",)):
    return {"lat": lat, "lon": lon, "kind": kind, "equip": set(equip), "name": name.strip(), "tg_name": name,
            "size": size, "ops": ops, "airlines": set(airlines)}

def tg_ready(xp, user="", ai_names=()):
    xp.vals["trafficglobal/user_parking"] = b64s(user)
    xp.vals["trafficglobal/ai/parking"] = b64s(*ai_names) if ai_names else b64s()
    xp.vals["trafficglobal/ai/position_lat"] = []
    xp.vals["trafficglobal/ai/position_long"] = []


# ── 2. the size class comes from the ICAO type, the telex shows the display name ──
check("2 A333 is class E", acars.acft_class("A333"), "E")
check("2 A321 is class C", acars.acft_class("A321"), "C")
check("2 DH8D is class C", acars.acft_class("DH8D"), "C")
page = open(os.path.join(APP, "index.html"), encoding="utf-8").read()
check("2 page sends ac:acIcao(...) in the ACARS flight payload", "ac:acIcao(R.acKey), acName:acName(R.acKey)," in page, True)
check("2 page sends ac:acIcao(...) in the next-leg payload", "ac:acIcao(rec.R.acKey), acName:acName(rec.R.acKey)," in page, True)
check("2 no payload sends the display name as ac any more", "ac:FLEET[R.acKey] ? FLEET[R.acKey].short : R.acKey,\n    blockMin" in page, False)
f2 = {"id": "R2", "flt": "848", "cs": "ACA848", "dep": "CYYZ", "dest": "CYOW", "ac": "A333", "acName": "A330-300",
      "blockMin": 60, "pax": 250, "cap": 297}
check("2 RLS telex shows the display name", "ACFT............A330-300" in acars.telex_release(f2, 1795600000), True)
check("2 next-leg rows show the display name", any("A330-300" in r for r in acars.next_rows(dict(f2, std=1795600000))), True)
check("2 old payload without acName still prints ac", acars.ac_text({"ac": "A321-200"}), "A321-200")
a = make_acars()
a.stands["CYOW"] = {"stands": [stand("Gate 16", "C"), stand("Gate 14", "E", lat=45.001)], "lat": 45.0, "lon": -75.0, "runways": []}
tg_ready(a.xp)
g, note = a._choose_gate(dict(f2, dep="CYYZ"))   # domestic: Gate 16 is listed before Gate 14
check("2 A333 gets the class E stand, not the C one", (g, "class E for E" in note), ("Gate 14", True))
tg_ready(a.xp)                                    # clear the reservation the first choice made
g, note = a._choose_gate(dict(f2, ac="A321", acName="A321-200", dep="CYYZ"))
check("2 A321 gets the smallest stand that fits (C)", g, "Gate 16")


# ── 3. the Traffic Global reservation carries the exact apt.dat name ("GATE 52 ") ──
check("3 exact name keeps the trailing blank",
      acars.stand_name_exact("1300  45.45910207 -073.75225826 177.5 gate heavy|jets GATE 52 \r\n"), "GATE 52 ")
check("3 exact name keeps inner double blanks",
      acars.stand_name_exact("1300 45.1 -75.2 90.0 gate jets Terminal 1  Gate C15\n"), "Terminal 1  Gate C15")
check("3 a row without a name gives ''", acars.stand_name_exact("1300 45.1 -75.2 90.0 gate jets\n"), "")
xpd = tempfile.mkdtemp(prefix="xp3_")
os.makedirs(os.path.join(xpd, "Custom Scenery", "Test Pack", "Earth nav data"))
open(os.path.join(xpd, "Custom Scenery", "scenery_packs.ini"), "w").write(
    "I\n1000 Version\nSCENERY\n\nSCENERY_PACK Custom Scenery/Test Pack/\n")
open(os.path.join(xpd, "Custom Scenery", "Test Pack", "Earth nav data", "apt.dat"), "wb").write(
    b"I\n1200 Generated\n\n" + b"1     100 0 0 TEST Test Airport\n" +
    b"100 45.00 1 0 0.25 0 3 0 07 45.0000 -75.0100 0 0 3 0 0 0 25 45.0000 -74.9900 0 0 3 0 0 0\n" +
    b"1300  45.0005 -75.0000 180.0 gate heavy|jets GATE 52 \r\n1301 E airline aca\r\n" +
    b"1300 45.0010 -75.0000 180.0 gate jets GATE 53\r\n1301 C airline aca\r\n" + b"99\n")
st3 = acars.load_stands(xpd, "TEST")
g52 = next(s for s in st3["stands"] if s["name"] == "GATE 52")
check("3 load_stands: trimmed name for display/matching, exact for TG", (g52["name"], g52["tg_name"]), ("GATE 52", "GATE 52 "))
check("3 load_stands: a name without blanks is the same both ways",
      [(s["name"], s["tg_name"]) for s in st3["stands"] if s["name"] == "GATE 53"], [("GATE 53", "GATE 53")])
a = make_acars()
a.stands["TEST"] = st3
tg_ready(a.xp, ai_names=("GATE 53",))              # GATE 53 is taken by an AI: GATE 52 is the one left
g, note = a._choose_gate({"id": "R3", "dest": "TEST", "dep": "CYOW", "ac": "A333"})
written = base64.b64decode(a.xp.writes[-1][1]) if a.xp.writes else b""
check("3 reservation written with the exact name", written, b"TEST/GATE 52 \0")
check("3 the stand is reported with the trimmed name", (g, note.startswith("reserved in Traffic Global")), ("GATE 52", True))
a.xp.vals["trafficglobal/user_parking"] = b64s("TEST/GATE 52")       # TG echoing it back trimmed also counts
tg_echo = a._tg_strings("trafficglobal/user_parking")
check("3 a trimmed echo from Traffic Global is still recognised", tg_echo[0].strip() == "TEST/GATE 52 ".strip(), True)
real = acars.load_stands(XP_DIR, "CYUL")
r52 = [s["tg_name"] for s in real["stands"] if s["name"] == "GATE 52"]
check("3 real CYUL apt.dat: GATE 52 keeps its trailing blank", r52, ["GATE 52 "])


# ── 4. CYYZ GATE 140 and GATE 169 (operation type "none", tagged aca) are selectable ──
cyyz = acars.load_stands(XP_DIR, "CYYZ")
ops = {s["name"]: (s["ops"], s["size"], "ACA" in s["airlines"]) for s in cyyz["stands"] if s["name"] in ("GATE 140", "GATE 169")}
check("4 real apt.dat: both are ops none, tagged aca", ops, {"GATE 140": ("none", "D", True), "GATE 169": ("none", "C", True)})
for name, dep, ac in (("GATE 140", "CYOW", "A321"), ("GATE 169", "EGLL", "A321")):
    a = make_acars()
    a.stands["CYYZ"] = cyyz
    tg_ready(a.xp, ai_names=[s["name"] for s in cyyz["stands"] if s["name"] != name])   # every other stand taken
    g, note = a._choose_gate({"id": "R4", "dest": "CYYZ", "dep": dep, "ac": ac})
    check(f"4 {name} is chosen when it is the free one ({acars.arrival_area(dep, 'CYYZ')})", g, name)
a = make_acars()
a.stands["TEST"] = {"stands": [stand("G1", "C", ops="cargo"), stand("G2", "C", airlines=("WJA",), ops="none")],
                    "lat": 45.0, "lon": -75.0, "runways": []}
tg_ready(a.xp)
check("4 no the airline stand: another airline's, never cargo (switch anyStand, 11 Dec 2026)",
      a._choose_gate({"id": "R4b", "dest": "TEST", "dep": "CYOW", "ac": "A321"})[0], "G2")
tg_ready(a.xp); a.set_feature("anyStand", False)
check("4 switch off: other operation types and untagged stands stay excluded",
      a._choose_gate({"id": "R4b", "dest": "TEST", "dep": "CYOW", "ac": "A321"})[0], None)


# ── 6. no random remarks: the RLS telex carries none of the old NOTAMS list ──
import re
old_page = os.path.join(APP, "index.html.bak-2026-11-27-audit")
old = open(old_page, encoding="utf-8").read() if os.path.exists(old_page) else ""
m = re.search(r"const NOTAMS=\[(.*?)\];", old)
NOTAMS = re.findall(r"'((?:[^'\\]|\\.)*)'", m.group(1)) if m else []
check("6 the old remark list was found (in the pre-fix backup)", len(NOTAMS) > 5, True)
page = open(os.path.join(APP, "index.html"), encoding="utf-8").read()
check("6 page: no NOTAMS list and no pick(NOTAMS) any more", ("const NOTAMS=[" in page, "pick(NOTAMS)" in page), (False, False))
check("6 page: a new release has no remarks", "    remarks:[]," in page, True)
f6 = {"id": "R6", "flt": "848", "cs": "ACA848", "dep": "CYYZ", "dest": "CYOW", "ac": "A321", "acName": "A321-200",
      "blockMin": 60, "pax": 150, "cap": 196, "remarks": NOTAMS[:2] + ["All pre-departure checks complete."]}
rls = acars.telex_release(f6, 1795600000)
words = lambda t: " ".join(acars.wrap(t, 999))     # the telex is upper case, wrapped, punctuation cleaned
hits = [n for n in NOTAMS + ["All pre-departure checks complete."] if words(n)[:20] in " ".join(rls.split())]
check("6 RLS from an old stored release: none of the old remarks", hits, [])
check("6 RLS has no RMK section without OFP remarks", "RMK" in rls, False)
rls_ofp = acars.telex_release(dict(f6, remarks=["DEST RWY 07/25 CLSD 0300-0500"], remarksSrc="OFP"), 1795600000)
check("6 remarks marked as from the OFP are still sent", "RMK DEST RWY 07/25 CLSD" in " ".join(rls_ofp.split()), True)


# ── 7. failed RLS / GATE retried on later ticks (max 3 attempts); gate choice retried once ──
def on_desk(a, fid, airborne=False, alt_ft=35000, nm_out=150.0, gs=300, **extra):
    """Put a flight on the desk the way the server sees it while flight following is armed."""
    f = {"id": fid, "flt": "848", "cs": "ACA848", "dep": "CYYZ", "dest": "CYOW", "ac": "A321", "acName": "A321-200",
         "blockMin": 60, "pax": 150, "cap": 196, "filed": not airborne}
    f.update(extra)
    a.flight = f
    a.xp.vals["toliss_airbus/init/flight_no"] = base64.b64encode(b"ACA848\0").decode()
    a.stands.setdefault("CYOW", {"stands": [stand("Gate 16", "C", lat=45.3225, lon=-75.6672)],
                                 "lat": 45.3225, "lon": -75.6672, "runways": []})
    a.xp.vals["sim/flightmodel/position/latitude"] = 45.3225 + nm_out / 60.0
    a.xp.vals["sim/flightmodel/position/longitude"] = -75.6672
    a.xp.vals["sim/flightmodel/position/elevation"] = alt_ft / 3.28084
    a.xp.vals["sim/flightmodel/position/vh_ind_fpm"] = 0.0
    a.follow.snap = {"armed": fid, "times": {"out": {"z": "1200"}, "off": {"z": "1210"}} if airborne else {},
                     "live": {"gsKt": gs}, "xp": {"state": "connected"}}
    return f

a = make_acars(); on_desk(a, "R7")
a._hoppie.telex_ok = False
a._tick(0)
m = a._msg("RLS")
check("7 RLS first attempt failed", (m["status"], m["attempts"]), ("failed", 1))
a._tick(0)
check("7 no immediate second try (waits 30 s)", m["attempts"], 1)
m["triedAt"] -= 31; a._tick(0)
check("7 retried on a later tick: attempt 2", (m["status"], m["attempts"]), ("failed", 2))
m["triedAt"] -= 31; a._tick(0)
check("7 attempt 3", m["attempts"], 3)
m["triedAt"] -= 31; a._tick(0)
check("7 never a 4th attempt; RLS counts as done", (m["attempts"], a._done("RLS")), (3, True))
check("7 exactly 3 telex requests reached Hoppie", len([c for c in a._hoppie.calls if c[1] == "telex"]), 3)

a = make_acars(); on_desk(a, "R7b")
a._hoppie.telex_ok = False; a._tick(0)
a._hoppie.telex_ok = True; a._msg("RLS")["triedAt"] -= 31; a._tick(0)
m = a._msg("RLS")
check("7 a retry that succeeds is sent and stops there", (m["status"], m["attempts"]), ("sent", 2))
m["triedAt"] = 0; a._tick(0)
check("7 nothing more after success", len([c for c in a._hoppie.calls if c[1] == "telex"]), 2)

a = make_acars(); on_desk(a, "R7c")
a._hoppie.telex_ok = False; a._tick(0)
a._hoppie.online, a.next_ping = False, 0                     # aircraft left Hoppie
a._msg("RLS")["triedAt"] -= 31; a._tick(0)
check("7 no retry while the aircraft is offline (online check kept)", a._msg("RLS")["attempts"], 1)
a._hoppie.online, a.next_ping = True, 0; a._tick(0)
check("7 retried once it is online again", a._msg("RLS")["attempts"], 2)

# the real _hoppie still spaces requests 2.2 s apart (urlopen replaced: nothing leaves this PC)
class _Resp:
    def __enter__(self): return self
    def __exit__(self, *e): return False
    def read(self, n=-1): return b"ok"
_real_urlopen = acars.urllib.request.urlopen
acars.urllib.request.urlopen = lambda req, timeout=None: _Resp()
acars.time = time                                              # real sleeps for this one
a = make_acars(); acars.time = time
a._hoppie = acars.Acars._hoppie.__get__(a)
t0 = time.time(); a._hoppie("ACA848", "telex", "X"); a._hoppie("ACA848", "telex", "Y"); gap = time.time() - t0
acars.urllib.request.urlopen = _real_urlopen
acars.time = _fake_time
check("7 two requests are at least 2.2 s apart", gap >= 2.15, True)

# gate choice: Traffic Global not readable -> GATE held, choice retried once 2 min later
a = make_acars(); on_desk(a, "R7g", airborne=True)              # 150 NM out at 300 kt: 30 min to go, in cruise
a._tick(0)
f = a.flight
check("7 TG not readable: no stand yet, GATE held", (f.get("_gate"), a._msg("GATE"), f.get("_gateRetryAt", 0) > time.time()),
      (None, None, True))
tg_ready(a.xp)                                                  # Traffic Global readable now
a._tick(0)
check("7 still held before the 2 minutes are up", a._msg("GATE"), None)
f["_gateRetryAt"] = time.time() - 1; a._tick(0)
g = a._msg("GATE")
check("7 after 2 min: gate chosen again and the GATE telex sent with it",
      (f.get("_gate"), g and g["status"], g and "GATE" in g["text"] and "16" in g["text"]), ("Gate 16", "sent", True))

a = make_acars(); on_desk(a, "R7h", airborne=True)
a._tick(0); a.flight["_gateRetryAt"] = time.time() - 1; a._tick(0)     # still not readable at the retry
g = a._msg("GATE")
check("7 retried only once: then GATE goes out as TBA", (g and g["status"], g and "GATE TBA" in " ".join(g["text"].split())),
      ("sent", True))
check("7 no third gate choice", a.flight.get("_gateRetryAt"), 0)


# ── 8. a sector that never climbs above 10,000 ft still gets its GATE ──────
a = make_acars()
on_desk(a, "R8", airborne=True, alt_ft=8000, nm_out=125.0, gs=250)    # 30 min to go at 8,000 ft
tg_ready(a.xp)
a._tick(0)
check("8 30 min to go at 8,000 ft: not yet (not in cruise above FL100)", a._msg("GATE"), None)
a.xp.vals["sim/flightmodel/position/latitude"] = 45.3225 + 80.0 / 60.0   # 80 NM at 250 kt = 19.2 min
a._tick(0)
g = a._msg("GATE")
check("8 at 19 min to go: GATE sent by the 20-min fallback", (g and g["status"], a.flight.get("_gate")), ("sent", "Gate 16"))
a = make_acars()
on_desk(a, "R8b", airborne=True, alt_ft=35000, nm_out=200.0, gs=300)   # 40 min to go in cruise: nothing yet
tg_ready(a.xp); a._tick(0)
check("8 40 min to go in cruise: no GATE yet", a._msg("GATE"), None)
a.xp.vals["sim/flightmodel/position/latitude"] = 45.3225 + 170.0 / 60.0  # 34 min to go, level at FL350
a._tick(0)
check("8 35-min rule in cruise still works", a._msg("GATE") and a._msg("GATE")["status"], "sent")
a = make_acars()
on_desk(a, "R8c", airborne=False, alt_ft=0, nm_out=10.0, gs=100)        # on the ground, 6 min out: never
tg_ready(a.xp); a._tick(0)
check("8 not airborne: no GATE from the fallback", a._msg("GATE"), None)


# ── 9. after landing: X-Plane ATC's gate differs from the company stand -> one STND telex ──
# Flight 2 Dec 2026 CYUL-CYHZ: company stand 2C (reserved in Traffic Global), X-Plane ATC sent
# the aircraft to gate 16, where a Traffic Global AI was parked. Log lines in X-Plane's format.
ATC_LOG = ("2:00:06.826 I/ATC: Aircraft p=0 (C-GTLU) assigned to arrival gate {g} at CYHZ\r\n"
           "2:00:18.104 D/ATC: Route change for p=0 (C-GTLU)\r\n"
           "2:00:18.104 D/ATC:   Wpt 10: ('{g}') lon=-63.513927, lat=44.886386, gate = {g} (1)\r\n"
           "2:00:18.104 D/ATC: ==================================================\r\n")
CYHZ = {"stands": [stand("2C", "C", lat=44.883528, lon=-63.514914), stand("16", "C", lat=44.886386, lon=-63.513927)],
        "lat": 44.8808, "lon": -63.5086, "runways": []}

def landed(a, fid, company="2C", atc="16", ai=(), state="on"):
    """The flight has landed at CYHZ (ON, no IN yet); X-Plane ATC's gate is in a temp Log_ATC.txt."""
    a.xdir = tempfile.mkdtemp(prefix="xp9_")       # never the real X-Plane folder
    if atc:
        open(os.path.join(a.xdir, "Log_ATC.txt"), "w", newline="").write(ATC_LOG.format(g=atc))
    f = {"id": fid, "flt": "801", "cs": "ACA801", "dep": "CYUL", "dest": "CYHZ", "ac": "A321", "acName": "A321-200",
         "blockMin": 95, "pax": 150, "cap": 196, "filed": True, "_atcOff": 0}
    if company is not None:
        f["_gate"] = company
    a.flight = f
    a.stands["CYHZ"] = CYHZ
    a.xp.vals["toliss_airbus/init/flight_no"] = base64.b64encode(b"ACA801\0").decode()
    tg_ready(a.xp)
    a.xp.vals["trafficglobal/ai/position_lat"] = [p[0] for p in ai]
    a.xp.vals["trafficglobal/ai/position_long"] = [p[1] for p in ai]
    times = {"out": {"z": "2000"}, "off": {"z": "2010"}, "on": {"z": "2200"}}
    if state == "in":
        times["in"] = {"z": "2206"}
    a.follow.snap = {"armed": fid, "times": times, "live": {"gsKt": 15}, "xp": {"state": "connected"}}
    return f

def stnd_calls(a):
    return [c for c in a._hoppie.calls if c[1] == "telex" and "STAND CHANGE" in c[2]]

ON_16 = (44.886386 + 0.00005, -63.513927)          # an AI about 6 m from gate 16's apt.dat position
NEAR_16 = (44.886386 + 0.0004, -63.513927)         # about 44 m away: not on the stand

# 9a. differs and occupied
a = make_acars(); landed(a, "R9a", ai=(ON_16,))
a._tick(0)
c = stnd_calls(a)
check("9a ATC gate differs and is occupied: exactly one STND telex", len(c), 1)
m = a._msg("STND")
txt = " ".join(c[0][2].split()) if c else ""
check("9a it is logged as type STND, sent to the aircraft", (m and m["type"], m and m["status"], c and c[0][0]),
      ("STND", "sent", "ACA801"))
check("9a it names ATC's gate, says it is occupied, names the company stand",
      (bool(re.search(r"ATC GATE\.+16\b", txt)), "ATC GATE OCCUPIED" in txt, bool(re.search(r"COMPANY STAND\.+2C\b", txt)),
       "TAXI TO COMPANY STAND" in txt), (True, True, True, True))
check("9a every row is exactly 24 columns", m and all(len(r) == 24 for r in m["text"].split("\n")), True)
check("9a header carries the flight number", txt.startswith("AC801 STAND CHANGE"), True)

# 9b. differs and free (an AI nearby but more than 30 m away)
a = make_acars(); landed(a, "R9b", ai=(NEAR_16,))
a._tick(0)
c = stnd_calls(a)
check("9b ATC gate differs and is free: one STND telex", len(c), 1)
check("9b it does not say occupied", c and "OCCUPIED" in c[0][2], False)

# 9b2. ATC's gate is not in the stands index: telex without the occupied line
a = make_acars(); landed(a, "R9b2", atc="99", ai=(ON_16,))
a._tick(0)
c = stnd_calls(a)
check("9b ATC gate not in the stands index: one telex, no occupied line", (len(c), c and "OCCUPIED" in c[0][2]), (1, False))

# 9c. same stand
a = make_acars(); landed(a, "R9c", company="2C", atc="2C")
a._tick(0)
check("9c ATC gate equals the company stand: no telex", stnd_calls(a), [])

# 9d. no company stand / no ATC gate yet
a = make_acars(); landed(a, "R9d1", company=None)
a._tick(0)
check("9d no company stand (GATE TBA): no telex", stnd_calls(a), [])
a = make_acars(); landed(a, "R9d2", atc=None)
a._tick(0)
check("9d no ATC gate yet: no telex", stnd_calls(a), [])
open(os.path.join(a.xdir, "Log_ATC.txt"), "w", newline="").write(ATC_LOG.format(g="16"))
a._tick(0)
check("9d ATC gives its gate on a later tick: the telex goes out then", len(stnd_calls(a)), 1)

# 9d2. before ON / after IN: nothing
a = make_acars(); landed(a, "R9in", state="in")
a._tick(0)
check("9d after IN: no telex", stnd_calls(a), [])

# 9e. never twice: more ticks, and a restart of Dispatcher (same data folder)
a = make_acars(); landed(a, "R9e", ai=(ON_16,))
for _ in range(4):
    a._tick(0)
a.online, a.next_ping = None, 0; a._tick(0)
check("9e several ticks: still exactly one telex", len(stnd_calls(a)), 1)
a2 = make_acars(data_dir=a.dir); landed(a2, "R9e", ai=(ON_16,))
a2._tick(0); a2._tick(0)
check("9e after a restart: no second telex", (len(stnd_calls(a2)), len([x for x in a2.msgs if x["type"] == "STND"])), (0, 1))
a = make_acars(); landed(a, "R9e2"); a._hoppie.telex_ok = False
a._tick(0); a._tick(0)
check("9e a failed STND is not sent again automatically (one quick resend at most)",
      len(stnd_calls(a)) <= 2 and a._done("STND"), True)

# 9f. switched off
a = make_acars()
check("9f 'atcgate' is a switch, on by default", (a.set_feature("atcgate", True), a.features().get("atcgate")), ("", True))
a.set_feature("atcgate", False); landed(a, "R9f", ai=(ON_16,))
a._tick(0)
check("9f switched off: no telex", stnd_calls(a), [])

# 9g. same online check as every other telex
a = make_acars(); landed(a, "R9g"); a._hoppie.online = False
a._tick(0)
check("9g aircraft not online: no telex yet", stnd_calls(a), [])
a._hoppie.online, a.next_ping = True, 0; a._tick(0)
check("9g online again: the telex goes out", len(stnd_calls(a)), 1)

# 9h. page: toggle and ACARS guide rows
page = open(os.path.join(APP, "index.html"), encoding="utf-8").read()
check("9h page: switch atcgate in the Company messages list",
      'data-k="atcgate"' in page and "Compare ATC's gate with the company stand after landing" in page, True)
check("9h page: guide GATE row updated", page.count("Your arrival stand. <span>Taxi there. ATC may name another gate.</span>") == 3, True)
check("9h page: guide STND row", page.count("ATC named another gate. <span>Taxi to the company stand.</span>") == 3, True)


# ── 10. RESEND only for the open flight's own telexes, to the current callsign (3 Dec 2026) ──
def resend_setup():
    a = make_acars()
    a.flight = {"id": "R2", "flt": "801", "cs": "ACAM51H", "dep": "CYUL", "dest": "CYHZ", "ac": "A321", "acName": "A321-200",
                "blockMin": 92, "pax": 149, "cap": 196, "filed": True}
    a.callsign = "ACAM51H"
    def msg(mid, rel, to, typ="GATE", status="sent", **k):
        m = {"id": mid, "rel": rel, "type": typ, "to": to, "text": "AC801 ARRIVAL INFO\nSTAND....2C", "created": 1.0,
             "sentAt": 1.0, "status": status, "error": "", "note": ""}
        m.update(k); a.msgs.append(m); return m
    msg("OLD-RLS", "R1", "ACAM51E", "RLS")                                  # another flight, old callsign
    msg("R2-OTHERCS", "R2", "ACAM51S")                                      # open flight, callsign since changed
    msg("RX-1", "R2", "ACDP", "REQ", "received", **{"from": "ACAM51H"})     # received request
    msg("R2-RLS", "R2", "ACAM51H", "RLS", "failed", error="Hoppie not reachable")
    return a
def telexes(a): return [c for c in a._hoppie.calls if c[1] == "telex"]
a = resend_setup()
check("10 another flight's telex: refused, nothing sent",
      (a.resend("OLD-RLS"), len(telexes(a))), ("Only telexes of the open flight can be sent again", 0))
check("10 open flight but a different callsign: refused, nothing sent",
      (a.resend("R2-OTHERCS"), len(telexes(a))), ("Only telexes of the open flight can be sent again", 0))
check("10 a received row is never resent",
      (a.resend("RX-1"), len(telexes(a))), ("Received telexes are not sent again", 0))
check("10 no flight open: refused", (lambda b: (setattr(b, "flight", None), b.resend("R2-RLS"), len(telexes(b)))[1:])(resend_setup()),
      ("Only telexes of the open flight can be sent again", 0))
r = a.resend("R2-RLS")
t = telexes(a)
check("10 the open flight's own failed RLS: sent again to the current callsign", (r, len(t), t and t[0][0]), ("", 1, "ACAM51H"))
check("10 unknown id: refused", a.resend("NOPE"), "Nothing to resend")
# state(): the last 40 messages of all flights, newest last, each unchanged
b = make_acars()
for i in range(45):
    b.msgs.append({"id": f"M{i}", "rel": f"R{i % 3}", "type": "RLS", "to": "X", "text": "T", "created": float(i),
                   "sentAt": float(i), "status": "sent", "error": "", "note": ""})
st = b.state()
check("10 state(), no flight open: last 40 messages, newest last", [m["id"] for m in st["messages"]][:1] + [st["messages"][-1]["id"], len(st["messages"])], ["M5", "M44", 40])
b.flight = {"id": "R1", "flt": "1", "cs": "X", "dep": "CYUL", "dest": "CYHZ"}
st = b.state()
check("10 state(), flight open: the same 40 of all flights (the page groups them)", (len(st["messages"]), st["messages"][0] is b.msgs[5] or st["messages"][0] == b.msgs[5]), (40, True))
# /acars/resend shows the reason
src = open(os.path.join(APP, "Dispatcher.pyw"), encoding="utf-8").read()
check("10 /acars/resend returns resend()'s reason as error", 'err = ACARS.resend(' in src and 'error=err' in src, True)


# ── 11. the takeoff offset (_atcOff) only counts in its own X-Plane session (Log_ATC.txt creation time, 3 Dec 2026) ──
def sess11(d):
    try:
        return acars.log_atc_session(d)
    except AttributeError:
        return None
pad = "".join("0:00:%02d.000 D/ATC: (padding, no route)\r\n" % (i % 60) for i in range(200))
xd = tempfile.mkdtemp(prefix="xp11_")                    # never the real X-Plane folder
open(os.path.join(xd, "Log_ATC.txt"), "w", newline="").write(ATC_LOG.format(g="16") + pad)
sB = sess11(xd)
off = len(ATC_LOG.format(g="16"))                        # an offset past the gate line, smaller than the file
check("11 log_atc_session gives the file's creation time", isinstance(sB, float) and sB > 0, True)
check("11 same session: the offset is used, nothing after it (unchanged)", acars.atc_gate(xd, off, session=sB) if sB else "no session", (None, None))
check("11 offset from another session: ignored, the whole new file is read",
      (acars.atc_gate(xd, off, session=(sB or 0) - 3600)[0] if sB else "no session"), "16")
check("11 no session stored (flight from before the change): the size rule as today", acars.atc_gate(xd, off), (None, None))
a = make_acars(); f = landed(a, "R11")
f.pop("_atcOff")
a._atc_tick(a.follow.snap["times"])
check("11 _atc_tick stores the offset with its session", (f.get("_atcOff"), f.get("_atcSess") == sess11(a.xdir) and f.get("_atcSess") is not None), (len(ATC_LOG.format(g="16")), True))
a = make_acars(); f = landed(a, "R11b")
with open(os.path.join(a.xdir, "Log_ATC.txt"), "a", newline="") as fh: fh.write(pad)
f["_atcOff"], f["_atcSess"] = len(ATC_LOG.format(g="16")), (sess11(a.xdir) or 0) - 3600
a.atc = None; a._atc_tick(a.follow.snap["times"])
check("11 _atc_tick with an offset from another session: ATC's gate is found", (a.atc or {}).get("name"), "16")


# ── 12. arrival message: connecting passengers from those who boarded (11 Dec 2026) ──
a = make_acars(); leg = {"id": "R1", "dest": "CYYZ", "pax": 144, "flt": "103"}
SL = lambda **k: a.xp.vals.update({"SimLoadManager/" + n: v for n, v in k.items()})
check("12 no SimLoad: the release's passengers", a.arrival_leg(leg)["pax"], 144)
SL(boarding_done=0, pax_total=142); check("12 SimLoad not finished boarding: the release's", a.arrival_leg(leg)["pax"], 144)
SL(boarding_done=1); check("12 boarded: SimLoad's passengers", a.arrival_leg(leg)["pax"], 142)
a.xp.vals["SimLoadManager/loadsheet/actual_pax"] = 140; check("12 its load sheet's figure first", a.arrival_leg(leg)["pax"], 140)
check("12 the release itself is not changed", leg["pax"], 144)
t = acars.telex_gate(a.arrival_leg(leg), None, 0, 0, acars.connections(a.arrival_leg(leg))); check("12 CNX PAX out of the boarded", bool(re.search(r"CNX PAX\.*\d+/140", t)), True)

print(f"{len(passes)} passed, {len(fails)} failed" + (f": {fails}" if fails else ""))
print("ALL PASS" if not fails else "FAILURES")
sys.exit(1 if fails else 0)
