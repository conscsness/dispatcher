"""/xp/load: the answer built from raw dataref values, the flag, the cache. No X-Plane and no fixed port."""
import base64, importlib.machinery, importlib.util, math, os, tempfile
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
loader = importlib.machinery.SourceFileLoader("dispatcher", os.path.join(APP, "Dispatcher.pyw"))
spec = importlib.util.spec_from_loader("dispatcher", loader)
app = importlib.util.module_from_spec(spec); loader.exec_module(app)   # main() is not run
app.DATA_DIR = tempfile.mkdtemp(prefix="acd_load_")
passed, failed = 0, []
def check(name, got, want):
    global passed
    if got == want: passed += 1; print("PASS", name)
    else: failed.append(name); print("FAIL", name, "got", got, "want", want)

class Fake:
    down_until = 0
    def __init__(self, refs): self.refs, self.reads, self.names = refs, 0, set()
    def read_named(self, n): self.reads += 1; self.names.add(n); return self.refs.get(n)
def use(refs):
    app.LOAD_XP = Fake(refs); app.LOAD_CACHE.update(at=0, v=None); app.LOAD_STATIC.update(at=0, icao=None, v={})
    return app.xp_load()

W = "sim/flightmodel/weight/"
base = {W + "m_total": 70900.04, W + "m_stations": [-500, 6200, 3400.06, 300, 300], W + "m_fuel": [0, 5200, 5200],
        "sim/flightmodel2/misc/cg_offset_z": 0.1234, "sim/flightmodel2/misc/cg_offset_z_mac": 26.14, "sim/flightmodel/failures/onground_any": 1,
        "sim/aircraft/view/acf_ICAO": base64.b64encode(b"A321\0\0\0").decode(), "sim/aircraft/weight/acf_m_empty": 40823.3, "sim/aircraft/weight/acf_m_max": 100956}
r = use(base)
check("weights, type, ground", (r["ok"], r["icao"], r["gross"], r["stations"][2], r["cgM"], r["ground"], r["max"]), (True, "A321", 70900.0, 3400.1, 0.123, True, 100956.0))
check("no plugin: no invented numbers", (r["slm"], r["toliss"]), (None, None))
n = app.LOAD_XP.reads; app.xp_load(); check("a second client inside a second reads nothing", app.LOAD_XP.reads, n)
app.LOAD_CACHE["at"] = 0; app.LOAD_XP.names.clear(); app.xp_load()
check("empty and maximum weight are not read every time", [x for x in app.LOAD_XP.names if "acf_m_" in x], [])
r = use({**base, "SimLoadManager/pax_total": 147, "SimLoadManager/pax_done": 96, "SimLoadManager/boarding_active": 1, "AirbusFBW/NoPax": 96, "AirbusFBW/CGLocationPercent": 27.44})
check("SimLoad Manager and the ToLiss", (r["slm"]["total"], r["slm"]["done"], r["slm"]["boarding"], r["slm"]["actual"], r["toliss"]), (147, 96, 1, 0, {"pax": 96, "cg": 27.4}))
r = use({**base, "SimLoadManager/pax_total": 144, "SimLoadManager/cargo_total": 1000.0, "SimLoadManager/cargo_fraction": 0.4567})
check("SimLoad's planned cargo and loading progress (11 Dec 2026)", (r["slm"]["cargo"], r["slm"]["cargoFrac"]), (1000.0, 0.457))
check("an older SimLoad without cargo values: none", (lambda q: (q["slm"]["cargo"], q["slm"]["cargoFrac"]))(use({**base, "SimLoadManager/pax_total": 144})), (None, None))
check("bad numbers become none", app.load_out({"gross": math.nan, "cgM": math.inf}, {}, {}, {})["gross"], None)
check("no flight loaded", use({}), {"ok": False, "state": "no_flight"})
app.LOAD_PANEL = False; check("the flag switches it off", use(base), {"off": True}); check("and reads nothing", app.LOAD_XP.reads, 0)
print(f"{passed} passed, {len(failed)} failed", failed or "")
raise SystemExit(1 if failed else 0)
