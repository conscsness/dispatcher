"""Tests for crash_watch.py. Uses the small input files in tests\\fixtures and TEMP folders only.
Never writes to the X-Plane folder, to Dispatcher's folder or to xp_crash_logs.
Run:  python tests/t_crash_watch.py
"""
import csv, datetime, json, os, re, shutil, sys, tempfile
sys.dont_write_bytecode = True                       # no __pycache__ written next to crash_watch.py
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))            # AC dispatch\crash_watch.py, the file in use
import crash_watch as cw

FIX = os.path.join(HERE, "fixtures")
GPU_DIR = os.path.join(FIX, "gpu_session")          # cut from the 17:07 session (VK_ERROR_DEVICE_LOST)
AV_LOG = os.path.join(FIX, "av_session", "Log.txt")  # cut from the 17:04 session (access violation)
CLEAN_LOG = os.path.join(FIX, "clean_session", "Log.txt")   # cut from the 18:59 session (normal quit)
RESHADE = os.path.join(FIX, "reshade")
XP = os.environ.get("ACD_XPLANE", "")  # read only (one settings check)
REAL_OUT = os.environ.get("ACD_CRASH_OUT", "")  # only listed, to prove it is not touched

fails, passes = [], []
def check(name, got, want):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + name + f": {got!r}" + ("" if ok else f"  (want {want!r})"))
    (passes if ok else fails).append(name)

before = sorted(os.listdir(REAL_OUT)) if os.path.isdir(REAL_OUT) else None
snap = lambda xp, start: {"reshade_effects": 22, "tdr_delay_s": "2 (default)"}

def make_xp(log_src, extra=()):
    d = tempfile.mkdtemp(prefix="xp_")
    shutil.copy2(log_src, os.path.join(d, "Log.txt"))
    for src, name in extra: shutil.copy2(src, os.path.join(d, name))
    return d

def watcher(xp, out, events=(), wer=(), **kw):
    return cw.Watcher(xp, out, log=lambda m: None, poll=0.01, events=lambda a, b: list(events),
                      wer=lambda a, b: list(wer), snapshot=kw.pop("snapshot", snap), **kw)

def state(out): return json.load(open(os.path.join(out, cw.STATE), encoding="utf-8"))

# 1. GPU crash + Windows GPU-timeout report
werd = tempfile.mkdtemp(prefix="wer_"); k = os.path.join(werd, "Kernel_117_abc"); os.makedirs(k)
open(os.path.join(k, "Report.wer"), "w").write("EventType=LiveKernelEvent\nP1=117\n")
xp = make_xp(os.path.join(GPU_DIR, "Log.txt"), [(os.path.join(GPU_DIR, "Log_ATC.txt"), "Log_ATC.txt"),
                                                (os.path.join(GPU_DIR, "ReShade.log"), "ReShade.log")])
out = tempfile.mkdtemp(prefix="out_")
w = watcher(xp, out, wer=[k], running=lambda: False)
r = w.tick()
check("GPU: crash", r["crash"], "yes")
check("GPU: type", r["crash_type"], "VK_ERROR_DEVICE_LOST + Windows GPU timeout")
check("GPU: sim time", r["crash_at_sim_time"], "0:02:15.992")
check("GPU: airport", (r["airport"], r["last_airport"]), ("CYOW", "CYOW"))
check("GPU: layers", r["vulkan_layers"], "AMD_switchable_graphics reshade VALVE_steam_overlay VALVE_steam_fossilize IML_cloud_lights LUMINAXP_xplane")
check("GPU: launch args", r["launch_args"], "--allow_reshade")
check("GPU: start", r["session_start"], "2026-11-26 17:07:48")
saved = sorted(os.listdir(r["saved_to"]))
check("GPU: saved files", [f for f in saved if not f.startswith("luminaxp_")],
      ["Log.txt", "Log_ATC.txt", "ReShade.log", "WER_Kernel_117_abc.wer", "windows_crash_events.txt"])
check("GPU: folder name", os.path.basename(r["saved_to"]), "2026-11-26_170748_VK_ERROR_DEVICE_LOST-Windows-GPU-timeout")
check("GPU: same session not handled twice", w.tick(), None)
w.running = lambda: True
check("X-Plane running: nothing done", w.tick(), None)

# 2. access violation in X-Plane.exe (17:04 session)
xp2 = make_xp(AV_LOG); out2 = tempfile.mkdtemp(prefix="out_")
ev = [{"time": "2026-11-26T17:06:52", "module": "X-Plane.exe", "code": "0xc0000005", "offset": "0x0000000002495ed3",
       "text": "Faulting application name: X-Plane.exe ; Faulting module name: X-Plane.exe"}]
