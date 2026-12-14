"""After the audit against X-Plane's manuals (10 Dec 2026): when OUT OFF ON IN are logged, the A330's requests,
preset weather, navigation data, plugin install and remove, and the parts that differ on Linux.
No network, no X-Plane; files go to TEMP. Run:  python tests/t_xp12.py
"""
import importlib.machinery, importlib.util, os, shutil, subprocess, sys, tempfile, types
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__)); APP = os.path.dirname(HERE); sys.path.insert(0, APP)
passes, fails = [], []
def check(name, got, want=True):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + name + f": {got!r}"[:500] + ("" if ok else f"  (want {want!r})"))
    (passes if ok else fails).append(name)
TMP = tempfile.mkdtemp(prefix="acd_xp12_"); os.environ["LOCALAPPDATA"] = TMP
import acars, plat, xplink  # noqa: E402
def load():
    l = importlib.machinery.SourceFileLoader("dispatcher", os.path.join(APP, "Dispatcher.pyw"))
    m = importlib.util.module_from_spec(importlib.util.spec_from_loader("dispatcher", l)); l.exec_module(m); return m
app = load(); app.log = lambda m: None

# ── OUT OFF ON IN ──
class Fl:
    """A flight second by second."""
    def __init__(self, **times):
        f = self.f = app.Follower.__new__(app.Follower)
        f.times, f.skip_gate, f.cand, f.brake, f.last_ft, f.flown, f.live, f.armed = dict(times), False, None, None, None, True, {}, {"id": "r"}
        self.v = {"pb": 1, "gs": 0.0, "gnd": 1, "bcn": 0, "zt": 43200.0, "zd": 343, "ft": 100.0, "eng": [0] * 16, "replay": 0, "crash": 0, "paused": 0}
        self.wall = 1.7e9
    def go(self, n, **kw):
        self.v.update(kw)
        for _ in range(n):
            self.v["zt"] += 1; self.v["ft"] += 1; self.wall += 1; self.f.step(dict(self.v), self.wall)
        return self
    def z(self): return {k: round(v["zt"]) - 43200 for k, v in self.f.times.items() if "zt" in v}
L = {"out": {"z": "x", "sim": 0}, "off": {"z": "x", "sim": 0}, "on": {"z": "x", "sim": 0}}
E1 = [1, 1] + [0] * 14
a = Fl().go(60).go(60, pb=0, bcn=1, eng=E1).go(60, gs=8.0).go(600, gnd=0, gs=200.0).go(30, gnd=1, gs=60.0).go(100, gs=8.0).go(1, gs=0.0, pb=1)
t_brake = a.v["zt"] - 43200
check("1 a normal flight: OUT OFF ON", sorted(a.f.times), ["off", "on", "out"])
a.go(90); check("1 at the stand, brake set, engines running: waits and says so", ("in" in a.f.times, a.f.live["waitEng"]), (False, True))
a.go(10, eng=[0] * 16); check("1 engines off: IN is the minute the brake was set", a.z()["in"], t_brake)
b = Fl(**L).go(1, gs=0.0, pb=1, bcn=1, eng=E1).go(120).go(30, pb=0, gs=6.0); check("1 holding on a taxiway with the brake set: no IN", ("in" in b.f.times, b.f.live["waitEng"]), (False, False))
b.go(1, pb=1, gs=0.0); t = b.v["zt"] - 43200; b.go(20, bcn=0); check("1 then the stand: beacon off closes, with the later brake time", b.z()["in"], t)
c = Fl(**L).go(1, pb=1, bcn=1, eng=E1); t = c.v["zt"] - 43200; c.go(650); check("1 ten minutes parked with engines and beacon on: IN after all", c.z().get("in"), t)
d = Fl(**L).go(20, pb=1, bcn=1, eng=None); check("1 an aircraft without engine data: the brake alone, as before", "in" in d.f.times)
app.feature = lambda k: k != "inEngines"; e = Fl(**L).go(20, pb=1, bcn=1, eng=E1); check("1 switch off: the brake alone, as before", "in" in e.f.times); app.feature = lambda k: True
air = {"out": L["out"], "off": L["off"]}
g = Fl(**air).go(20, gnd=0, gs=200.0).go(60, gnd=1, gs=60.0, replay=1); check("1 a replay of a landing: no ON", "on" in g.f.times, False)
g = Fl(**air).go(20, gnd=0, gs=200.0).go(60, gnd=1, gs=0.0, crash=1); check("1 a crash: no ON", "on" in g.f.times, False)
g = Fl(**air).go(20, gnd=0, gs=200.0).go(60, gnd=1, gs=0.0, ft=0.0); check("1 flight reset onto a runway: no ON", "on" in g.f.times, False)
g.go(20, gnd=0, gs=70.0).go(20, gnd=1, gs=60.0); check("1 ... flown again and landed: ON", "on" in g.f.times)
check("1 live map: Zulu day with Zulu time", (app.LIVE_REFS["zsec"], app.LIVE_REFS["doy"]), ("sim/time/zulu_time_sec", "sim/time/zulu_date_days"))

