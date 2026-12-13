"""The X-Plane plugin (plugin/Dispatcher/win_x64/Dispatcher.xpl), run for real inside a stand-in for X-Plane
(tests/xplm_host) and connected to the real server code on a test port. Windows and Linux; X-Plane is not needed.
Build first: plugin/build (both systems) and the stand-in (tests/xplm_host: build.ps1 on Windows; on Linux
g++ -shared -fPIC ... fake_xplm.cpp -o libXPLM_64.so, path in ACD_HOST_DLL). Files go to TEMP only.
Run:  python tests/t_plugin.py
"""
import base64, ctypes as C, http.client, http.server, importlib.machinery, importlib.util, json, math, os, shutil, socket, sys, tempfile, threading, time
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__)); APP = os.path.dirname(HERE); sys.path.insert(0, APP)
WIN = sys.platform == "win32"
HOST = os.environ.get("ACD_HOST_DLL", "")
XPL = os.path.join(APP, "plugin", "Dispatcher", "win_x64" if WIN else "lin_x64", "Dispatcher.xpl")
SEP, EXE, OS = ("\\", "X-Plane.exe", "win") if WIN else ("/", "X-Plane-x86_64", "linux")
if not os.path.exists(HOST) or not os.path.exists(XPL):
    print("SKIP: build the plugin and tests/xplm_host first"); sys.exit(0)
passes, fails = [], []
def check(name, got, want=True):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + name + f": {got!r}"[:600] + ("" if ok else f"  (want {want!r})"))
    (passes if ok else fails).append(name)

TMP = tempfile.mkdtemp(prefix="acd_plugin_")
XP = os.path.join(TMP, "X-Pläne 12"); os.makedirs(os.path.join(XP, "Output", "FMS plans")); open(os.path.join(XP, EXE), "w").close()
os.environ["LOCALAPPDATA"] = TMP; os.environ["XDG_DATA_HOME"] = TMP
import pluglink, xplink, plat  # noqa: E402
loader = importlib.machinery.SourceFileLoader("dispatcher", os.path.join(APP, "Dispatcher.pyw"))
spec = importlib.util.spec_from_loader("dispatcher", loader); app = importlib.util.module_from_spec(spec); loader.exec_module(app)
check("0 the app's data is in TEMP", app.DATA_DIR.startswith(TMP))
app.XP_PORT = 9; app.SETTINGS.builtin = XP; app.SETTINGS.v = dict(xplink.defaults(), port=9)
app.process_running = lambda n=None: True
app.apply_settings()
LINK = app.LINK; asks = []
LINK.on_ask = asks.append; LINK.on_plan = app.plugin_plan
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler); PORT = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()

q = socket.socket(); q.bind(("127.0.0.1", 0)); CLOSED = q.getsockname()[1]      # bound, not listening: refuses; never the real 8797
plat.write_launch(app.DATA_DIR, sys.executable, os.path.join(TMP, "start me.py"), CLOSED)
# ── the host ──
H = C.CDLL(HOST, mode=C.RTLD_GLOBAL) if not WIN else C.CDLL(HOST)
H.h_frame.argtypes = [C.c_float]; H.h_frame.restype = C.c_float
H.h_num.argtypes = [C.c_char_p, C.c_int, C.c_double]
for n in ("h_log", "h_draw", "h_plan"): getattr(H, n).restype = C.c_char_p
I, F, D = 1, 2, 4
def num(n, v, t=F): H.h_num(n.encode(), t, v)
def raw(n, b, wr=0): H.h_bytes(n.encode(), b, len(b), wr)
def ints(n, v): H.h_ints(n.encode(), (C.c_int * len(v))(*v), len(v))
def floats(n, v): H.h_floats(n.encode(), (C.c_float * len(v))(*v), len(v))
H.h_begin((XP + SEP).encode("utf-8"))
P = "sim/flightmodel/position/"
for n, v, t in ((P + "latitude", 45.470600123, D), (P + "longitude", -73.740800456, D), (P + "true_psi", 237.5, F), (P + "groundspeed", 0, F),
                (P + "elevation", 36, D), (P + "y_agl", 0, F), (P + "local_vy", 0, F), (P + "indicated_airspeed", 0, F), (P + "theta", 4, F), (P + "phi", -0.5, F),
                ("sim/flightmodel/failures/onground_any", 1, I), ("sim/flightmodel2/misc/gforce_normal", 1, F), ("sim/time/total_flight_time_sec", 0, F),
                ("sim/time/paused", 0, I), ("sim/time/is_in_replay", 0, I), ("sim/time/zulu_time_sec", 43200, F), ("sim/time/zulu_date_days", 343, I),
                ("sim/time/local_date_days", 343, I), ("sim/flightmodel2/misc/has_crashed", 0, I), ("sim/weather/region/weather_source", 1, I)): num(n, v, t)