r2 = watcher(xp2, out2, events=ev).tick()
check("AV: crash/type", (r2["crash"], r2["crash_type"]), ("yes", "access violation"))
check("AV: module/exception", (r2["faulting_module"], r2["exception"]), ("X-Plane.exe", "0xc0000005 0x0000000002495ed3"))
check("AV: folder saved", os.path.isdir(r2["saved_to"]), True)

# 3. normal quit followed by the usual atio6axx quit crash -> not a crash, nothing saved
xp3 = make_xp(CLEAN_LOG); out3 = tempfile.mkdtemp(prefix="out_")
evq = [{"time": "2026-11-26T19:57:04", "module": "atio6axx.dll", "code": "0xc0000005", "offset": "0x745e40", "text": "x"}]
r3 = watcher(xp3, out3, events=evq).tick()
check("quit: crash", r3["crash"], "no")
check("quit: type", r3["crash_type"], "quit crash only (atio6axx.dll)")
check("quit: nothing saved", (r3["saved_to"], sorted(os.listdir(out3))), ("", ["crash_ledger.csv", "crash_watch_state.json"]))

# 4. ledger format
rows = list(csv.DictReader(open(os.path.join(out, "crash_ledger.csv"), encoding="utf-8")))
check("ledger: one line, all columns", (len(rows), list(rows[0].keys()) == cw.COLS), (1, True))

# 5. wer_reports: matching names inside the time window only (temp folders with set dates)
wd = tempfile.mkdtemp(prefix="werdir_")
t0, t1 = datetime.datetime(2026, 11, 26, 17, 7, 48), datetime.datetime(2026, 11, 26, 17, 14, 0)
def wer_folder(name, when):
    p = os.path.join(wd, name); os.makedirs(p); ts = when.timestamp(); os.utime(p, (ts, ts)); return p
inside = wer_folder("Kernel_117_in", datetime.datetime(2026, 11, 26, 17, 10, 0))
wer_folder("Kernel_117_late", datetime.datetime(2026, 11, 26, 19, 44, 16))
wer_folder("AppCrash_notepad.exe_x", datetime.datetime(2026, 11, 26, 17, 10, 0))
check("wer_reports: only the matching folder in the window", cw.wer_reports(t0, t1, dirs=(wd,)), [inside])

# 6. settings recorded while X-Plane runs are the ones written at the end; old ledger header upgraded
xp6 = make_xp(os.path.join(GPU_DIR, "Log.txt")); out6 = tempfile.mkdtemp(prefix="out_")
open(os.path.join(out6, "crash_ledger.csv"), "w", encoding="utf-8", newline="").write(
    ",".join(c for c in cw.COLS if c != "settings_from") + "\n" + ",".join("x" for c in cw.COLS if c != "settings_from") + "\n")
calls = []
def snap6(xp, start): calls.append(1); return {"reshade_effects": 22 if len(calls) == 1 else 18}
st = {"run": True}
w6 = watcher(xp6, out6, running=lambda: st["run"], snapshot=snap6)
check("running: no row", w6.tick(), None)
check("running: snapshot taken once", (w6.tick(), len(calls)), (None, 1))
st["run"] = False
r6 = w6.tick()
check("end: settings from session start", (r6["reshade_effects"], r6["settings_from"], len(calls)), (22, "session start", 1))
rows6 = list(csv.DictReader(open(os.path.join(out6, "crash_ledger.csv"), encoding="utf-8")))
check("old ledger upgraded, old row kept", (len(rows6), list(rows6[0].keys()) == cw.COLS, rows6[0]["session_start"]), (2, True, "x"))
check("catch-up row says so", r["settings_from"].startswith("after the session"), True)

# 7. fix 3: the effect count comes from the preset ReShade.ini names in PresetPath
def reshade_dir(ini_text, presets=("ReShadePreset.ini", "ReShadePreset_Other.ini")):
    d = tempfile.mkdtemp(prefix="rs_")
    for n in presets: shutil.copy2(os.path.join(RESHADE, n), d)
    if ini_text is not None: open(os.path.join(d, "ReShade.ini"), "w").write(ini_text)
    return d
d7 = reshade_dir(open(os.path.join(RESHADE, "ReShade.ini")).read())
check("preset: PresetPath followed", os.path.basename(cw.active_preset(d7)), "ReShadePreset_Other.ini")
check("preset: effects of the PresetPath preset", cw.settings(d7, None)["reshade_effects"], 2)
check("preset: no ReShade.ini -> ReShadePreset.ini", cw.settings(reshade_dir(None), None)["reshade_effects"], 3)
check("preset: no PresetPath line -> ReShadePreset.ini",
      cw.settings(reshade_dir("[GENERAL]\nPerformanceMode=0\n"), None)["reshade_effects"], 3)