# ── the A330's request, preset weather ──
fn = next(v for k, v in vars(acars).items() if callable(v) and "X-Plane's A330" in (v.__doc__ or ""))
R = "REQUEST PREDEP CLEARANCE ACA870 A333 TO LFPG AT CYUL STAND %s ATIS%s"
check("2 requests: ToLiss, A330 without an ATIS letter, with free text", [fn(R % ("WX", " A")), fn(R % ("GATE", "")), fn(R % ("DLY25", " B PLEASE")), fn((R % ("NEXT", "")).replace(" ATIS", ""))],
      [("ACA870", "WX"), ("ACA870", "GATE"), ("ACA870", "DLY25"), ("ACA870", "NEXT")])
x = acars.Acars.__new__(acars.Acars); x.features = lambda: {"wxReal": True}
r = []
for s in (0, 1, 2, 3, None): x.xp = types.SimpleNamespace(read_named=lambda n, s=s: s); r.append(x.real_weather())
check("2 real weather: preset no, real yes, control pad no, plugin yes, unknown yes", r, [False, True, False, True, True])

# ── X-Plane folder: navigation data, version, plugin ──
XP = os.path.join(TMP, "X-Plane 12")
for q in ("Custom Data", "Resources/default data", "Resources/plugins"): os.makedirs(os.path.join(XP, q))
open(os.path.join(XP, xplink.plat.XP_EXE), "w").close()   # X-Plane.exe, or X-Plane-x86_64 on Linux
open(os.path.join(XP, "Resources/default data/earth_fix.dat"), "w").write("I\n1200 Version - data cycle 2406, build 1\n")
check("3 default navigation data", xplink.airac(XP), {"cycle": "2406", "custom": False})
open(os.path.join(XP, "Custom Data/earth_fix.dat"), "w").write("I\n1200 Version - data cycle 2612, build 1\n"); check("3 Custom Data wins", xplink.airac(XP), {"cycle": "2612", "custom": True})
open(os.path.join(XP, "Log.txt"), "w").write("Log.txt for X-Plane 12.4.5-b1-f70b90df (build 124507 Intel 64-bit)\n"); check("3 version from Log.txt", xplink.log_version(XP), "12.4.5")
SRC, DATA = os.path.join(TMP, "src"), os.path.join(TMP, "data")
def build(t):
    for d in ("win_x64", "lin_x64"): os.makedirs(os.path.join(SRC, d), exist_ok=True); open(os.path.join(SRC, d, "Dispatcher.xpl"), "w").write(t + d)
check("3 plugin not built", (xplink.plugin_state(XP, SRC), xplink.plugin_install(XP, SRC, DATA)), ("none", "The plugin is not built"))
build("1"); check("3 not installed, installed, again: nothing to do", (xplink.plugin_state(XP, SRC), xplink.plugin_install(XP, SRC, DATA), xplink.plugin_state(XP, SRC), xplink.plugin_install(XP, SRC, DATA), os.path.exists(os.path.join(DATA, "plugin_backup"))), ("absent", "", "ok", "", False))
build("2"); check("3 update: the old one is kept", (xplink.plugin_state(XP, SRC), xplink.plugin_install(XP, SRC, DATA), xplink.plugin_state(XP, SRC), len(os.listdir(os.path.join(DATA, "plugin_backup")))), ("old", "", "ok", 1))
check("3 removed, kept: only the newest copy, never a pile", (xplink.plugin_remove(XP, DATA), xplink.plugin_state(XP, SRC), len(os.listdir(os.path.join(DATA, "plugin_backup")))), ("", "absent", 1))
check("3 not an X-Plane folder", xplink.plugin_install(TMP, SRC, DATA), "X-Plane folder not found")
real = [os.path.isfile(os.path.join(APP, "plugin", "Dispatcher", *q)) for q in xplink.PLUGIN_FILES]; check("3 both systems are built", real, [True, True])