for k, n in app.REFS.items():
    if n.encode() and k in ("pb", "bcn"): num(n, 1 if k == "pb" else 0)
ints("sim/flightmodel2/engines/engine_is_burning_fuel", [0] * 16)
raw("sim/aircraft/view/acf_ICAO", b"A333" + bytes(36)); raw("sim/aircraft/view/acf_tailnum", b"C-GHKR" + bytes(34))
raw("trafficglobal/user_parking", bytes(16), 1)
raw("sim/fake/nan", b"x")
num("sim/fake/nan", math.nan)

X = C.CDLL(XPL)
bufs = [C.create_string_buffer(256) for _ in range(3)]
check("1 XPluginStart", (X.XPluginStart(*bufs), bufs[0].value, bufs[1].value), (1, b"Dispatcher", b"dispatcher.link"))
check("1 XPluginEnable", X.XPluginEnable(), 1)
T = [0.0]
def frames(s=0.3, dt=0.02, until=None):
    end = time.time() + s; worst = 0
    while time.time() < end:
        a = time.perf_counter(); H.h_frame(dt); worst = max(worst, time.perf_counter() - a)
        if until and until(): return True
        time.sleep(0.002)
    return worst if until is None else False
def bg(fn):           # the app asks from its own threads while X-Plane's frames go on here
    out = []; t = threading.Thread(target=lambda: out.append(fn())); t.start()
    while t.is_alive(): H.h_frame(0.02); time.sleep(0.002)
    return out[0]

# ── 2. the link ──
H.h_cmd(b"dispatcher/window")
frames(0.3)
if b"not running" not in H.h_draw(): print(H.h_draw())
check("2 without the app: says so in its window", b"Dispatcher is not running" in H.h_draw())
plat.write_launch(app.DATA_DIR, sys.executable, os.path.join(TMP, "start me.py"), PORT)
check("2 plugin finds the app by itself", frames(8, until=lambda: LINK.out is not None and LINK.hello.get("ver")))
check("2 hello", (LINK.hello["ver"], LINK.hello["os"]), ("3.0.0", OS))
check("2 the menu is no flight: the app is told", bg(lambda: (LINK.read(P + "latitude"), LINK.flight)), (45.470600123, False))
check("2 ... so no sample and no live position", bg(lambda: (app.FOLLOW.xp.sample(), app.FOLLOW.xp.state, app.xp_live()["state"])), (None, "no_flight", "no_flight"))
X.XPluginReceiveMessage.argtypes = [C.c_int, C.c_int, C.c_void_p]
X.XPluginReceiveMessage(0, 102, 3); frames(0.3)
check("2 an AI aircraft loading is not a flight", LINK.flight, False)
X.XPluginReceiveMessage(0, 102, None); frames(0.3)
check("2 the user's aircraft is", LINK.flight, True)

# ── 3. values ──
check("3 every digit of a double arrives", bg(lambda: LINK.read(P + "longitude")), -73.740800456)
check("3 int array", bg(lambda: LINK.read("sim/flightmodel2/engines/engine_is_burning_fuel")), [0] * 16)
check("3 bytes as base64, like the web API", bg(lambda: base64.b64decode(LINK.read("sim/aircraft/view/acf_ICAO"))[:4]), b"A333")
check("3 not a number becomes null", bg(lambda: LINK.read("sim/fake/nan")), None)
check("3 an unknown dataref is None, not 'ask elsewhere'", bg(lambda: LINK.read("sim/no/such")), None)
floats("sim/late/array", [1.5, 2.5])
X.XPluginReceiveMessage(0, 114, None); frames(1.5)
num("sim/no/such", 7, I); X.XPluginReceiveMessage(0, 114, None); frames(0.3)
check("3 a dataref published later appears", LINK.vals.get("sim/no/such"), 7)
H.h_gone(b"sim/no/such"); frames(1.6)
check("3 its plugin unloads: gone again", bg(lambda: LINK.read("sim/no/such")), None)
v = bg(lambda: app.FOLLOW.xp.sample()); check("3 the flight following sample", (app.FOLLOW.xp.state, v["gnd"], v["replay"], v["eng"][:2], v["missing"]), ("connected", 1, 0, [0, 0], sorted(n for k, n in app.REFS.items() if k in ("board", "slmPax", "pb_old") and n not in LINK.vals)))
lv = bg(app.xp_live); check("3 live map position and Zulu day", (lv["ok"], round(lv["lat"], 4), lv["doy"], lv["zsec"]), (True, 45.4706, 343, 43200.0))
n0 = H.h_stat(0); [H.h_frame(0.02) for _ in range(500)]; check("3 500 frames: only the missing datarefs are looked up again, every 10 s", H.h_stat(0) - n0 <= 2 * len(LINK.miss))
num(P + "latitude", 45.5, D); frames(0.25); check("3 a change arrives within a quarter second", LINK.vals[P + "latitude"], 45.5)

