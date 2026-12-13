"""Self-check and self-repair (selfcheck.py, repair_once in Dispatcher.pyw): damaged data files, the program's own
files, the X-Plane folder and the plugin put right by themselves. Temporary folders only; X-Plane is not needed.
Run:  python tests/t_selfcheck.py
"""
import importlib.machinery, importlib.util, json, os, shutil, sys, tempfile, time
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__)); APP = os.path.dirname(HERE); sys.path.insert(0, APP)
TMP = tempfile.mkdtemp(prefix="dsp_self_")
os.environ["LOCALAPPDATA"] = TMP; os.environ["XDG_DATA_HOME"] = TMP; os.environ["HOME"] = TMP
passes, fails = [], []
def check(name, got, want=True):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + name + f": {got!r}"[:400] + ("" if ok else f"  (want {want!r})"))
    (passes if ok else fails).append(name)
import selfcheck  # noqa: E402

# ── 1. damaged files ──
d = os.path.join(TMP, "d"); os.makedirs(os.path.join(d, "hist"))
p = os.path.join(d, "x.json")
check("1 missing: the default", selfcheck.load_json(p, {"a": 1}), {"a": 1})
open(p, "w").write('{"a": 2}'); check("1 good: read", selfcheck.load_json(p, {}), {"a": 2})
open(p, "w").write('{"a": 2'); v = selfcheck.load_json(p, {"def": 1})
check("1 damaged: the default, the damaged file kept aside", (v, os.path.exists(p), [n for n in os.listdir(d) if n.startswith("x.json.broken-")] != []), ({"def": 1}, False, True))
open(os.path.join(d, "hist", "c-001.json"), "w").write('{"v": 1}')
open(os.path.join(d, "hist", "c-002.json"), "w").write('{"v": 2}')
open(os.path.join(d, "hist", "c-003.json"), "w").write('{"v": 3')                  # the newest copy is damaged too
open(p, "w").write("\x00\x00")
check("1 damaged with copies: the newest good copy", selfcheck.load_json(p, None, history=os.path.join(d, "hist")), {"v": 2})
check("1 repairs are listed", any("restored from the copy c-002.json" in r["say"] for r in selfcheck.REPAIRS))
open(p, "w").write("[1, 2]"); check("1 wrong kind of content counts as damaged", selfcheck.load_json(p, {}, valid=lambda x: isinstance(x, dict)), {})
os.makedirs(p); check("1 a folder in its place: default, nothing moved", (selfcheck.load_json(p, {"k": 0}), os.path.isdir(p)), ({"k": 0}, True)); os.rmdir(p)

# ── 2. the program's own files ──
r = os.path.join(TMP, "prog"); os.makedirs(os.path.join(r, "sub"))
open(os.path.join(r, "a.py"), "w").write("a"); open(os.path.join(r, "sub", "b.js"), "w").write("b")
check("2 working copy without manifest: not checked", selfcheck.verify(r), None)
selfcheck.write_manifest(r, ["a.py", os.path.join("sub", "b.js")], "1.0.0")
check("2 all good", selfcheck.verify(r), {"version": "1.0.0", "missing": [], "changed": []})
open(os.path.join(r, "a.py"), "w").write("A"); os.remove(os.path.join(r, "sub", "b.js"))
check("2 changed and missing are named", selfcheck.verify(r), {"version": "1.0.0", "missing": ["sub/b.js"], "changed": ["a.py"]})

# ── 3. the app: logbook data, X-Plane folder, plugin ──
loader = importlib.machinery.SourceFileLoader("dispatcher", os.path.join(APP, "Dispatcher.pyw"))
spec = importlib.util.spec_from_loader("dispatcher", loader); app = importlib.util.module_from_spec(spec); loader.exec_module(app)
os.makedirs(app.DATA_DIR, exist_ok=True)
st = app.load_state(app.DATA_DIR)
st["keys"]["ac.pilot"] = {"t": 5, "v": "x"}; st["version"] = 7
app._write_state(app.DATA_DIR, st, time.time())
open(os.path.join(app.DATA_DIR, app.STORAGE_FILE), "w").write('{"format": 2, "keys": {')             # a crash while writing
st2 = app.load_state(app.DATA_DIR)
check("3 damaged page data (logbook): taken from the newest copy", (st2.get("version"), st2["keys"].get("ac.pilot")), (7, {"t": 5, "v": "x"}))
check("3 ... and the damaged file is kept", any(n.startswith(app.STORAGE_FILE + ".broken-") for n in os.listdir(app.DATA_DIR)))

XP = os.path.join(TMP, "X-Plane 12"); os.makedirs(os.path.join(XP, "Resources", "plugins"))
open(os.path.join(XP, "X-Plane.exe" if sys.platform == "win32" else "X-Plane-x86_64"), "w").close()
app.SETTINGS.builtin = os.path.join(TMP, "nowhere"); app.SETTINGS.v["xplaneDir"] = ""
app.SETTINGS.detect = lambda: [XP]
app.SETTINGS.path_fn = lambda: os.path.join(app.DATA_DIR, "xplane.json")
app.process_running = lambda n=None: False
done = app.repair_once()
check("3 X-Plane 12 found by itself, and the plugin installed", (done, app.SETTINGS.xplane_dir(), app.xplink.plugin_state(XP, app.PLUGIN_SRC)), (["plugin"], (XP, "auto"), "ok"))
check("3 nothing more to do", app.repair_once(), [])
xpl = os.path.join(XP, "Resources", "plugins", "Dispatcher", "lin_x64", "Dispatcher.xpl")
open(xpl, "r+b").write(b"\x00")                                                  # damaged
check("3 a damaged plugin is replaced", (app.repair_once(), app.xplink.plugin_state(XP, app.PLUGIN_SRC)), (["plugin"], "ok"))
app.xplink.plugin_remove(XP, app.DATA_DIR); open(os.path.join(app.DATA_DIR, app.USER_REMOVED), "w").close()
check("3 removed by the pilot: not put back", (app.repair_once(), app.xplink.plugin_state(XP, app.PLUGIN_SRC)), ([], "absent"))
os.remove(os.path.join(app.DATA_DIR, app.USER_REMOVED)); app.process_running = lambda n=None: True
check("3 X-Plane running: the plugin is not touched", app.repair_once(), [])
app.process_running = lambda n=None: False; app.SETTINGS.detect = lambda: []
check("3 no X-Plane on this computer: nothing done", app.repair_once(), [])

print(f"{len(passes)} passed, {len(fails)} failed" + (f": {fails}" if fails else "")); print("ALL PASS" if not fails else "FAILURES")
sys.stdout.flush(); shutil.rmtree(TMP, ignore_errors=True); os._exit(1 if fails else 0)
