"""How Dispatcher connects to X-Plane 12: the settings, the flight route and what is installed.

Everything here only READS the X-Plane folder. Nothing needs a plugin: the X-Plane folder, its
web API, the .fms plans in Output\\FMS plans and X-Plane's own ATC log are there in a plain
X-Plane 12. ToLiss, Traffic Global, SimLoad Manager and the others add to it when installed.

Settings file: %LOCALAPPDATA%\\Dispatcher\\xplane.json (delete it to go back to the defaults).
On/off switches stay in acars.json ("features").
"""
import json, os, re, shutil, threading, time

import plat

# The first choice is the default.
CHOICES = {
    "callsignSrc": ("auto", "toliss", "flightid", "release"),   # which callsign telexes go to
    "gateSrc": ("auto", "tg", "table", "off"),                  # company stand
    "routeSrc": ("auto", "simbrief", "fms", "atc"),             # flight route on the map
    "paxSrc": ("auto", "slm", "toliss", "weight"),              # passengers aboard, live
    "loadSrc": ("ofp", "release"),                              # passengers and cargo booked
}
# Aircraft whose MCDU takes company messages over Hoppie. The Q4XP's FMS has no company datalink.
LINKS = {"A321": True, "XLR": True, "A330": True, "Q400": False}
CAN_LINK = ("A321", "XLR", "A330")
DEFAULT_PORT = 8086
PLUGINS = {"tg": "Traffic Global", "slm": "SimLoadManager", "fwl": "FlyWithLua"}


def defaults():
    d = {k: v[0] for k, v in CHOICES.items()}
    d.update(xplaneDir="", port=DEFAULT_PORT, links=dict(LINKS))
    return d


def is_xplane(path):
    return bool(path) and os.path.isfile(os.path.join(path, plat.XP_EXE))


def steam_libraries(env=os.environ, win=plat.WIN):
    """Steam's library folders (steamapps/libraryfolders.vdf), the default Steam folder first."""
    roots = []
    if win:
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
                roots.append(winreg.QueryValueEx(k, "SteamPath")[0])
        except OSError:
            pass
        roots.append(os.path.join(env.get("ProgramFiles(x86)") or r"C:\Program Files (x86)", "Steam"))
    else:
        home = env.get("HOME") or ""
        roots += [os.path.join(home, ".steam", "steam"), os.path.join(home, ".local", "share", "Steam"),
                  os.path.join(home, ".var", "app", "com.valvesoftware.Steam", ".local", "share", "Steam")]
    libs = []
    for r in roots:
        libs.append(r)
        try:
            with open(os.path.join(r, "steamapps", "libraryfolders.vdf"), encoding="utf-8", errors="replace") as f:
                libs += [x.replace("\\\\", "\\") for x in re.findall(r'"path"\s+"([^"]+)"', f.read())]
        except OSError:
            pass
    return list(dict.fromkeys(os.path.normpath(x) for x in libs if x))


def detect(local=None, steam=None):
    """X-Plane 12 folders this PC knows: the list X-Plane's installer keeps (x-plane_install_12.txt), then the
    X-Plane 12 folder of every Steam library (steam: a list of libraries, for tests)."""
    p = os.path.join(local, "x-plane_install_12.txt") if local else plat.install_list()
    lines = []
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            lines = [os.path.normpath(x.strip()) for x in f if x.strip()]
    except OSError:
        pass
    libs = steam if steam is not None else ([] if local else steam_libraries())
    lines += [os.path.join(l, "steamapps", "common", "X-Plane 12") for l in libs]
    return [x for x in dict.fromkeys(lines) if is_xplane(x)]


