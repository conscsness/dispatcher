"""What a stranger gets (11 Dec 2026): no personal data, pilot settings, folders, installer, stands. Files go to TEMP only.
Run:  python tests/t_release.py
"""
import importlib.machinery, importlib.util, json, os, re, shutil, sys, tempfile
sys.dont_write_bytecode = True
if hasattr(sys.stdout, "reconfigure"): sys.stdout.reconfigure(errors="replace")   # names outside the console's letters
HERE = os.path.dirname(os.path.abspath(__file__)); APP = os.path.dirname(HERE); sys.path.insert(0, APP)
passes, fails = [], []
def check(name, got, want=True):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + name + f": {got!r}"[:400] + ("" if ok else f"  (want {want!r})"))
    (passes if ok else fails).append(name)
TMP = tempfile.mkdtemp(prefix="acd_rel_"); DATA = os.path.join(TMP, "Łukasz Żółty", "data"); os.environ["LOCALAPPDATA"] = TMP
import acars, pilot, plat, setup, xplink  # noqa: E402
# ── nothing personal in what ships ──
import selfcheck  # noqa: E402
pat = re.compile(selfcheck.private_pattern(APP).pattern.decode(), re.I)
check("1 no name, account or folder in the shipped text files", [n for n in setup.NEEDED + ["Install.cmd", "README.txt"] if not n.endswith((".jpg", ".png", ".ico", ".xpl"))
      and pat.search(open(os.path.join(APP, n), encoding="utf-8").read())], [])
check("1 the private file is not on the package list", any("local" in n for n in setup.NEEDED), False)
mods = {f for f in os.listdir(APP) if f.endswith((".py", ".pyw"))} - {"build_release.py"}
check("1 every program module is on the list", mods - set(setup.NEEDED), set())
check("1 every picture of the globe is on the list", {os.path.join("globe", f) for f in os.listdir(os.path.join(APP, "globe"))} - set(setup.NEEDED), set())
# ── pilot ──
P, SEED = os.path.join(DATA, "pilot.json"), os.path.join(TMP, "seed.json")
p = pilot.Pilot(P, SEED, DATA); AIR = p.v["airline"]
check("2 new PC: blank but for its own airline code, drawn once and kept", ({k: x for k, x in p.v.items() if k != "airline"}, bool(pilot.AIRLINE.fullmatch(AIR)), json.load(open(P))["airline"] == AIR, pilot.Pilot(P, SEED, DATA).v["airline"] == AIR),
      ({k: x for k, x in pilot.defaults().items() if k != "airline"}, True, True, True))
check("2 the codes are random (20 new PCs, more than 15 different)", len({pilot.Pilot(os.path.join(TMP, f"n{i}", "pilot.json"), SEED, DATA).v["airline"] for i in range(20)}) > 15, True)
os.remove(P)
check("2 new PC: folders", (p.files_dir(), p.crash_dir()), (os.path.join(plat.documents(), "Dispatcher"), os.path.join(DATA, "crash_logs")))
json.dump({"first": "A", "home": "CYOW", "types": {"A321": "1_2", "X": "a b"}, "filesDir": os.path.join(TMP, "f")}, open(SEED, "w"))
p = pilot.Pilot(P, SEED, DATA); AIR = p.v["airline"]; check("2 this PC's own file is used", (p.v["first"], p.v["home"], p.v["types"], p.crash_dir()), ("A", "CYOW", {"A321": "1_2"}, os.path.join(TMP, "f", "xp_crash_logs")))
check("2 saving makes the folder and keeps airframes and folder", (p.save({"first": " Zoë\n ", "rank": "CPT", "home": "cyvr", "filesDir": "C:\\x", "types": {}, "simbrief": {"username": "z", "pilotId": 12}}), p.v),
      ("", {"first": "Zoë", "last": "", "rank": "CPT", "home": "CYVR", "airline": AIR, "simbrief": {"username": "z", "pilotId": "12"}, "types": {"A321": "1_2"}, "filesDir": os.path.join(TMP, "f")}))