check("preset: PresetPath file missing -> ReShadePreset.ini",
      cw.settings(reshade_dir("[GENERAL]\nPresetPath=.\\Gone.ini\n"), None)["reshade_effects"], 3)
d7b = reshade_dir(None)
open(os.path.join(d7b, "ReShade.ini"), "w").write('[GENERAL]\nPresetPath="' + os.path.join(d7b, "ReShadePreset_Other.ini") + '"\n')
check("preset: absolute, quoted PresetPath", cw.settings(d7b, None)["reshade_effects"], 2)
# the real X-Plane folder (read only): count equals the Techniques of the preset ReShade.ini names
m = re.search(r"^PresetPath=(.*)$", cw.read_text(os.path.join(XP, "ReShade.ini")), re.M)
real_preset = os.path.normpath(os.path.join(XP, m.group(1).strip())) if m else os.path.join(XP, "ReShadePreset.ini")
tm = re.search(r"^Techniques=(.*)$", cw.read_text(real_preset), re.M)
want = len([x for x in tm.group(1).split(",") if x.strip()]) if tm else ""
check("preset: real X-Plane folder (" + os.path.basename(real_preset) + ")",
      cw.settings(XP, datetime.datetime(2026, 11, 26, 18, 59, 4))["reshade_effects"], want)

# 8. fix 4: a GPU-timeout report is counted once only, and never for a clean exit
K = r"C:\ProgramData\Microsoft\Windows\WER\ReportQueue\Kernel_117_test"
out8 = tempfile.mkdtemp(prefix="out_")
r8 = watcher(make_xp(CLEAN_LOG), out8, events=evq, wer=[K]).tick()
check("clean exit + TDR report: no crash", (r8["crash"], r8["crash_type"]), ("no", "quit crash only (atio6axx.dll)"))
check("clean exit + TDR report: marked ignored", r8["gpu_timeout_report"], "ignored (clean exit)")
check("clean exit + TDR report: nothing saved", (r8["saved_to"], sorted(os.listdir(out8))), ("", ["crash_ledger.csv", "crash_watch_state.json"]))
check("clean exit + TDR report: folder remembered", state(out8).get("wer_seen"), [K])
no_exit = make_xp(os.path.join(GPU_DIR, "Log.txt"))   # GPU log minus its crash lines: no shutdown line, no crash sign
log_txt = open(os.path.join(no_exit, "Log.txt")).read()
open(os.path.join(no_exit, "Log.txt"), "w").write("\n".join(l for l in log_txt.splitlines()
    if "Encountered" not in l and "crashed" not in l).replace("17:07:48", "20:30:00") + "\n")
r8b = watcher(no_exit, out8, wer=[K]).tick()
check("same WER folder in a later session: not counted", (r8b["crash"], r8b["gpu_timeout_report"]), ("no", "no"))
K2 = K + "_new"
out8c = tempfile.mkdtemp(prefix="out_")
r8c = watcher(no_exit, out8c, wer=[K2]).tick()
check("new WER folder, no clean exit: counted", (r8c["crash"], r8c["crash_type"], r8c["gpu_timeout_report"]),
      ("yes", "Windows GPU timeout (TDR)", "yes"))
check("new WER folder, no clean exit: remembered", state(out8c).get("wer_seen"), [K2])
ev_slm = [{"time": "2026-11-26T19:56:50", "module": "SimLoadManager.xpl", "code": "0xc0000005", "offset": "0x5dff2", "text": "x"}]
r8d = watcher(make_xp(CLEAN_LOG), tempfile.mkdtemp(prefix="out_"), events=ev_slm, wer=[K]).tick()
check("clean exit does not hide a plugin crash", (r8d["crash"], r8d["crash_type"], r8d["gpu_timeout_report"]),
      ("yes", "access violation", "ignored (clean exit)"))
out8e = tempfile.mkdtemp(prefix="out_")
open(os.path.join(out8e, cw.STATE), "w").write(json.dumps({"done": ["x"], "snap": {}, "wer_seen": ["old"]}))
watcher(make_xp(CLEAN_LOG), out8e, wer=[K]).tick()
s8e = state(out8e)
check("state: earlier entries kept", (s8e["wer_seen"], "x" in s8e["done"], "2026-11-26T18:59:04" in s8e["done"]), (["old", K], True, True))

if before is not None:
    check("real xp_crash_logs untouched", sorted(os.listdir(REAL_OUT)), before)
print(f"{len(passes)} passed, {len(fails)} failed" + (f": {fails}" if fails else ""))
print("ALL PASS" if not fails else "FAILURES")
sys.exit(1 if fails else 0)