class Settings:
    """Checked on the way in and on the way out of the file: a bad value is the default, never a crash."""

    def __init__(self, path_fn, builtin_dir, detect_fn=detect):
        self.path_fn, self.builtin, self.detect = path_fn, builtin_dir, detect_fn
        self.lock, self.v = threading.Lock(), defaults()

    def load(self):
        import selfcheck
        raw = selfcheck.load_json(self.path_fn(), {}, valid=lambda r: isinstance(r, dict))
        v = defaults()
        for k, x in (raw if isinstance(raw, dict) else {}).items():
            ok, val = self._check(k, x, v, loading=True)
            if not ok:
                v[k] = val
        with self.lock:
            self.v = v
        return v

    @staticmethod
    def _check(key, x, cur, loading=False):
        """("", clean value) or (why not, None)."""
        if key in CHOICES:
            return ("", x) if x in CHOICES[key] else ("Unknown choice", None)
        if key == "port":
            if isinstance(x, str) and x.strip().isdigit():
                x = int(x)
            ok = isinstance(x, int) and not isinstance(x, bool) and 1024 <= x <= 65535
            return ("", x) if ok else ("The port is a number from 1024 to 65535 (X-Plane's own is 8086)", None)
        if key == "xplaneDir":
            if not isinstance(x, str) or len(x) > 300:
                return "Not a folder", None
            x = x.strip().strip('"')
            if not x:
                return "", ""
            x = os.path.normpath(x)
            if os.path.basename(x).lower() == plat.XP_EXE.lower():    # the program itself was entered: its folder
                x = os.path.dirname(x)
            # at start-up a folder on a drive that is not there yet is kept, only not used
            return ("", x) if loading or is_xplane(x) else (plat.XP_EXE + " is not in that folder", None)
        if key == "links":
            if not isinstance(x, dict):
                return "Unknown choice", None
            return "", {k: bool(x.get(k, cur["links"][k])) and k in CAN_LINK for k in LINKS}
        return "Unknown setting", None

    def set(self, key, x):
        with self.lock:
            why, val = self._check(key, x, self.v)
            if why:
                return why
            v = dict(self.v, **{key: val})
            path = self.path_fn()
            tmp = path + ".tmp"
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(v, f, indent=1)
                os.replace(tmp, path)
            except OSError as e:
                return "Not saved: " + (e.strerror or str(e))
            self.v = v
        return ""

    def xplane_dir(self):
        """(folder, where it comes from): the one set, else the usual one, else what the installer recorded."""
        if is_xplane(self.v["xplaneDir"]):
            return self.v["xplaneDir"], "set"
        if is_xplane(self.builtin):
            return self.builtin, "auto"
        found = self.detect()
        return (found[0], "auto") if found else (self.builtin, "missing")


# ── flight route ────────────────────────────────────────────────────────────
_FMS_ROW = re.compile(r"^(\d{1,2})\s+(\S+)\s+(\S+)\s+(-?[\d.]+)\s+(-?[\d.]+)\s+(-?[\d.]+)\s*$")


def parse_fms(text):
    """X-Plane 11/12 .fms (version 1100): {"dep", "dest", "pts": [[ident, lat, lon], ...]} without the
    two airports, or None."""
    dep = dest = None
    pts = []
    for line in text.splitlines():
        w = line.split()
        if len(w) == 2 and w[0] in ("ADEP", "DEP"):
            dep = w[1].upper()
        elif len(w) == 2 and w[0] in ("ADES", "DES"):
            dest = w[1].upper()
        else:
            m = _FMS_ROW.match(line.strip())
            if m and m.group(3) not in ("ADEP", "ADES", "DEP", "DES"):
                la, lo = float(m.group(5)), float(m.group(6))
                if abs(la) <= 90 and abs(lo) <= 180 and (la or lo):
                    pts.append([m.group(2), la, lo])
    return {"dep": dep, "dest": dest, "pts": pts} if dep and dest else None


def fms_route(xdir, dep, dest):
    """The newest .fms plan in Output\\FMS plans for this leg, or None."""
    d = os.path.join(xdir, "Output", "FMS plans")
    best = None
    try:
        names = [n for n in os.listdir(d) if n.lower().endswith(".fms")]
    except OSError:
        return None
    for n in names:
        p = os.path.join(d, n)
        try:
            t = os.path.getmtime(p)
            if best and t <= best["mtime"]:
                continue
            with open(p, encoding="utf-8", errors="replace") as f:
                r = parse_fms(f.read(200_000))
        except OSError:
            continue
        if r and r["dep"] == dep and r["dest"] == dest:
            best = {"file": n, "mtime": t, "pts": r["pts"]}
    return best