# ── 4. writing ──
check("4 the stand reservation is written", (bg(lambda: LINK.write("trafficglobal/user_parking", base64.b64encode(b"Gate 5\0").decode()))), True)
out = C.create_string_buffer(64); H.h_get(b"trafficglobal/user_parking", out, 64); check("4 ... with the right text", out.value, b"Gate 5")
raw("sim/aircraft/view/acf_descrip", b"abc", 1)
check("4 a sim/ dataref is refused by the plugin", bg(lambda: LINK.write("sim/aircraft/view/acf_descrip", base64.b64encode(b"XX").decode())), False)
H.h_get(b"sim/aircraft/view/acf_descrip", out, 64); check("4 ... and unchanged", out.raw[:3], b"abc")

# ── 5. the window ──
LINK.show({"flt": "AC870  ACA870  CYUL - LFPG", "times": "11:42\t--:--\t--:--\t--:--", "note": "Taxiing out.", "gate": "Stand Gate 55", "ask": "1", "plan": "",
           "msg": "\n".join(f"LINE {i:02d} \\ \"q\"" for i in range(20)), "msgt": "WX 1150Z"})
frames(0.2); d = H.h_draw().decode()
check("5 flight, times, message", all(x in d for x in ("AC870  ACA870  CYUL - LFPG", "OUT 11:42", "OFF --:--", "Taxiing out.", "Stand Gate 55", "WX 1150Z", 'LINE 00 \\ "q"', "1 to 12 of 20")))
check("5 text stays inside the window", max(int(l.split(" ")[1]) for l in d.splitlines()) < H.h_stat(7) and min(int(l.split(" ")[1]) for l in d.splitlines()) > H.h_stat(9))
ys = sorted(int(l.split(" ")[1]) for l in d.splitlines() if "LINE" in l); by = H.h_stat(9) + 60
check("5 the last message line is above the buttons", ys[0] > by)
H.h_wheel(-5); check("5 wheel scrolls", "LINE 05" in H.h_draw().decode() and "LINE 04" not in H.h_draw().decode())
def press(label):
    for l in H.h_draw().decode().splitlines():
        x, y, t = l.split(" ", 2)
        if t == label: return H.h_click(int(x) + 3, int(y) + 3)
    raise AssertionError("no button " + label)
press("Weather"); press("Stand"); press("+"); press("Delay 25 min"); frames(0.4)
check("5 the buttons ask", asks, ["WX", "GATE", "DLY25"])
asks.clear(); H.h_cmd(b"dispatcher/ask_next"); frames(0.3); check("5 the commands ask", asks, ["NEXT"])
LINK.show({"ask": "0"}); frames(0.2); asks.clear(); press("Weather"); frames(0.2); check("5 no flight: the buttons are off", asks, [])
X.XPluginReceiveMessage(0, 109, None); check("5 VR: the window moves there", H.h_stat(3), 5); X.XPluginReceiveMessage(0, 110, None); check("5 and back", H.h_stat(3), 0)

# ── 6. the plan ──
plan = "I\n1100 Version\nCYCLE 2612\nADEP CYUL\nADES LFPG\nNUMENR 2\n"
open(os.path.join(XP, "Output", "FMS plans", "CYULLFPG01.fms"), "w", newline="").write(plan)
class A:                                      # what plugin_plan reads of the ACARS engine
    flight = {"id": "r1", "ac": "A333", "dep": "CYUL", "dest": "LFPG", "flt": "870", "cs": "ACA870"}
    def features(self): return {}
    def state(self): return {"messages": []}
    def desk_request(self, c): return ""
