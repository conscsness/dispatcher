"""Tests for the globe map assets (Dispatcher.pyw globe_file, GET /globe/<name>) and the live fields it needs.
Uses files in TEMP only. Run:  python "...\\AC dispatch\\tests\\t_globe.py"
"""
import importlib.machinery, importlib.util, os, sys, tempfile
sys.dont_write_bytecode = True
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
loader = importlib.machinery.SourceFileLoader("dispatcher", os.path.join(APP, "Dispatcher.pyw"))
spec = importlib.util.spec_from_loader("dispatcher", loader)
app = importlib.util.module_from_spec(spec); loader.exec_module(app)

fails, passes = [], []
def check(name, got, want):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + name + f": {got!r}" + ("" if ok else f"  (want {want!r})"))
    (passes if ok else fails).append(name)

d = tempfile.mkdtemp()
for n in ("day_4k.jpg", "night_4k.jpg", "day_0_0.jpg", "day_7_15.jpg", "labels.json", "other.jpg"):
    open(os.path.join(d, n), "wb").write(b"x")
check("served names", [bool(app.globe_file(n, d)) for n in ("day_4k.jpg", "night_4k.jpg", "day_0_0.jpg", "day_7_15.jpg", "labels.json")], [True] * 5)
check("refused names", [app.globe_file(n, d) for n in ("other.jpg", "day_8_0.jpg", "day_0_16.jpg", "../Dispatcher.pyw", "day_4k.jpg/..", "", None, "DAY_4K.JPG", "labels.json.bak", "labels.json\n")], [None] * 10)
check("missing file is None", app.globe_file("day_3_3.jpg", d), None)
check("path stays in the folder", os.path.dirname(app.globe_file("labels.json", d)), d)
check("globe folder next to the app", app.GLOBE_DIR, os.path.join(app.HERE, "globe"))
check("live refs for the globe", [app.LIVE_REFS[k] for k in ("alt", "zsec", "doy")],
      ["sim/flightmodel/position/elevation", "sim/time/zulu_time_sec", "sim/time/zulu_date_days"])
print(f"\n{len(passes)} passed, {len(fails)} failed" + (f": {fails}" if fails else ""))
sys.exit(1 if fails else 0)