check("2 read back", pilot.Pilot(P, SEED, DATA).v, p.v)
check("2 an emptied account stays empty", (p.save({"simbrief": {"username": "", "pilotId": ""}}), pilot.Pilot(P, SEED, DATA).v["simbrief"]), ("", {"username": "", "pilotId": ""}))
check("2 the pilot's own code is taken, nonsense is not", [(p.save({"airline": x}), p.v["airline"])[1] for x in ("qfx", "AB", "A1C", 7, "WXYZ", "KLO")], ["QFX", "QFX", "QFX", "QFX", "QFX", "KLO"])
check("2 nonsense changes nothing", [(p.save(x), p.v["home"], p.v["rank"]) for x in (None, [], {"home": "X", "rank": 3, "first": 5, "simbrief": "q"})], [("", "CYVR", "CPT")] * 3)
open(P, "w").write("{broken"); check("2 a damaged file: this PC's file, else blank", pilot.Pilot(P, SEED, DATA).v["first"], "A")
check("2 Linux Documents", (plat.documents(False, {"HOME": TMP}), os.makedirs(os.path.join(TMP, "Documents")), plat.documents(False, {"HOME": TMP})), (TMP, None, os.path.join(TMP, "Documents")))
# ── X-Plane folder, flight plans ──
XP = os.path.join(TMP, "X-Plane 12"); os.makedirs(XP); open(os.path.join(XP, plat.XP_EXE), "w").close()
s = xplink.Settings(lambda: os.path.join(TMP, "new", "xplane.json"), ""); check("3 the program file itself is accepted, its folder is kept", (s.set("xplaneDir", os.path.join(XP, plat.XP_EXE)), s.v["xplaneDir"]), ("", XP))
l = importlib.machinery.SourceFileLoader("dispatcher", os.path.join(APP, "Dispatcher.pyw")); app = importlib.util.module_from_spec(importlib.util.spec_from_loader("dispatcher", l)); l.exec_module(app)
app.log = lambda m: None; app.sb_fetch = lambda u: (200, b"I\n1100 Version\n", {}); app.XPLANE_DIR, app.FMS_DIR = XP, os.path.join(XP, "Output", "FMS plans")
check("3 the flight plan folder is made", (app.save_fms("https://www.simbrief.com/x", "A_1.fms", "AB01.fms")["ok"], os.listdir(app.FMS_DIR)), (True, ["AB01.fms"]))
app.XPLANE_DIR, app.FMS_DIR = TMP, os.path.join(TMP, "Output", "FMS plans")
check("3 no X-Plane: no folder, a reason", (app.save_fms("https://www.simbrief.com/x", "A_1.fms", "AB01.fms")["error"], os.path.exists(app.FMS_DIR)), ("X-Plane 12 was not found. Enter its folder in Settings", False))
app.LOGBOOK_CSV = os.path.join(TMP, "Docs", "Dispatcher", "logbook.csv"); check("3 the export makes its folder", (app.export_logbook(TMP)["ok"], os.path.isfile(app.LOGBOOK_CSV)), (True, True))
# ── stands ──
def stand(n, size, al, ops="airline"): return {"name": n, "tg_name": n, "kind": "gate", "equip": {"jets"}, "size": size, "ops": ops, "airlines": set(al), "lat": 0.0, "lon": 0.0}
def choose(stands, ac="A333", on=True):
    a = acars.Acars.__new__(acars.Acars); a.opts = lambda: {"gateSrc": "table"}; a.features = lambda: {"anyStand": on}; a.xdir = TMP; a.stands = {"EGLL": {"stands": stands}}
    return a._choose_gate({"dest": "EGLL", "dep": "CYYZ", "ac": ac})[0]
S = [stand("1", "E", ["BAW"]), stand("2", "E", []), stand("3", "E", ["UAL"]), stand("4", "C", ["DLH"]), stand("5", "E", ["DLH"], "cargo"), stand("6", "F", ["UAL"])]
check("4 no the airline stand: partner, then no airline, then another", [choose(S), choose([x for x in S if x["name"] not in "36"]), choose(S[:1])], ["3", "2", "1"])
check("4 switch off: as before", choose(S, on=False), None)
check("4 an the airline stand wins", choose(S + [stand("7", "F", ["ACA"])]), "7")
check("4 an the airline stand that is too small does not count", choose(S + [stand("8", "C", ["ACA"])]), "3")
check("4 never too small, never cargo", choose([S[3], S[4]]), None)
# ── installer ──
if plat.WIN:
    check("5 the working copy is complete", setup.missing(APP), [])
    check("5 an incomplete copy is seen", "acars.py" in setup.missing(TMP))
    p = os.path.join(DATA, "Ż.lnk"); setup.make_link(p, sys.executable, '"' + DATA + '"', DATA, sys.executable, "x")
    b = open(p, "rb").read(); check("5 a shortcut with any letters", (DATA.encode("utf-16le") in b, sys.executable.encode("utf-16le") in b), (True, True))
    check("5 same version everywhere", setup.VERSION, app.VERSION)
shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{len(passes)} passed, {len(fails)} failed" + (f": {fails}" if fails else "")); print("FAILURES" if fails else "ALL PASS"); sys.exit(bool(fails))