app.ACARS = A(); view = app.plugin_view(); LINK.show(view); frames(0.2)
check("6 the A330 gets the plan button", view["plan"], "CYULLFPG01.fms")
H.h_set(9, 1, b""); press("Load flight plan into FMS"); frames(0.8)
check("6 the plan is given to the FMS whole", H.h_plan().decode(), plan); check("6 and said", b"CYULLFPG01 sent to the FMS: 9 entries" in H.h_draw())
num("sim/flightmodel/failures/onground_any", 0, I); press("Load flight plan into FMS"); frames(0.8); check("6 not in the air", b"on the ground only" in H.h_draw()); num("sim/flightmodel/failures/onground_any", 1, I)
H.h_set(9, 0, b""); press("Load flight plan into FMS"); frames(0.8); check("6 older X-Plane: says what to do", b"CO RTE CYULLFPG01" in H.h_draw())
check("6 an A321 does not get it", (A.flight.update(ac="A321"), app.plugin_view()["plan"])[1], "")

# ── 6b. datarefs for other plugins ──
check("6b the plugin publishes its datarefs (10 flight/message, connected, inbox)", H.h_own_count(), 12)
A.flight.update(ac="A333", _gate="GATE 52"); view = app.plugin_view(); LINK.show(view); frames(0.3)
def own(n): b = C.create_string_buffer(256); k = H.h_own_bytes(n.encode(), b, 256); return b.raw[:k].decode() if k >= 0 else None
check("6b flight datarefs", [own("dispatcher/flight/" + k) for k in ("number", "callsign", "origin", "destination", "aircraft", "stand")],
      ["AC870", "ACA870", "CYUL", "LFPG", "A333", "GATE 52"])
check("6b connected", H.h_own_int(b"dispatcher/connected"), 1)
got = []; LINK.on_inbox = got.append
H.h_own_write(b"dispatcher/inbox", b"RAMP: STAND 52 READY"); H.h_own_write(b"dispatcher/inbox", b"again too soon"); frames(0.5); time.sleep(0.2)
check("6b another plugin's message arrives", got[:1], ["RAMP: STAND 52 READY"])
check("6b ... at most one a second", got, ["RAMP: STAND 52 READY"])
check("6b read-only datarefs refuse a write", H.h_own_write(b"dispatcher/flight/stand", b"X"), 0)

# ── 7. landings ──
TD = os.path.join(XP, "Output", "acd_touchdowns.jsonl")
def rows(): return [json.loads(l) for l in open(TD, encoding="utf-8")] if os.path.exists(TD) else []
def fly(fpm, fps=40, bounce=False, around=False, slope=0.0):
    """60 m down to the ground at a steady rate, then 10 s on it. slope: the ground rises, m/s."""
    vy = fpm / 196.850394; agl = 20.0; t = T[0]; g = "sim/flightmodel/failures/onground_any"; num(g, 0, I)
    while agl > 0:
        t += 1 / fps; agl += (vy - slope) / fps; num("sim/time/total_flight_time_sec", t); num(P + "y_agl", max(agl, 0)); num(P + "local_vy", vy)
        if agl <= 0: num(g, 1, I); num("sim/flightmodel2/misc/gforce_normal", 1.43)
        H.h_frame(1 / fps)
    for i in range(int(10 * fps)):
        t += 1 / fps; s = i / fps; up = bounce and 0.5 < s < 1.3; h = (s - 1) * 20 if around and s > 1 else 0.5 if up else 0
        num(g, 0 if up or h > 0 else 1, I); num(P + "y_agl", h); num("sim/time/total_flight_time_sec", t); num("sim/flightmodel2/misc/gforce_normal", 1.1); H.h_frame(1 / fps)
    T[0] = t