# ── Linux ──
check("4 data folder", [plat.data_dir("/h", False, e).replace("\\", "/") for e in ({"HOME": "/home/u"}, {"HOME": "/home/u", "XDG_DATA_HOME": "/d"}, {"HOME": "/home/u", "XDG_DATA_HOME": "rel"})],
      ["/home/u/.local/share/Dispatcher", "/d/Dispatcher", "/home/u/.local/share/Dispatcher"])
check("4 X-Plane's install list", plat.install_list(False, {"HOME": "/home/u"}).replace("\\", "/"), "/home/u/.x-plane/x-plane_install_12.txt")
pr = os.path.join(TMP, "proc")
for pid, n in (("10", "bash"), ("22", "X-Plane-x86_64"), ("self", "x")): os.makedirs(os.path.join(pr, pid)); open(os.path.join(pr, pid, "comm"), "w", newline="").write(n + "\n")
check("4 process list", (plat.proc_running_linux("X-Plane-x86_64", pr), plat.proc_running_linux("X-Plane.exe", pr), plat.proc_running_linux("a-very-long-program-name", pr)), (True, False, False))
kept = {}
def run(cmd, input=None, **k): kept.setdefault("cmds", []).append(cmd); kept["v"] = input if input else kept.get("v"); return types.SimpleNamespace(returncode=0, stdout=kept["v"])
b1 = plat.linux_protect(b"TESTCODE", run, lambda n: "/usr/bin/" + n); check("4 keyring: the code is not in the file nor on a command line", (b1, plat.linux_unprotect(b1, run), any("TESTCODE" in x for q in kept["cmds"] for x in q)), (b"keyring:", b"TESTCODE", False))
b2 = plat.linux_protect(b"TESTCODE", run, lambda n: None); check("4 no keyring: private file", (b2, plat.linux_unprotect(b2)), (b"file:TESTCODE", b"TESTCODE"))
w = plat.write_launch(os.path.join(TMP, "lw"), "/usr/bin/python3", "/home/u/AC dispatch/Dispatcher.pyw", 8797)
check("4 plugin.ini", (w, open(os.path.join(TMP, "lw", "plugin.ini")).read()), ("", "exe=/usr/bin/python3\nscript=/home/u/AC dispatch/Dispatcher.pyw\nport=8797\n"))
code = r'''
import sys, os, builtins
sys.platform = "linux"; sys.dont_write_bytecode = True
real = builtins.__import__
def imp(n, *a, **k):
    if n.split(".")[0] in ("ctypes", "winreg", "msvcrt") and "Dispatcher" in str((a[0] or {}).get("__file__", "")) + str((a[0] or {}).get("__name__", "")): raise ImportError("Windows only: " + n)
    return real(n, *a, **k)
builtins.__import__ = imp
sys.path.insert(0, sys.argv[1])
import importlib.machinery, importlib.util
l = importlib.machinery.SourceFileLoader("Dispatcher_linux", sys.argv[1] + "/Dispatcher.pyw")
m = importlib.util.module_from_spec(importlib.util.spec_from_loader("Dispatcher_linux", l)); l.exec_module(m)
assert not hasattr(m, "user32") and not hasattr(m, "ctypes") and not hasattr(m.acars, "crypt32")
import http.server, threading, urllib.request, json
m.APP_WIN = None
s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), m.Handler); threading.Thread(target=s.serve_forever, daemon=True).start()
m.XP_PORT = 9; m.SETTINGS.v["port"] = 9; m.URL = "http://127.0.0.1:%d/" % s.server_address[1]
j = json.loads(urllib.request.urlopen(m.URL + "xp/settings").read())
print(m.DATA_DIR.replace("\\", "/"), m.find_browser(), m.find_app_windows(), m.webview2_runtime(), m.process_running(), j["linux"], m.focus_existing(), m.plat.XP_EXE)
'''
p = subprocess.run([sys.executable, "-c", code, APP], capture_output=True, text=True, env=dict(os.environ, HOME="/home/u", XDG_DATA_HOME=""), timeout=60)
check("4 the whole program loads and serves with the Linux branches", (p.stdout.strip(), p.stderr[-600:]), ("/home/u/.local/share/Dispatcher None [] None False True False X-Plane-x86_64", ""))
shutil.rmtree(TMP, ignore_errors=True)
print(f"{len(passes)} passed, {len(fails)} failed" + (f": {fails}" if fails else "")); print("ALL PASS" if not fails else "FAILURES"); sys.exit(1 if fails else 0)
