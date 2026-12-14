r"""X-Plane crash watcher for Dispatcher (no admin rights needed, reads only).

Started by Dispatcher:  crash_watch.start(XPLANE_DIR, OUT_DIR, log, process_running)
It runs in a background thread and, every few seconds, checks whether X-Plane.exe runs.
When X-Plane has ended it looks at that session's Log.txt (X-Plane only overwrites it at the
next start) and the Windows crash records, then
  * if the session crashed: copies Log.txt, Log_ATC.txt, ReShade.log, the Windows crash records
    (Application Error events, WER Report.wer files incl. GPU-timeout reports), SimLoad Manager's
    crash note and LuminaXP's fault file into OUT_DIR\<date-time>_<type>\ ;
  * always: adds one line to OUT_DIR\crash_ledger.csv (date, duration, airport, crash yes/no and
    type, Vulkan layers, key graphics settings).
Each session is handled once (OUT_DIR\crash_watch_state.json). If Dispatcher was not running
when X-Plane ended, the session is picked up at Dispatcher's next start, as long as X-Plane has
not been started again in between (a new start overwrites Log.txt).
Writes only into OUT_DIR. Never writes into the X-Plane folder, the registry or any setting.
"""
import csv, datetime, glob, json, os, re, shutil, subprocess, threading, time

LEDGER = "crash_ledger.csv"
STATE = "crash_watch_state.json"
COLS = ["session_start", "session_end", "duration_min", "xplane", "airport", "last_airport",
        "crash", "crash_type", "crash_at_sim_time", "faulting_module", "exception", "gpu_timeout_report",
        "vulkan_layers", "launch_args", "reshade_effects", "reshade_performance_mode", "luminaxp",
        "luminaxp_mode", "afmf_xplane_exe", "tdr_delay_s", "hags", "opensam_auto_mp", "settings_from", "saved_to"]