num(P + "groundspeed", 70); num(P + "indicated_airspeed", 135)
fly(-180); r = rows()
check("7 180 ft/min", (len(r), abs(r[0]["fpm"] + 180) <= 2, r[0]["method"], r[0]["bounces"], r[0]["goAround"], r[0]["icao"], r[0]["tail"], r[0]["g"]), (1, True, "agl", 0, False, "A333", "C-GHKR", 1.43))
check("7 the app reads it", (app.touchdown_for(r[0]["wall"] + 3) or {}).get("fpm"), r[0]["fpm"])
fly(-300, fps=12); check("7 at 12 frames a second", abs(rows()[-1]["fpm"] + 300) <= 4)
fly(-120, bounce=True); check("7 bounce counted", rows()[-1]["bounces"], 1)
fly(-200, slope=0.5); check("7 rate is against the rising runway", abs(rows()[-1]["fpm"] + 298) <= 4, True)
fly(-150, around=True); check("7 go-around marked", rows()[-1]["goAround"], True)
n = len(rows()); num("sim/time/is_in_replay", 1, I); fly(-400); check("7 a replay is not a landing", len(rows()), n); num("sim/time/is_in_replay", 0, I)
T[0] = 0; num("sim/time/total_flight_time_sec", 0); num(P + "y_agl", 0); num("sim/flightmodel/failures/onground_any", 1, I); H.h_frame(0.02); frames(0.1)
check("7 reset onto a runway is not a landing", len(rows()), n)
lua = os.path.join(XP, "Resources", "plugins", "FlyWithLua", "Scripts"); os.makedirs(lua); open(os.path.join(lua, "ACD_touchdown.lua"), "w").close()
H.h_set(9, 1, b"FlyWithLua NG+"); fly(-200); check("7 with the FlyWithLua script running: not written twice", len(rows()), n)
open(os.path.join(lua, "ACD_touchdown.lua"), "w").write("-- x\nlocal ENABLED      = false -- off\n"); fly(-200); check("7 the script switched off inside: the plugin writes", len(rows()), n + 1); n += 1
H.h_set(9, 1, b""); fly(-200); check("7 script there but FlyWithLua gone: written", len(rows()), n + 1)

# ── 8. trouble ──
worst = frames(0.5); check("8 no frame waits for the network", worst < 0.05, True)
for s in (b"GET /plugin/link HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n\r\n" % PORT, f"GET /plugin/link HTTP/1.1\r\nHost: 127.0.0.1:{PORT}\r\nOrigin: http://evil\r\nUpgrade: {pluglink.PROTO}\r\n\r\n".encode()):
    c = socket.create_connection(("127.0.0.1", PORT)); c.sendall(s); check("8 a web page cannot take the link", b" 400 " in c.recv(200).split(b"\r\n")[0]); c.close()
g0 = LINK.gen; LINK.out.__self__.shutdown(socket.SHUT_RDWR) if hasattr(LINK.out, "__self__") else None
frames(8, until=lambda: LINK.gen > g0 and LINK.fresh()); frames(0.6)
check("8 connection lost: it comes back, with the values", (LINK.gen > g0, LINK.vals.get(P + "latitude"), LINK.flight), (True, 45.5, True))
check("8 ... and the window is filled again", b"CYUL - LFPG" in H.h_draw())
time.sleep(3.2); check("8 X-Plane loading (no frames): unknown, so the web API is asked", LINK.read(P + "latitude") is pluglink.UNKNOWN); frames(0.3)
check("8 frames again: fresh again", LINK.fresh())
open(os.path.join(TMP, "start me.py"), "w").write(f"open(r'{os.path.join(TMP, 'started.txt')}','w').write('yes')")
H.h_cmd(b"dispatcher/open"); frames(4, until=lambda: os.path.exists(os.path.join(TMP, "started.txt"))); check("8 'Open Dispatcher' starts it", os.path.exists(os.path.join(TMP, "started.txt")))
a = time.time(); X.XPluginDisable(); check("8 switched off: thread ends quickly", time.time() - a < 1); check("8 ... no flight loop left", H.h_stat(5), 0)
time.sleep(0.3); check("8 ... the app knows", LINK.fresh(), False)
num("sim/time/total_flight_time_sec", 500); X.XPluginEnable(); frames(8, until=lambda: LINK.fresh()); frames(0.2); check("8 switched on in mid-flight: the flight is known", (LINK.fresh(), LINK.flight), (True, True))
app.feature = lambda k: k != "plugin"; LINK.enabled = lambda: False
X.XPluginDisable(); X.XPluginEnable(); frames(1.5); check("8 the switch in Settings: refused, and said in X-Plane", b"switched off in Dispatcher's settings" in (H.h_cmd(b"dispatcher/window") and H.h_draw()))
srv.shutdown(); srv.server_close()
X.XPluginDisable(); X.XPluginStop()
check("8 stopped: nothing left behind in X-Plane", H.h_stat(4), 0); check("8 X-Plane was only ever called from its own thread", H.h_stat(1), 0)
print(f"{len(passes)} passed, {len(fails)} failed" + (f": {fails}" if fails else "")); print("ALL PASS" if not fails else "FAILURES")
sys.stdout.flush(); shutil.rmtree(TMP, ignore_errors=True); os._exit(1 if fails else 0)