_FILED = re.compile(r"I/ATC: p=0 \(.*?\) (?:Popup )?FP filed (?:- (\S+) )?to (\S+) at (\d+) via (.*?), type=\d+\s*$")
_FIX = re.compile(r"Wpt \d+: \('(.*?)'\) lon=(-?[\d.]+), lat=(-?[\d.]+), Nav type = (\S+)\s*$")


def atc_plan(path, max_bytes=20_000_000):
    """The flight plan last filed with X-Plane's own ATC in this Log_ATC.txt:
    {"dep" (None when filed in the air), "dest", "alt", "via", "pts": [[ident, lat, lon], ...]} or None."""
    try:
        with open(path, "rb") as f:
            start = max(0, os.fstat(f.fileno()).st_size - max_bytes)
            f.seek(start)
            text = f.read().decode("latin-1")
    except OSError:
        return None
    lines = text.splitlines()
    for i in range(len(lines) - 1, -1, -1):
        m = _FILED.search(lines[i]) if "FP filed" in lines[i] else None
        if not m:
            continue
        pts, seen = [], False
        for line in lines[i + 1:i + 400]:
            if "Routing is currently" in line:
                seen = True
            elif seen and "=====" in line:
                break
            elif "FP filed" in line:
                break
            elif seen:
                w = _FIX.search(line)
                if w and w.group(1):
                    pts.append([w.group(1), float(w.group(3)), float(w.group(2))])
        ends = (m.group(1), m.group(2))
        return {"dep": m.group(1), "dest": m.group(2), "alt": int(m.group(3)), "via": m.group(4).strip(),
                "id": f"{start + text.rfind(lines[i])} {lines[i].strip()[:80]}",      # where it stands in the log: one filing
                "pts": [p for p in pts if p[0] not in ends]}
    return None


class AtcPlanCache:
    """atc_plan, read again only when the log has changed."""

    def __init__(self, path_fn):
        self.path_fn, self.lock, self.key, self.val = path_fn, threading.Lock(), None, None

    def get(self):
        p = self.path_fn()
        try:
            st = os.stat(p)
            key = (p, st.st_size, st.st_mtime)
        except OSError:
            key = (p, None, None)
        with self.lock:
            if key != self.key:
                v = atc_plan(p)
                self.val, self.key = dict(v, at=key[2]) if v else None, key      # "at": when the log was last written
            return self.val


def plugins(xdir):
    base = os.path.join(xdir, "Resources", "plugins")
    out = {k: os.path.isdir(os.path.join(base, n)) for k, n in PLUGINS.items()}
    out["landing"] = os.path.isfile(os.path.join(base, "FlyWithLua", "Scripts", "ACD_touchdown.lua"))
    return out


# ── aircraft installed in X-Plane ───────────────────────────────────────────
_ACF_ICAO = re.compile(rb"^P acf/_ICAO (\S+)", re.M)
_NOT_FLOWN = ("traffic global", "liveries", "objects", "plugins", "cockpit_3d", "fmod", "sounds")


class Fleet:
    """ICAO types of the aircraft in X-Plane's Aircraft folder, from each .acf file. Read in the background,
    and after that only files that are new or changed."""

    def __init__(self, log=lambda m: None):
        self.log, self.lock = log, threading.Lock()
        self.files, self.dir, self.types, self.at, self.busy = {}, None, None, 0, False

    def scan(self, xdir):
        files = {}
        for d, sub, names in os.walk(os.path.join(xdir, "Aircraft")):
            sub[:] = [s for s in sub if s.lower() not in _NOT_FLOWN]
            for n in names:
                if not n.lower().endswith(".acf") or n.lower().endswith("_ai.acf"):
                    continue
                p = os.path.join(d, n)
                try:
                    st = os.stat(p)
                    key = (st.st_size, st.st_mtime)
                    old = self.files.get(p)
                    if old and old[0] == key:
                        files[p] = old
                        continue
                    with open(p, "rb") as f:
                        m = _ACF_ICAO.search(f.read(60_000_000))
                    files[p] = (key, m.group(1).decode("ascii", "ignore").upper() if m else "")
                except OSError:
                    continue
        self.files = files
        return sorted({v[1] for v in files.values()} - {""})

    def get(self, xdir, every=300):
        """The list, or None while the first look is still running."""
        with self.lock:
            if (self.dir != xdir or time.time() - self.at > every) and not self.busy:
                self.busy = True
                threading.Thread(target=self._run, args=(xdir,), daemon=True).start()
            return self.types if self.dir == xdir else None

    def _run(self, xdir):
        try:
            t = self.scan(xdir)
        except Exception as e:
            t = []
            self.log(f"aircraft list: {type(e).__name__}")
        with self.lock:
            self.types, self.dir, self.at, self.busy = t, xdir, time.time(), False


