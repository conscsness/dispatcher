"""Tests for the Volanta flight list (Dispatcher.pyw volanta_flights, GET /volanta/flights).
Uses files in TEMP only. Run:  python "...\\AC dispatch\\tests\\t_volflights.py"
"""
import importlib.machinery, importlib.util, json, os, sys, tempfile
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

check("the one JSON path", os.path.basename(app.VOLANTA_JSON), "volanta_flights.json")
d = tempfile.mkdtemp()
p = os.path.join(d, "v.json")
json.dump({"syncedAt": 5, "since": 1, "total": 3, "flights": [
    {"id": "a", "cs": "acab57x", "dep": "mzbz", "dest": "CYUL", "off": 10, "on": 20},
    {"id": "b", "cs": "ACX", "dep": "CYUL", "dest": "CYYZ", "off": 1},          # no on-block: dropped
    {"id": "c", "cs": "ACY", "dep": "CYUL", "dest": "CYHZ", "on": 30, "deleted": 1},
    "junk"]}, open(p, "w"))
r = app.volanta_flights(p)
check("valid flights kept, upper-cased", [(f["cs"], f["dep"], f["dest"]) for f in r["flights"]], [("ACAB57X", "MZBZ", "CYUL"), ("ACY", "CYUL", "CYHZ")])
check("deleted flag kept", [f["deleted"] for f in r["flights"]], [False, True])
check("format 2 (times for the logbook)", r["format"], 2)
check("sync time, window and total passed on", (r["syncedAt"], r["since"], r["total"]), (5, 1, 3))
open(p, "w").write("{not json")
try:
    app.volanta_flights(p); check("bad JSON raises", False, True)
except ValueError:
    check("bad JSON raises", True, True)
json.dump({"x": 1}, open(p, "w"))
try:
    app.volanta_flights(p); check("no flights list raises", False, True)
except ValueError:
    check("no flights list raises", True, True)
try:
    app.volanta_flights(os.path.join(d, "missing.json")); check("missing file raises OSError", False, True)
except OSError:
    check("missing file raises OSError", True, True)
print(f"{len(passes)} passed, {len(fails)} failed"); print("FAILURES" if fails else "ALL PASS")
sys.exit(1 if fails else 0)