WER_DIRS = (r"C:\ProgramData\Microsoft\Windows\WER\ReportArchive",
            r"C:\ProgramData\Microsoft\Windows\WER\ReportQueue",
            os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Windows\WER\ReportArchive"))
GMDB = os.path.expandvars(r"%LOCALAPPDATA%\AMD\CN\gmdb.blb")
QUIT_MODULES = ("atio6axx.dll",)      # AMD OpenGL crash right after a normal quit (every session)


# ---------------------------------------------------------------- reading the session
def read_text(path, limit=None):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read() if limit is None else f.read(limit)
    except OSError:
        return ""


def session_start(log_text):
    m = re.search(r"X-Plane Started on \w+ (\w+ +\d+ \d\d:\d\d:\d\d \d{4})", log_text[:4000])
    if not m: return None
    try: return datetime.datetime.strptime(re.sub(r" +", " ", m.group(1)), "%b %d %H:%M:%S %Y")
    except ValueError: return None


def analyse_log(t):
    r = {"xplane": "", "airport": "", "last_airport": "", "layers": "", "args": "",
         "crash_marker": False, "gpu": False, "crash_at": "", "forwarded": False}
    m = re.search(r"Log\.txt for X-Plane (\S+)", t[:500]); r["xplane"] = m.group(1) if m else ""
    apts = re.findall(r"I/FLT: Init \S+ type:'[^']*' apt:(\w+)", t) or re.findall(r"Loading sim objects for airport (\w+)", t)
    if apts: r["airport"], r["last_airport"] = apts[0], apts[-1]
    m = re.search(r"Vulkan Layers: (.*)", t[:20000])
    if m: r["layers"] = " ".join(x.replace("VK_LAYER_", "") for x in re.findall(r"(VK_LAYER_\w+)", m.group(1)))
    m = re.search(r"command line options\.\.\.\s*\n((?:\s+'[^\n]*'\n)*)", t[:20000])
    if m: r["args"] = " ".join(re.findall(r"'([^']*)'", m.group(1)))
    r["crash_marker"] = "This application has crashed!" in t
    r["forwarded"] = "Forwarding exception to previous handler" in t
    r["clean_exit"] = "----- X-Plane has shut down -----" in t
    m = re.search(r"(\d+:\d\d:\d\d\.\d+) E/GFX/VK: Encountered Vulkan error (VK_\w+)", t)
    if m or "Encountered a GPU crash" in t:
        r["gpu"] = True
        r["crash_at"] = m.group(1) if m else ""
        r["vk_error"] = m.group(2) if m else "GPU crash"
    return r


def windows_events(t0, t1):
    """Application Error (1000) records for X-Plane.exe between t0 and t1 (read-only)."""
    ps = ("$a=[datetime]'@@START@@'; $b=[datetime]'@@END@@'; Get-WinEvent -FilterHashtable @{LogName='Application'; Id=1000; "
          "StartTime=$a; EndTime=$b} -ErrorAction SilentlyContinue | Where-Object { $_.Message -match 'X-Plane.exe' } | "
          r"ForEach-Object { $_.TimeCreated.ToString('s') + '|' + ($_.Message -replace '\r?\n', ' ; ') }")
    ps = ps.replace("@@START@@", t0.strftime("%Y-%m-%dT%H:%M:%S")).replace("@@END@@", t1.strftime("%Y-%m-%dT%H:%M:%S"))
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True,
                             text=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    ev = []
    for line in out.splitlines():
        if "|" not in line: continue
        when, msg = line.split("|", 1)
        g = lambda p: (re.search(p, msg) or [None, ""])[1]
        ev.append({"time": when, "module": g(r"Faulting module name: ([^,;]+)"), "code": g(r"Exception code: (\S+)"),
                   "offset": g(r"Fault offset: (\S+)"), "text": msg})
    return ev


def wer_reports(t0, t1, dirs=WER_DIRS):
    """WER report folders for X-Plane or GPU timeouts (LiveKernelEvent 117/141) written in the window."""
    found = []
    for d in dirs:
        for p in glob.glob(os.path.join(d, "*")):
            n = os.path.basename(p)
            if not re.match(r"(AppCrash_X-Plane|Kernel_(117|141)|LiveKernelEvent)", n, re.I): continue
            try: mt = datetime.datetime.fromtimestamp(os.path.getmtime(p))
            except OSError: continue
            if t0 <= mt <= t1: found.append((mt, p))
    return [p for _, p in sorted(found)]


# ---------------------------------------------------------------- settings snapshot (read-only)
def reg_value(path, name):
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as k:
            return winreg.QueryValueEx(k, name)[0]
    except (OSError, ImportError):
        return None


def active_preset(xp):
    """Path of the preset ReShade loads: PresetPath in ReShade.ini, else ReShadePreset.ini."""
    fallback = os.path.join(xp, "ReShadePreset.ini")
    m = re.search(r"^PresetPath=(.*)$", read_text(os.path.join(xp, "ReShade.ini")), re.M)
    if not m or not m.group(1).strip(): return fallback
    p = m.group(1).strip().strip('"')
    p = os.path.normpath(p if os.path.isabs(p) else os.path.join(xp, p))
    return p if os.path.isfile(p) else fallback


def settings(xp, start):
    s = {}
    preset = read_text(active_preset(xp))
    m = re.search(r"^Techniques=(.*)$", preset, re.M)
    s["reshade_effects"] = len([x for x in m.group(1).split(",") if x.strip()]) if m else ""
    m = re.search(r"^PerformanceMode=(\d)", read_text(os.path.join(xp, "ReShade.ini")), re.M)
    s["reshade_performance_mode"] = m.group(1) if m else ""
    try: s["luminaxp"] = json.load(open(os.path.join(xp, r"Resources\plugins\LuminaXP\current.json"))).get("active", "")
    except (OSError, ValueError): s["luminaxp"] = ""
    s["luminaxp_mode"] = luminaxp_mode(xp, start)
    s["afmf_xplane_exe"] = afmf_flag()
    d = reg_value(r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers", "TdrDelay")
    s["tdr_delay_s"] = d if d is not None else "2 (default)"
    h = reg_value(r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers", "HwSchMode")
    s["hags"] = {2: "on", 1: "off"}.get(h, h if h is not None else "")
    m = re.search(r'auto_enable_mp="(\w+)"', read_text(os.path.join(xp, r"Output\openSAM\preferences.xml")))
    s["opensam_auto_mp"] = m.group(1) if m else ""
    return s


def luminaxp_mode(xp, start):
    """LuminaXP's own record of the session that started within 2 min of X-Plane."""
    best = None
    for p in glob.glob(os.path.join(xp, r"Output\LuminaXP\session-*")):
        m = re.search(r"session-(\d{8}T\d{6})", p)
        if not m or not start: continue
        utc = datetime.datetime.strptime(m.group(1), "%Y%m%dT%H%M%S")
        local = utc + (datetime.datetime.now() - datetime.datetime.utcnow())
        dt = abs((local - start).total_seconds())
        if dt < 120 and (best is None or dt < best[0]): best = (dt, p)
    if not best: return ""
    try:
        c = json.load(open(os.path.join(best[1], "current-configuration.json")))
        rs = json.load(open(os.path.join(best[1], "runtime-status.json")))
        recon = {0: "off", 1: "FSR/upscale", 2: "DLAA", 3: "TAA"}.get(c.get("reconstruction"), c.get("reconstruction"))
        size = "x".join(str(v) for v in rs.get("render_size", [])) + "->" + "x".join(str(v) for v in rs.get("output_size", []))
        return f"recon={recon} q={c.get('quality')} fg={c.get('frameGeneration')} {size}"
    except (OSError, ValueError):
        return os.path.basename(best[1])


def afmf_flag(path=GMDB):
    t = read_text(path)
    i = t.find("{")
    try: d = json.loads(t[i:t.rfind("}") + 1])
    except ValueError: return ""
    def walk(o):
        if isinstance(o, dict):
            if str(o.get("exe_path", "")).lower().endswith("\\x-plane.exe"): yield o
            for v in o.values(): yield from walk(v)
        elif isinstance(o, list):
            for v in o: yield from walk(v)
    for g in walk(d):
        return str(g.get("framegen_enabled", ""))
    return "no profile"


# ---------------------------------------------------------------- the watcher
class Watcher:
    def __init__(self, xp_dir, out_dir, log=print, running=None, poll=3.0,
                 events=windows_events, wer=wer_reports, snapshot=settings):
        self.enabled = lambda: True
        self.xp, self.out, self.log, self.poll = xp_dir, out_dir, log, poll
        self.running = running or (lambda: False)
        self.events, self.wer, self.snapshot = events, wer, snapshot
        self.stop = threading.Event()
        os.makedirs(out_dir, exist_ok=True)

    def _state(self):
        try: return json.load(open(os.path.join(self.out, STATE), encoding="utf-8"))
        except (OSError, ValueError): return {"done": []}

    def _mark(self, key):
        st = self._state(); st["done"] = (st.get("done", []) + [key])[-300:]
        tmp = os.path.join(self.out, STATE + ".tmp")
        json.dump(st, open(tmp, "w", encoding="utf-8")); os.replace(tmp, os.path.join(self.out, STATE))

    def _save_state(self, st):
        tmp = os.path.join(self.out, STATE + ".tmp")
        json.dump(st, open(tmp, "w", encoding="utf-8")); os.replace(tmp, os.path.join(self.out, STATE))

    def _remember_wer(self, paths):
        if not paths: return
        st = self._state(); st["wer_seen"] = (st.get("wer_seen", []) + list(paths))[-500:]
        self._save_state(st)

    def tick(self):
        """One check. Returns the ledger row when a finished session was handled, else None."""
        logp = os.path.join(self.xp, "Log.txt")
        if self.running():
            # record the settings while the session runs, so the ledger shows what it ran with
            start = session_start(read_text(logp, 4000))
            if start:
                key = start.strftime("%Y-%m-%dT%H:%M:%S")
                st = self._state(); snaps = st.setdefault("snap", {})
                if key not in snaps and key not in st.get("done", []):
                    try: snaps[key] = self.snapshot(self.xp, start)
                    except Exception as ex: snaps[key] = {}; self.log(f"crash watch: settings snapshot failed: {ex}")
                    st["snap"] = dict(list(snaps.items())[-20:]); self._save_state(st)
            return None
        # Only the first 4 KB name the session; the whole log (often 20 MB) is read only when a
        # session that has not been handled yet has ended.
        start = session_start(read_text(logp, 4000))
        if not start: return None
        key = start.strftime("%Y-%m-%dT%H:%M:%S")
        if key in self._state().get("done", []): return None
        time.sleep(min(2.0, self.poll))                   # let X-Plane / Windows finish writing
        row = self.handle(start, read_text(logp), self._state().get("snap", {}).get(key))
        self._mark(key)
        return row

    def handle(self, start, text, snap=None):
        try: end = datetime.datetime.fromtimestamp(os.path.getmtime(os.path.join(self.xp, "Log.txt")))
        except OSError: end = datetime.datetime.now()
        a = analyse_log(text)
        win_end = max(end, start) + datetime.timedelta(minutes=3)
        ev = self.events(start, win_end)
        # a WER folder's date changes when Windows moves or uploads it, so the same report can fall
        # into a later session's window: count each folder once only (remembered in STATE)
        seen = set(self._state().get("wer_seen", []))
        wer = [p for p in self.wer(start, win_end) if p not in seen]
        self._remember_wer(wer)
        in_session = [e for e in ev if e["module"].lower() not in QUIT_MODULES]
        quit_only = [e for e in ev if e["module"].lower() in QUIT_MODULES]
        tdr = [p for p in wer if re.search(r"Kernel_(117|141)|LiveKernel", os.path.basename(p), re.I)]
        # X-Plane wrote its normal shutdown line and no crash sign: a GPU-timeout report is not this session's crash
        clean = a["clean_exit"] and not (a["gpu"] or a["crash_marker"] or a["forwarded"])
        tdr_ignored = bool(tdr) and clean
        if tdr_ignored: tdr = []
        crashed = a["gpu"] or a["crash_marker"] or a["forwarded"] or bool(in_session) or bool(tdr)
        if a["gpu"]:
            ctype = a.get("vk_error", "GPU crash") + (" + Windows GPU timeout" if tdr else "")
        elif tdr:
            ctype = "Windows GPU timeout (TDR)"
        elif in_session:
            ctype = "access violation" if in_session[0]["code"] == "0xc0000005" else "crash " + in_session[0]["code"]
        elif a["crash_marker"] or a["forwarded"]:
            ctype = "X-Plane crash"
        else:
            ctype = "quit crash only (" + quit_only[0]["module"] + ")" if quit_only else ""
        e0 = (in_session or quit_only or [{}])[0]
        row = {"session_start": start.strftime("%Y-%m-%d %H:%M:%S"), "session_end": end.strftime("%Y-%m-%d %H:%M:%S"),
               "duration_min": round(max(0, (end - start).total_seconds()) / 60, 1), "xplane": a["xplane"],
               "airport": a["airport"], "last_airport": a["last_airport"], "crash": "yes" if crashed else "no",
               "crash_type": ctype, "crash_at_sim_time": a["crash_at"], "faulting_module": e0.get("module", ""),
               "exception": (e0.get("code", "") + " " + e0.get("offset", "")).strip(),
               "gpu_timeout_report": "yes" if tdr else ("ignored (clean exit)" if tdr_ignored else "no"), "vulkan_layers": a["layers"], "launch_args": a["args"],
               "saved_to": ""}
        if snap:
            row.update(snap); row["settings_from"] = "session start"
        else:                                             # session ended while Dispatcher was closed
            try: row.update(self.snapshot(self.xp, start))
            except Exception as ex: self.log(f"crash watch: settings snapshot failed: {ex}")
            row["settings_from"] = "after the session (Dispatcher was not running at its start)"
        if crashed:
            row["saved_to"] = self.save(start, ctype, ev, wer)
        self.ledger(row)
        self.log(f"crash watch: session {row['session_start']} ended, crash={row['crash']} {ctype} {row['saved_to']}")
        return row

    def save(self, start, ctype, ev, wer):
        short = re.sub(r"[^A-Za-z0-9_]+", "-", ctype).strip("-")[:40] or "crash"
        dest = os.path.join(self.out, start.strftime("%Y-%m-%d_%H%M%S") + "_" + short)
        os.makedirs(dest, exist_ok=True)
        for n in ("Log.txt", "Log_ATC.txt", "ReShade.log"):
            p = os.path.join(self.xp, n)
            if os.path.exists(p): shutil.copy2(p, dest)
        slm = os.path.join(self.xp, r"Resources\plugins\SimLoadManager\SimLoadManager_crash.txt")
        if os.path.exists(slm) and datetime.datetime.fromtimestamp(os.path.getmtime(slm)) >= start:
            shutil.copy2(slm, dest)
        for p in glob.glob(os.path.join(self.xp, r"Output\LuminaXP\session-*\device-fault.json")):
            if datetime.datetime.fromtimestamp(os.path.getmtime(p)) >= start:
                shutil.copy2(p, os.path.join(dest, "luminaxp_" + os.path.basename(os.path.dirname(p)) + "_device-fault.json"))
        with open(os.path.join(dest, "windows_crash_events.txt"), "w", encoding="utf-8") as f:
            f.write("".join(f"{e['time']}\n{e['text'].replace(' ; ', chr(10))}\n\n" for e in ev) or "no Application Error records\n")
            f.write("\nWER reports in the session window:\n" + ("".join(p + "\n" for p in wer) or "none\n"))
        for p in wer:
            src = os.path.join(p, "Report.wer")
            try: shutil.copy2(src, os.path.join(dest, "WER_" + os.path.basename(p)[:60] + ".wer"))
            except OSError: pass                      # some kernel reports are admin-only: listed above instead
        return dest

    def ledger(self, row):
        p = os.path.join(self.out, LEDGER)
        new = not os.path.exists(p)
        if not new:                                       # older ledger without a newer column: rewrite with header
            with open(p, newline="", encoding="utf-8") as f:
                rd = csv.DictReader(f); old_cols, old_rows = rd.fieldnames, list(rd)
            if old_cols != COLS:
                with open(p + ".tmp", "w", newline="", encoding="utf-8") as f:
                    w = csv.DictWriter(f, fieldnames=COLS, extrasaction="ignore"); w.writeheader(); w.writerows(old_rows)
                os.replace(p + ".tmp", p)
        with open(p, "a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=COLS, extrasaction="ignore")
            if new: w.writeheader()
            w.writerow(row)

    def run(self):
        while not self.stop.is_set():
            try:
                if self.enabled(): self.tick()
            except Exception as ex: self.log(f"crash watch error: {ex}")
            self.stop.wait(self.poll)


def start(xp_dir, out_dir, log=print, running=None, enabled=None):
    w = Watcher(xp_dir, out_dir, log, running)
    w.enabled = enabled or (lambda: True)              # the Settings switch; off: nothing is read or copied
    threading.Thread(target=w.run, daemon=True, name="crash_watch").start()
    return w