# ── X-Plane's navigation data and version ───────────────────────────────────
def airac(xdir):
    """{"cycle": "2612", "custom": True} of the navigation data X-Plane uses, or None. Custom Data wins over the
    default data, as in X-Plane itself; the cycle stands in the second line of earth_fix.dat."""
    for custom, sub in ((True, "Custom Data"), (False, os.path.join("Resources", "default data"))):
        try:
            with open(os.path.join(xdir, sub, "earth_fix.dat"), encoding="latin-1") as f:
                m = re.search(r"data cycle (\d{4})", f.readline() + f.readline())
        except OSError:
            continue
        if m:
            return {"cycle": m.group(1), "custom": custom}
    return None


def log_version(xdir):
    """"12.4.4" from the first line of X-Plane's Log.txt, or None."""
    try:
        with open(os.path.join(xdir, "Log.txt"), encoding="utf-8", errors="replace") as f:
            m = re.search(r"Log\.txt for X-Plane (\d+(?:\.\d+)+)", f.readline(400))
    except OSError:
        return None
    return m.group(1) if m else None


# ── the Dispatcher plugin in X-Plane ───────────────────────────────────────
PLUGIN_NAME = "Dispatcher"
PLUGIN_FILES = (("win_x64", "Dispatcher.xpl"), ("lin_x64", "Dispatcher.xpl"))


def _bytes(p):
    try:
        with open(p, "rb") as f:
            return f.read()
    except OSError:
        return None


def plugin_state(xdir, src):
    """"none" (not built), "absent", "old" (another version is installed) or "ok"."""
    mine = [_bytes(os.path.join(src, *q)) for q in PLUGIN_FILES]
    if not any(mine):
        return "none"
    there = [_bytes(os.path.join(xdir, "Resources", "plugins", PLUGIN_NAME, *q)) for q in PLUGIN_FILES]
    return "ok" if there == mine else "old" if any(there) else "absent"


def plugin_install(xdir, src, data):
    """Copy the plugin into X-Plane. An installed version first moves to <data>/plugin_backup. "" or why not."""
    if not is_xplane(xdir):
        return "X-Plane folder not found"
    st = plugin_state(xdir, src)
    if st == "none":
        return "The plugin is not built"
    if st == "ok":
        return ""
    dst = os.path.join(xdir, "Resources", "plugins", PLUGIN_NAME)
    why = plugin_remove(xdir, data)
    if why:
        return why
    try:
        for q in PLUGIN_FILES:
            if os.path.isfile(os.path.join(src, *q)):
                os.makedirs(os.path.join(dst, q[0]), exist_ok=True)
                shutil.copyfile(os.path.join(src, *q), os.path.join(dst, *q))
    except OSError as e:
        return "Not installed: " + (e.strerror or str(e))
    return "" if plugin_state(xdir, src) == "ok" else "Not installed: the copy does not match"


def plugin_remove(xdir, data):
    """Move the installed plugin out of X-Plane (never deleted). "" or why not."""
    dst = os.path.join(xdir, "Resources", "plugins", PLUGIN_NAME)
    if not os.path.isdir(dst):
        return ""
    keep = os.path.join(data, "plugin_backup", time.strftime("%Y-%m-%d_%H%M%S"))
    while os.path.exists(keep):
        keep += "x"
    try:
        os.makedirs(os.path.dirname(keep), exist_ok=True)
        shutil.move(dst, keep)
    except OSError as e:
        return "Not removed: " + (e.strerror or str(e))
    root = os.path.dirname(keep)                       # only the one just taken out stays: no pile of old versions
    for n in os.listdir(root):
        if os.path.join(root, n) != keep:
            shutil.rmtree(os.path.join(root, n), ignore_errors=True)
    return ""
