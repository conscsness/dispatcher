"""The Set up window's data (/setup) and ATC's taxi route for the airport-map plugin (oans.py). Temporary folders only.
Run:  python tests/t_setup.py
"""
import hashlib, importlib.machinery, importlib.util, os, shutil, sys, tempfile
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__)); APP = os.path.dirname(HERE); sys.path.insert(0, APP)
TMP = tempfile.mkdtemp(prefix="dsp_setup_")
os.environ["LOCALAPPDATA"] = TMP; os.environ["XDG_DATA_HOME"] = TMP; os.environ["HOME"] = TMP
passes, fails = [], []
def check(name, got, want=True):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + name + f": {got!r}"[:300] + ("" if ok else f"  (want {want!r})"))
    (passes if ok else fails).append(name)
import oans  # noqa: E402

# ── 1. the map file: a stand-in with the original's line count cannot be patched; only the exact file is ──
block, call = oans.addition()
check("1 the addition has the block and one call line", (block.startswith(b"-- "), b"ACD_ROUTE = {" in block, call.strip().startswith(b"pcall(ACD_ROUTE.draw")), (True, True, True))
XP = os.path.join(TMP, "X-Plane 12")
deep = os.path.join(XP, "Aircraft", "Laminar Research", "Airbus A330-300", oans.SUB)
flat = os.path.join(XP, "Aircraft", "ToLiss A321", oans.SUB)
for d in (deep, flat):
    os.makedirs(d)
open(os.path.join(XP, "X-Plane.exe" if sys.platform == "win32" else "X-Plane-x86_64"), "w").close()
os.makedirs(os.path.join(XP, "Resources", "plugins"))
check("1 aircraft one and two folders deep are found", oans.folders(XP), sorted([deep, flat]))
check("1 no map file", oans.state(flat), "absent")
open(os.path.join(flat, oans.NAME), "wb").write(b"-- another version\n" * 5000)
check("1 another version is recognised", oans.state(flat), "other")
before = open(os.path.join(flat, oans.NAME), "rb").read()
check("1 ... and never changed", (oans.install(flat) is not None, open(os.path.join(flat, oans.NAME), "rb").read() == before, os.path.exists(os.path.join(flat, oans.KEEP))), (True, True, False))
open(os.path.join(deep, oans.NAME), "wb").write(b"x\n" + block + call)
check("1 a file that already draws the route", oans.state(deep), "ready")
ORIG = os.environ.get("OANS_ORIG")                    # the real 0.4.55 file, when at hand (not shipped: not ours)
if ORIG and os.path.isfile(ORIG):
    o = open(ORIG, "rb").read()
    open(os.path.join(flat, oans.NAME), "wb").write(o)
    check("1r the real file: plain", oans.state(flat), "plain")
    check("1r installed", (oans.install(flat), oans.state(flat), open(os.path.join(flat, oans.KEEP), "rb").read() == o), (None, "ready", True))
    n = open(os.path.join(flat, oans.NAME), "rb").read()
    check("1r only additions: the original's lines are all there, in order", (len(n) - len(o) == len(block) + len(call), n.replace(block, b"").replace(call, b"") == o), (True, True))
    check("1r removed again: the original, byte for byte", (oans.remove(flat), hashlib.sha256(open(os.path.join(flat, oans.NAME), "rb").read()).hexdigest()), (None, oans.ORIG_SHA))
else:
    print("SKIP 1r (set OANS_ORIG to the original map_engine.lua of ToLiss OANS 0.4.55)")

# ── 2. the app ──
loader = importlib.machinery.SourceFileLoader("dispatcher", os.path.join(APP, "Dispatcher.pyw"))
spec = importlib.util.spec_from_loader("dispatcher", loader); app = importlib.util.module_from_spec(spec); loader.exec_module(app)
os.makedirs(app.DATA_DIR, exist_ok=True)
app.SETTINGS.builtin = os.path.join(TMP, "nowhere"); app.SETTINGS.v["xplaneDir"] = ""; app.SETTINGS.detect = lambda: []
app.SETTINGS.path_fn = lambda: os.path.join(app.DATA_DIR, "xplane.json")
app.process_running = lambda n=None: False
v = app.setup_view()
check("2 nothing set up yet", (v["xplane"]["found"], v["plugin"], v["pilot"], v["simbrief"], v["hoppie"], v["oans"]), (False, "absent", False, False, False, []))
app.SETTINGS.detect = lambda: [XP]
v = app.setup_view()
check("2 X-Plane found by itself, the map plugin listed per aircraft", (v["xplane"], sorted((o["aircraft"], o["state"]) for o in v["oans"])),
      ({"found": True, "dir": XP, "auto": True}, [("Airbus A330-300", "ready"), ("ToLiss A321", "other" if not (ORIG and os.path.isfile(ORIG)) else "plain")]))
if ORIG and os.path.isfile(ORIG):
    done = app.repair_once()
    check("2r self-repair installs the plugin and adds the route", (sorted(done), oans.state(flat)), (["oans", "plugin"], "ready"))
    check("2r nothing more to do", app.repair_once(), [])
else:
    check("2 self-repair installs the plugin, leaves the other version alone", (app.repair_once(), oans.state(flat)), (["plugin"], "other"))
check("2 the plugin shows as installed", app.setup_view()["plugin"], "ok")
check("2 the Hoppie pages may be opened, nothing else on that site", [bool(app.SIMBRIEF_OPEN.match(u)) for u in (
    "https://www.hoppie.nl/acars/system/register.html", "https://www.hoppie.nl/acars/system/connect.html?logon=x", "https://evil.example/https://www.hoppie.nl/acars/system/register.html")], [True, False, False])

print(f"{len(passes)} passed, {len(fails)} failed" + (f": {fails}" if fails else "")); print("ALL PASS" if not fails else "FAILURES")
sys.stdout.flush(); shutil.rmtree(TMP, ignore_errors=True); os._exit(1 if fails else 0)
