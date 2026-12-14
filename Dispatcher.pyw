"""Dispatcher - airline dispatch office for a line pilot.

Serves index.html on http://127.0.0.1:8797 and opens it in its own Edge app
window (same origin and same Edge profile as Dispatcher, so settings, the
SimBrief sign-in and the logbook carry over). Proxies SimBrief, and follows the
flight through the Dispatcher plugin inside X-Plane 12 (plugin/, pluglink.py) or,
without it, X-Plane's built-in web API (localhost:8086). Windows and Linux (plat.py).

One instance only: a second launch brings the open window to the front.
Closing the window shuts everything down. Python standard library only.
"""
import base64, calendar, glob, math, re, http.client, http.server, json, os, shutil, socket
import subprocess, sys, threading, time, urllib.error, urllib.parse, urllib.request

PORT = 8797
# True: Dispatcher opens in its own frameless app window (pywebview + WebView2), falling
# back to Edge automatically if either is missing. False: exactly the old Edge --app window.
APP_WINDOW = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import plat  # noqa: E402  (Windows / Linux differences)
VENDOR = os.path.join(HERE, "vendor")     # Linux package: pywebview and its pure-Python helpers, the tested versions
if not plat.WIN and os.path.isdir(VENDOR):
    sys.path.insert(1, VENDOR)
if plat.WIN:
    import ctypes, ctypes.wintypes as wt
URL = f"http://127.0.0.1:{PORT}/"
TITLE = "Dispatcher"                      # must match <title> in index.html
ALLOWED = ("www.simbrief.com", "simbrief.com")
XP_HOST, XP_PORT = "127.0.0.1", 8086
MUTEX_NAME = "Local\\Dispatcher.SingleInstance"
DATA_DIR = plat.data_dir(HERE)
PROFILE = os.path.join(DATA_DIR, "window")
LOG_FILE = os.path.join(DATA_DIR, "dispatcher.log")
XPLANE_DIR = os.path.join(os.environ.get("ProgramFiles(x86)") or r"C:\Program Files (x86)", "Steam", "steamapps", "common", "X-Plane 12") if plat.WIN else \
    os.path.join(os.path.expanduser("~"), ".steam", "steam", "steamapps", "common", "X-Plane 12")   # else xplink.detect
import pilot  # noqa: E402  (who flies, where the files go)
PILOT = pilot.Pilot(os.path.join(DATA_DIR, "pilot.json"), os.path.join(HERE, "pilot.local.json"), DATA_DIR)
VERSION = "1.0.2"
CRASH_DIR = PILOT.crash_dir()                               # crash_watch.py writes only here
# "Start from where I am": on the ground within POS_RADIUS_NM of a network station, that
# station becomes the departure. False = old behaviour (the aircraft position is never read).
USE_SIM_POSITION = True
POS_RADIUS_NM = 5.0
import acars  # noqa: E402  (company ACARS over Hoppie)
import taximap  # noqa: E402  (live taxi map: apt.dat and Log_ATC.txt readers)
import xplink  # noqa: E402  (X-Plane settings, flight route sources)
import pluglink  # noqa: E402  (the Dispatcher plugin inside X-Plane)
import doctor  # noqa: E402  (troubleshooter)
import integrations  # noqa: E402  (the open channel for other programs: /api/v1, datarefs)
import update  # noqa: E402  (says when a newer version is in the program's own repository)
import oans  # noqa: E402  (ATC's taxi route on the aircraft's airport map: the OANS plugin's map file)
import selfcheck  # noqa: E402  (damaged data files, the program's own files, repairs that run by themselves)

if plat.WIN:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


LOG_MAX = 2 * 1024 * 1024


def log_trim():
    """At start: a log over 2 MB keeps its newest half as the file, the rest goes (one old copy, never a pile)."""
    try:
        if os.path.getsize(LOG_FILE) <= LOG_MAX:
            return
        with open(LOG_FILE, "rb") as f:
            f.seek(-LOG_MAX // 2, os.SEEK_END)
            tail = f.read()
        tail = tail[tail.find(b"\n") + 1:]
        with open(LOG_FILE + ".tmp", "wb") as f:
            f.write(tail)
        os.replace(LOG_FILE + ".tmp", LOG_FILE)
    except OSError:
        pass


def log(msg):
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


# ── Windows helpers ──────────────────────────────────────────────────────────
if plat.WIN:
    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wt.DWORD),
                    ("cntThreads", wt.DWORD), ("th32ParentProcessID", wt.DWORD),
                    ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD),
                    ("szExeFile", ctypes.c_wchar * 260)]


def process_running(exe_name=None):
    """Is that program (X-Plane unless named) running?"""
    exe_name = exe_name or plat.XP_EXE
    if not plat.WIN:
        return plat.proc_running_linux(exe_name)
    kernel32.CreateToolhelp32Snapshot.restype = wt.HANDLE
    snap = kernel32.CreateToolhelp32Snapshot(0x2, 0)
    if not snap or snap == wt.HANDLE(-1).value:
        return False
    try:
        e = PROCESSENTRY32W(); e.dwSize = ctypes.sizeof(e)
        ok = kernel32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            if e.szExeFile.lower() == exe_name.lower():
                return True
            ok = kernel32.Process32NextW(snap, ctypes.byref(e))
    finally:
        kernel32.CloseHandle(snap)
    return False


if plat.WIN:
    WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)


def find_app_windows():
    """Top-level Edge/Chrome windows titled exactly 'Dispatcher' (the app window;
    a browser tab would read 'Dispatcher - ... - Microsoft Edge'). Linux: none (see /app/focus)."""
    if not plat.WIN:
        return []
    found = []

    def cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n <= 0 or n > 200:
            return True
        buf = ctypes.create_unicode_buffer(n + 1); user32.GetWindowTextW(hwnd, buf, n + 1)
        cls = ctypes.create_unicode_buffer(128); user32.GetClassNameW(hwnd, cls, 128)
        # Edge --app window, or the app window (a WinForms form hosting WebView2)
        if buf.value == TITLE and (cls.value == "Chrome_WidgetWin_1" or cls.value.startswith("WindowsForms10.")):
            found.append(hwnd)
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return found


def focus_window(hwnd):
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)                 # SW_RESTORE
    else:
        user32.ShowWindow(hwnd, 5)                 # SW_SHOW
    if not user32.SetForegroundWindow(hwnd):
        # Foreground lock: a synthetic Alt tap lets this (user-launched) process hand focus over.
        user32.keybd_event(0x12, 0, 0, 0); user32.keybd_event(0x12, 0, 2, 0)
        user32.SetForegroundWindow(hwnd)
    user32.BringWindowToTop(hwnd)


# ── X-Plane web API ──────────────────────────────────────────────────────────
# Every name below was checked against Resources/plugins/DataRefs.txt of X-Plane
# 12.4.4; the API itself is asked again at runtime (resolve) before any is used.
REFS = {
    "pb":     "sim/flightmodel/controls/parkbrake",          # 0..1 (replacement of parking_brake_ratio)
    "pb_old": "sim/cockpit2/controls/parking_brake_ratio",    # still published, belt and braces
    "gs":     "sim/flightmodel/position/groundspeed",         # m/s
    "gnd":    "sim/flightmodel/failures/onground_any",        # 1 on the ground
    "bcn":    "sim/cockpit2/switches/beacon_on",              # 0/1
    "zt":     "sim/time/zulu_time_sec",                       # s since midnight Z
    "zd":     "sim/time/zulu_date_days",                      # day of year, Z
    "paused": "sim/time/paused",
    "board":  "SimLoadManager/boarding_done",                 # optional: gate for OUT only
    "slmPax": "SimLoadManager/pax_total",                     # optional: 0 = SimLoad has no flight set up, so no gate (11 Dec 2026)
    # audit against X-Plane's manuals and DataRefs.txt, 10 Dec 2026 (all optional):
    "replay": "sim/time/is_in_replay",                        # a replay is not a flight
    "crash":  "sim/flightmodel2/misc/has_crashed",
    "ft":     "sim/time/total_flight_time_sec",               # goes back when the flight is reset or reloaded
    "eng":    "sim/flightmodel2/engines/engine_is_burning_fuel",   # int[16]
}
SLOW = {"icao": "sim/aircraft/view/acf_ICAO", "tail": "sim/aircraft/view/acf_tailnum"}
OPTIONAL = {"board", "slmPax", "pb_old", "icao", "tail", "replay", "crash", "ft", "eng"}
# ── is the crew working in the cockpit? ──
# A switch going on, or two dials turned, at the departure stand while a release is open. Only names that are in
# X-Plane's DataRefs.txt or in the ToLiss plugin (checked 10 Dec 2026); an aircraft without one just lacks that sign.
CREW_ON = (("batt", "sim/cockpit2/electrical/battery_on"), ("batt", "AirbusFBW/BatOHPArray"),
           ("gpu", "sim/cockpit2/electrical/GPU_generator_on"), ("gpu", "AirbusFBW/ExtPowOHPArray"),
           ("apu", "sim/cockpit2/electrical/APU_starter_switch"), ("apu", "AirbusFBW/APUMaster"),
           ("irs", "AirbusFBW/ADIRUSwitchArray"), ("avionics", "sim/cockpit2/switches/avionics_power_on"),
           ("nav", "sim/cockpit2/switches/navigation_lights_on"), ("beacon", "sim/cockpit2/switches/beacon_on"),
           ("belts", "sim/cockpit2/switches/fasten_seat_belts"))
CREW_VOLTS = "sim/cockpit2/electrical/bus_volts"
CREW_DIAL = ("sim/cockpit2/radios/actuators/com1_frequency_hz_833", "sim/cockpit2/radios/actuators/transponder_code",
             "sim/cockpit2/autopilot/altitude_dial_ft", "sim/cockpit2/autopilot/heading_dial_deg_mag_pilot")
CREW_FLT = "toliss_airbus/init/flight_no"
CREW_LL = ("sim/flightmodel/position/latitude", "sim/flightmodel/position/longitude")
CREW_EVERY_S = 2.0
CREW_SETTLE_S = 30           # X-Plane and the aircraft set their own switches while a flight loads
CREW_NAMES = [n for _, n in CREW_ON] + [CREW_VOLTS, CREW_FLT] + list(CREW_DIAL) + list(CREW_LL)
LINK = pluglink.PluginLink()       # nothing until the plugin calls; then it answers before the web API does


class XPlane:
    """Talks to X-Plane on one keep-alive connection. Dataref IDs are session
    scoped, so they are resolved by name once per connection and dropped when
    X-Plane goes away."""

    def __init__(self):
        self.conn = None
        self.ids = {}
        self.missing = set()
        self.lock = threading.Lock()
        self.state = "unknown"
        self.detail = ""
        self.info = {}
        self.info_at = 0
        self.named = {}            # dataref name -> id, for read_named / write_named
        self.named_miss = {}       # dataref name -> time it was last not found
        self.down_until = 0        # X-Plane refused a connection: answer "down" at once until then

    def _forget_names(self):
        self.named.clear(); self.named_miss.clear()

    # Windows takes about 2 s to refuse a connection to a closed port. While X-Plane is not
    # running, every request handler that asks it something would wait that long, so after a
    # refused or timed-out connection the answer is "down" at once for DOWN_BACKOFF_S.
    # reachable() always tries for real (fresh connection) and clears the backoff.
    DOWN_BACKOFF_S = 10.0
    TIMEOUT = 2                # seconds, connect and read

    def _req(self, path):
        if time.time() < self.down_until:
            raise ConnectionRefusedError("X-Plane web API not answering (checked in the last 10 s)")
        if self.conn is None:
            self.conn = http.client.HTTPConnection(XP_HOST, XP_PORT, timeout=self.TIMEOUT)
        try:
            self.conn.request("GET", path, headers={"Accept": "application/json"})
            r = self.conn.getresponse()
            body = r.read()
        except Exception as e:
            try: self.conn.close()
            except Exception: pass
            self.conn = None
            if isinstance(e, OSError) and not isinstance(e, http.client.HTTPException):
                self.down_until = time.time() + self.DOWN_BACKOFF_S
            raise
        return r.status, body

    def raw(self, path):
        with self.lock:
            return self._req(path)

    def reachable(self):
        """True when the plugin is connected, or X-Plane's web API answers at all (any HTTP status). Uses
        a fresh connection each time, so an old keep-alive connection can never fake 'running'."""
        if LINK.fresh():
            return True
        conn = http.client.HTTPConnection(XP_HOST, XP_PORT, timeout=2)
        try:
            conn.request("GET", "/api/capabilities", headers={"Accept": "application/json"})
            conn.getresponse().read()
            self.down_until = 0
            return True
        except Exception:
            with self.lock:
                self._forget_names()
            return False
        finally:
            conn.close()

    # Named access for ACARS / Traffic Global. IDs cached per X-Plane session. A name that
    # is not found is asked again after NAME_RETRY_S: aircraft plugins (the ToLiss) create
    # their datarefs only once the aircraft has loaded, after the web API is already up.
    NAME_RETRY_S = 30

    def _named_id(self, name):
        if name in self.named:
            return self.named[name]
        missed = self.named_miss.get(name)
        if missed is not None and time.time() - missed < self.NAME_RETRY_S:
            return None
        st, body = self._req("/api/v2/datarefs?" + urllib.parse.urlencode({"filter[name]": name}))
        if st == 404:                      # name doesn't exist (yet): ask again after NAME_RETRY_S
            self.named_miss[name] = time.time()
            return None
        if st != 200:
            return None
        hit = next((d for d in json.loads(body or b"{}").get("data") or [] if d.get("name") == name), None)
        if not hit:
            self.named_miss[name] = time.time()
            return None
        self.named_miss.pop(name, None)
        self.named[name] = hit["id"]
        return hit["id"]

    def read_named(self, name):
        """Value of a dataref by name (byte arrays come back base64), or None."""
        v = LINK.read(name)
        if v is not pluglink.UNKNOWN:
            return v
        with self.lock:
            try:
                i = self._named_id(name)
                if i is None:
                    return None
                st, body = self._req(f"/api/v2/datarefs/{i}/value")
                if st == 404:
                    self.named.pop(name, None)
                    return None
                return json.loads(body).get("data") if st == 200 else None
            except Exception:
                self._forget_names()
                return None

    def read_set(self, names):
        """{name: value or None} for several names, in one go through the plugin when it is there."""
        got = LINK.read_many(names)
        return got if got is not pluglink.UNKNOWN else {n: self.read_named(n) for n in names}

    def write_named(self, name, value):
        """Write a dataref through the plugin, else PATCH it through the web API. True only when it was taken."""
        if isinstance(value, str) and LINK.write(name, value) is True:
            return True
        with self.lock:
            try:
                i = self._named_id(name)
                if i is None:
                    return False
                if self.conn is None:
                    self.conn = http.client.HTTPConnection(XP_HOST, XP_PORT, timeout=2)
                self.conn.request("PATCH", f"/api/v2/datarefs/{i}/value", body=json.dumps({"data": value}),
                                  headers={"Content-Type": "application/json", "Accept": "application/json"})
                r = self.conn.getresponse(); r.read()
                return r.status == 200
            except Exception:
                try: self.conn.close()
                except Exception: pass
                self.conn = None
                return False

    def _resolve(self, key, name):
        q = urllib.parse.urlencode({"filter[name]": name})
        st, body = self._req("/api/v2/datarefs?" + q)
        if st == 404:                      # X-Plane: "Dataref {name} doesn't exist" -> missing, not an API error
            self.missing.add(key)
            return
        if st != 200:
            raise RuntimeError(f"HTTP {st}")
        data = json.loads(body or b"{}").get("data") or []
        hit = next((d for d in data if d.get("name") == name), None)
        if hit:
            self.ids[key] = hit["id"]; self.missing.discard(key)
        else:
            self.missing.add(key)

    def _value(self, key):
        st, body = self._req(f"/api/v2/datarefs/{self.ids[key]}/value")
        if st == 404:                      # ID went stale (aircraft reload): resolve again
            self.ids.pop(key, None)
            return None
        if st != 200:
            raise RuntimeError(f"HTTP {st}")
        return json.loads(body).get("data")

    def _fail(self, err):
        self.ids.clear(); self.missing.clear(); self.info = {}
        if isinstance(err, (ConnectionRefusedError, socket.timeout, TimeoutError, OSError)) \
                and not isinstance(err, http.client.HTTPException):
            self.state = "api_off" if process_running() else "not_running"
        else:
            self.state = "error"
        self.detail = str(err)[:160]

    def _sample_link(self):
        """sample() from the plugin: the values, {} while no flight is loaded, None when it is not there."""
        got = LINK.read_many(list(REFS.values()) + list(SLOW.values()))
        if got is pluglink.UNKNOWN:
            return None
        v = {k: got[n] for k, n in REFS.items() if got[n] is not None}
        if not LINK.flight:
            self.state, self.detail = "no_flight", ""
            return {}
        need = [REFS[k] for k in REFS if k not in OPTIONAL and k not in v]
        if need:
            self.state, self.detail = "error", "X-Plane does not publish " + ", ".join(need)
            return {}
        self.info = {k: decode_bytes(got[n]) for k, n in SLOW.items()}
        self.state, self.detail = "connected", ""
        v["missing"] = sorted(n for k, n in REFS.items() if k not in v)
        return v

    def sample(self):
        """One reading of every flight-following dataref. Returns dict or None."""
        v = self._sample_link()
        if v is not None:
            return v or None
        with self.lock:
            try:
                for k, n in list(REFS.items()) + list(SLOW.items()):
                    if k not in self.ids and k not in self.missing:
                        self._resolve(k, n)
                need = [k for k in REFS if k not in OPTIONAL and k not in self.ids]
                if need:
                    # X-Plane answers 404 for every dataref until the first flight has loaded
                    # (main menu). Ask again on the next sample instead of giving up for the session.
                    self.missing.clear()
                    if len(need) == len([k for k in REFS if k not in OPTIONAL]):
                        self.state, self.detail = "no_flight", ""
                    else:
                        self.state = "error"
                        self.detail = "X-Plane does not publish " + ", ".join(REFS[k] for k in need)
                    return None
                v = {}
                for k in REFS:
                    if k in self.ids:
                        v[k] = self._value(k)
                if time.time() - self.info_at > 15:
                    self.info_at = time.time()
                    for k in SLOW:
                        if k in self.ids:
                            self.info[k] = decode_bytes(self._value(k))
                self.state, self.detail = "connected", ""
                v["missing"] = sorted(REFS[k] for k in self.missing if k in REFS)
                return v
            except Exception as e:
                self._fail(e)
                return None


# ── Where the aircraft is ("start from where I am") ─────────────────────────
POS_REFS = {"lat": "sim/flightmodel/position/latitude",       # degrees
            "lon": "sim/flightmodel/position/longitude",      # degrees
            "gnd": "sim/flightmodel/failures/onground_any"}   # 1 on the ground
EARTH_NM = 3440.065                                          # mean earth radius in NM


def gc_nm(lat1, lon1, lat2, lon2):
    """Great-circle distance in nautical miles."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * EARTH_NM * math.asin(min(1.0, math.sqrt(h)))


def nearest_station(lat, lon, stations, max_nm=POS_RADIUS_NM):
    """(icao, nm) of the closest station within max_nm, else None. stations: {icao: [lat, lon]}."""
    best = None
    for icao, ll in (stations or {}).items():
        try:
            d = gc_nm(lat, lon, float(ll[0]), float(ll[1]))
        except (TypeError, ValueError, IndexError):
            continue
        if d <= max_nm and (best is None or d < best[1]):
            best = (icao, d)
    return best


def sim_position(xp, running=None):
    """{"state": "ground"|"airborne", "lat", "lon"} from X-Plane, or {"state": "not_running"|"api_off"|"unknown"}."""
    v = {k: xp.read_named(n) for k, n in POS_REFS.items()}
    if any(not isinstance(x, (int, float)) for x in v.values()):
        # refused in the last few seconds: that answer stands (no second 2 s wait)
        if time.time() < getattr(xp, "down_until", 0) or not xp.reachable():
            return {"state": "api_off" if (running or (lambda: process_running()))() else "not_running"}
        return {"state": "unknown"}
    return {"state": "ground" if int(v["gnd"]) == 1 else "airborne", "lat": float(v["lat"]), "lon": float(v["lon"])}


def locate(pos, stations, enabled=None):
    """The answer for the page: where X-Plane says the aircraft is and the network station there (on the ground only)."""
    if not (USE_SIM_POSITION if enabled is None else enabled):
        return {"enabled": False}
    out = dict(pos, enabled=True, icao=None, nm=None)
    if pos.get("state") == "ground":
        hit = nearest_station(pos["lat"], pos["lon"], stations)
        if hit:
            out["icao"], out["nm"] = hit[0], round(hit[1], 2)
    return out


def decode_bytes(v):
    if isinstance(v, str):
        try:
            return base64.b64decode(v).split(b"\0")[0].decode("ascii", "ignore").strip()
        except Exception:
            return v.strip()
    return ""


# ── Flight following (OOOI) ──────────────────────────────────────────────────
HOLD = 3          # consecutive one-second samples a condition must hold
MOVE = 0.5        # m/s (~1 kt): the aircraft is moving
STOP = 0.3        # m/s: the aircraft has stopped
# IN is the moment the parking brake is set at the stand. X-Plane's aircraft manuals set the brake BEFORE the
# engines are cut, and a crew holding on a taxiway sets it too. So the brake time is noted, and becomes IN once
# the engines or the beacon are off, or after PARKED_S with neither. (Switch: inEngines.)
PARKED_S = 600


class Follower:
    """OUT / OFF / ON / IN from X-Plane's own datarefs. Runs in the server (not
    the page) so a minimised window, whose timers Chromium throttles, cannot
    miss an event. Polls about once a second, only while a release is armed."""

    EVENTS = ("out", "off", "on", "in")

    def __init__(self, xp):
        self.xp = xp
        self.lock = threading.Lock()
        self.armed = None          # release info dict from the page
        self.times = {}            # event -> {"z": "HH:MM", "sim": epoch_s, "wall": epoch_s}
        self.skip_gate = False
        self.cand = None           # (event, count, first_sample)
        self.brake = None          # first sample with the parking brake set after landing
        self.last_ft = None        # total flight time of the last sample
        self.flown = True          # airborne since the flight was last reset
        self.live = {}
        self.last_poll = 0
        self.crew = None           # {"at": epoch, "by": sign}: the crew is at work in the cockpit
        self.crew_base = None      # the cockpit as it was; a change from here is a sign
        self.crew_old = set()      # signs that were there before: the plan in an old log, or set aside by the pilot
        self.crew_new = True       # the next look is the first one for this release
        self.crew_at = 0
        self.atc_id = lambda: None # id of the plan filed with X-Plane's ATC for this leg, set further down
        self.wake = threading.Event()
        threading.Thread(target=self.run, daemon=True).start()

    # page-facing
    def arm(self, rel):
        with self.lock:
            same = self.armed and self.armed.get("id") == rel.get("id")
            self.armed = rel
            if not same:
                self.times = {k: v for k, v in (rel.get("times") or {}).items() if k in self.EVENTS and v}
                self.skip_gate = bool(rel.get("skipGate"))
                self.cand = self.brake = self.last_ft = None
                self.flown = True
                c = rel.get("crew")
                self.crew = {"at": c.get("at"), "by": str(c.get("by"))[:12]} if isinstance(c, dict) else None
                self.crew_base, self.crew_old, self.crew_new = None, set(), True
        self.wake.set()

    # ── crew aboard ──
    def crew_sign(self, by, at=None):
        """The crew does something only a crew does. Counts at the gate only; the first sign stands."""
        if not feature("crewSeat"):
            return
        with self.lock:
            if self.armed and self.crew is None and self.phase() == "gate":
                self.crew = {"at": round(at or time.time()), "by": by}
                log(f"crew aboard ({by})  release {self.armed.get('id')}")

    def crew_reset(self):
        """Change flight: the cockpit as it is now is the new start; only something new counts."""
        with self.lock:
            self.crew = self.crew_base = None
            self.crew_old, self.crew_new = set(), True

    @staticmethod
    def crew_view(raw):
        """The readings as signs: {"on": {sign: how many are on}, "dial": {...}, "flt": text}."""
        on = {}
        for by, n in CREW_ON:
            v = raw.get(n)
            v = v if isinstance(v, list) else [v]
            on[by] = on.get(by, 0) + sum(1 for x in v if isinstance(x, (int, float)) and x > 0)
        v = raw.get(CREW_VOLTS)
        on["power"] = int(isinstance(v, list) and any(isinstance(x, (int, float)) and x > 20 for x in v))
        flt = raw.get(CREW_FLT)
        return {"on": on, "dial": {n: round(raw[n]) for n in CREW_DIAL if isinstance(raw.get(n), (int, float))},
                "flt": decode_bytes(flt).strip().upper() if isinstance(flt, str) else ""}

    def crew_step(self, raw, live, ft, eng, atc=None):
        """One look at the cockpit (the caller holds the lock). Returns the sign seen, or None."""
        rel = self.armed or {}
        if live.get("replay") or live.get("crashed") or live.get("paused"):
            return None
        if self.crew_new:
            self.crew_new = False
            self.crew_old.add("flt")            # a flight number already typed is the last flight's
            if atc:
                self.crew_old.add(atc)           # the log was there before the release
        elif atc and atc not in self.crew_old:
            return "atc"
        ll, la, lo = rel.get("depLL"), raw.get(CREW_LL[0]), raw.get(CREW_LL[1])
        if not live.get("onGround") or not isinstance(la, (int, float)) or not isinstance(lo, (int, float)) or \
           (isinstance(ll, list) and len(ll) == 2 and gc_nm(la, lo, ll[0], ll[1]) > POS_RADIUS_NM):
            self.crew_base = None                # not at the departure: nothing here belongs to this flight
            return None
        v = self.crew_view(raw)
        v["on"]["eng"] = sum(1 for x in eng if x) if isinstance(eng, list) else 0
        cs = str(rel.get("cs") or "").upper()
        match = bool(cs) and v["flt"] == cs
        if not match:
            self.crew_old.discard("flt")
        elif "flt" not in self.crew_old:
            return "flt"
        base = self.crew_base
        if base is None or (isinstance(ft, (int, float)) and ft < CREW_SETTLE_S):
            self.crew_base = v                   # the flight has just loaded: this is how it starts
            return None
        for by, n in v["on"].items():
            if n > base["on"].get(by, 0):
                return by
            base["on"][by] = n                   # switched off: on again counts
        if sum(1 for n, x in v["dial"].items() if n in base["dial"] and base["dial"][n] != x) >= 2:
            return "dial"
        for n, x in v["dial"].items():
            base["dial"].setdefault(n, x)
        return None

    def crew_look(self):
        """Is it time for a look? Only at the gate, with a release open and nothing seen yet."""
        return self.crew is None and self.phase() == "gate" and time.time() - self.crew_at >= CREW_EVERY_S \
            and feature("crewSeat")

    def disarm(self, rid=None):
        with self.lock:
            if rid is None or (self.armed and self.armed.get("id") == rid):
                self.armed = None; self.times = {}; self.cand = self.brake = None; self.live = {}
                self.crew = self.crew_base = None; self.crew_old = set(); self.crew_new = True

    def reset(self):
        with self.lock:
            self.times = {}; self.cand = self.brake = None; self.flown = True

    def set_skip_gate(self):
        with self.lock:
            self.skip_gate = True

    def phase(self):
        for e in reversed(self.EVENTS):
            if e in self.times:
                return e
        return "gate"

    def snapshot(self):
        with self.lock:
            dest = str((self.armed or {}).get("dest") or "").upper()
            snap = {
                "xp": {"state": self.xp.state, "detail": self.xp.detail, "aircraft": self.xp.info.get("icao", ""),
                       "tail": self.xp.info.get("tail", ""), "polledAt": self.last_poll},
                "armed": self.armed.get("id") if self.armed else None,
                "phase": self.phase(), "times": dict(self.times), "live": dict(self.live),
                "skipGate": self.skip_gate, "crew": dict(self.crew) if self.crew else None,
            }
        on = snap["times"].get("on")                     # read outside the lock: a file is touched
        snap["landing"] = touchdown_for(on.get("wall")) if isinstance(on, dict) else None
        if isinstance(on, dict):
            snap["landing"] = landing_place(snap["landing"], dest)
        return snap

    # loop
    def run(self):
        while True:
            if self.armed is None or "in" in self.times:
                self.wake.wait(); self.wake.clear()
                continue
            t0 = time.time()
            v = self.xp.sample()
            self.last_poll = t0
            raw = atc = by = None
            if v is None:
                self.crew_base = None            # X-Plane is gone: the next cockpit is another one
            elif self.crew_look():
                raw, atc, self.crew_at = self.xp.read_set(CREW_NAMES), self.atc_id(), t0
            with self.lock:
                if self.armed is not None:
                    self.step(v, t0)
                    if raw is not None:
                        by = self.crew_step(raw, self.live, v.get("ft"), v.get("eng"), atc)
            if by:
                self.crew_sign(by, t0)
            time.sleep(max(0.05, 1.0 - (time.time() - t0)))

    def step(self, v, wall):
        if v is None:
            self.live = {}; self.cand = self.brake = None
            return
        pb = max(float(v.get("pb") or 0), float(v.get("pb_old") or 0))
        gs = float(v.get("gs") or 0)
        gnd = int(v.get("gnd") or 0) == 1
        bcn = int(v.get("bcn") or 0) == 1
        board = v.get("board")
        paused = int(v.get("paused") or 0) == 1
        zt, zd = float(v.get("zt") or 0), int(v.get("zd") or 0)
        yr = time.gmtime(wall).tm_year
        sim_epoch = calendar.timegm((yr, 1, 1, 0, 0, 0)) + zd * 86400 + zt
        hh, mm = int(zt // 3600) % 24, int(zt % 3600 // 60)
        ph = self.phase()
        planned = v.get("slmPax")
        gated = (board is not None and int(board) != 1 and not (isinstance(planned, (int, float)) and planned <= 0)
                 and not self.skip_gate and feature("boardHold"))
        self.live = {"pb": round(pb, 2), "gsKt": round(gs * 1.943844, 1), "onGround": gnd, "beacon": bcn,
                     "boarding": None if board is None else int(board) == 1, "gated": gated and ph == "gate",
                     "paused": paused, "zulu": f"{hh:02d}:{mm:02d}:{int(zt % 60):02d}", "simEpoch": round(sim_epoch),
                     "replay": int(v.get("replay") or 0) == 1, "crashed": int(v.get("crash") or 0) == 1,
                     "waitEng": False, "missing": v.get("missing", [])}
        if self.live["replay"] or self.live["crashed"]:
            self.cand = self.brake = None        # neither a replay nor a wreck is a landing
            return
        ft = v.get("ft")
        if isinstance(ft, (int, float)):
            if self.last_ft is not None and ft < self.last_ft - 1:
                # flight reset, or another situation loaded: standing on the ground now is not a touchdown
                self.cand = self.brake = None
                self.flown = False
                self.crew_base = None
                log("flight reset in X-Plane")
            self.last_ft = ft
        if not gnd:
            self.flown = True
        if paused:
            return
        want = None
        if ph == "gate":
            if not gnd:
                want = "off"                     # joined airborne: OUT was missed
            elif not gated and pb < 0.5 and gs > MOVE and (bcn or gs > 2.5):
                want = "out"
        elif ph == "out":
            if not gnd and gs > 20:
                want = "off"
        elif ph == "off":
            if gnd and self.flown:
                want = "on"
        sample = {"z": f"{hh:02d}:{mm:02d}", "sim": round(sim_epoch), "wall": round(wall), "zt": round(zt)}
        if ph == "on":
            if pb > 0.5 and gnd and gs < STOP:
                self.brake = self.brake or sample
            elif pb < 0.5 or gs > MOVE:
                self.brake = None
            if gnd and gs < STOP and (pb > 0.5 or not bcn):
                eng = v.get("eng")
                running = feature("inEngines") and isinstance(eng, list) and any(eng)
                if bcn and running and self.brake and sim_epoch - self.brake["sim"] < PARKED_S:
                    self.live["waitEng"] = True
                else:
                    want = "in"
                    sample = self.brake or sample
        if want is None:
            self.cand = None
            return
        if self.cand and self.cand[0] == want:
            self.cand = (want, self.cand[1] + 1, self.cand[2])
        else:
            self.cand = (want, 1, sample)
        if self.cand[1] >= HOLD:
            self.times[want] = self.cand[2]
            log(f"{want.upper()} {self.cand[2]['z']}Z  release {self.armed.get('id')}")
            if want in ("off", "in"):
                atc_mark(want)                   # taxi map: routes logged before this are finished
            self.cand = None


XP = XPlane()
FOLLOW = Follower(XP)


def feature(key):
    """An on/off switch (acars.FEATURES / acars.json)."""
    return bool((acars.FEATURES if ACARS is None else ACARS.features()).get(key, True))


# ── Touchdown rate (FlyWithLua ACD_touchdown.lua) ───────────────────────────────
# The script appends one JSON line per landing to X-Plane 12\Output\acd_touchdowns.jsonl;
# "wall" is the real UTC epoch second of first wheel contact, "fpm" the sink rate (negative).
# Read only here. The ON sample is the first of HOLD one-second ground samples, so contact
# comes before it (several seconds before after a bounce); a little after allows for rounding.
TOUCHDOWN_FILE = os.path.join(XPLANE_DIR, "Output", "acd_touchdowns.jsonl")
TOUCHDOWN_BEFORE_ON_S = 120
TOUCHDOWN_AFTER_ON_S = 15
TOUCHDOWN_TAIL_BYTES = 65536        # about 250 landings: only the end of the file is read
_TD_CACHE = {"key": None, "rows": []}
_TD_LOCK = threading.Lock()


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def touchdown_rows(path=None):
    """Valid lines of the touchdown file (dicts with a numeric "wall" and an integer "fpm"),
    cached by size and mtime. A half-written last line is skipped and read on the next change."""
    p = path or TOUCHDOWN_FILE
    try:
        st = os.stat(p)
    except OSError:
        return []
    key = (p, st.st_size, st.st_mtime_ns)
    with _TD_LOCK:
        if _TD_CACHE["key"] == key:
            return _TD_CACHE["rows"]
    try:
        with open(p, "rb") as fh:
            if st.st_size > TOUCHDOWN_TAIL_BYTES:
                fh.seek(st.st_size - TOUCHDOWN_TAIL_BYTES)
                fh.readline()                                # drop the partial first line
            data = fh.read()
    except OSError:
        return []
    rows = []
    for line in data.decode("utf-8", "replace").splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict) and _is_num(r.get("wall")) and isinstance(r.get("fpm"), int) \
                and not isinstance(r.get("fpm"), bool):
            rows.append(r)
    with _TD_LOCK:
        _TD_CACHE["key"], _TD_CACHE["rows"] = key, rows
    return rows


def touchdown_for(on_wall, path=None):
    """The landing behind an ON logged at real time on_wall: the latest touchdown line that is
    not a go-around and not marked ok=false, with contact from TOUCHDOWN_BEFORE_ON_S before ON to
    TOUCHDOWN_AFTER_ON_S after it, as {fpm, g, bounces, wall} plus the script's lat, lon, hdg
    (true), pitch, roll, ias and gsKt at contact where the line has them (else None);
    None if there is none."""
    if not _is_num(on_wall):
        return None
    best = None
    for r in touchdown_rows(path):
        if r.get("goAround") is True or r.get("ok") is False:
            continue
        if on_wall - TOUCHDOWN_BEFORE_ON_S <= r["wall"] <= on_wall + TOUCHDOWN_AFTER_ON_S:
            if best is None or r["wall"] >= best["wall"]:
                best = r
    if best is None:
        return None
    g, b = best.get("g"), best.get("bounces")
    out = {"fpm": best["fpm"], "g": round(float(g), 2) if _is_num(g) else None,
           "bounces": b if isinstance(b, int) and not isinstance(b, bool) and b >= 0 else 0,
           "wall": best["wall"]}
    for k in ("lat", "lon", "hdg", "pitch", "roll", "ias", "gsKt"):
        v = best.get(k)
        out[k] = float(v) if _is_num(v) and math.isfinite(float(v)) else None
    return out


def landing_place(landing, dest):
    """The landing with where it touched down on the destination's runway (landing report,
    8 Dec 2026): "rwy", "pastM", "offM", "alignDeg" from taximap.touchdown_geometry, all None
    until the airport is read (asking for it starts the read, so it is ready long before IN) or
    when the touchdown was not on a destination runway (a diversion)."""
    geo = None
    if dest and re.fullmatch(r"[A-Z0-9]{3,4}", dest):
        st, ap = AIRPORTS.get(dest)                        # never blocks: "building" the first time
        if landing and st == "ready" and isinstance(ap, dict):
            geo = taximap.touchdown_geometry(ap.get("runways"), landing.get("lat"), landing.get("lon"), landing.get("hdg"))
    if not landing:
        return None
    out = dict(landing)
    for k in ("rwy", "pastM", "offM", "alignDeg"):
        out[k] = geo.get(k) if geo else None
    return out


# ── Live taxi map (read only): /airport/<ICAO>, /atc/taxi, /xp/live ─────────────
# Switch "taxiMap" lives with the page's other switches (acars.FEATURES / acars.json); off = 404 {"off": true}.
class LiveXPlane(XPlane):
    """The map's own X-Plane connection, never the flight-following one. A 1 s timeout keeps
    /xp/live under 2 s when X-Plane is closed (Windows needs ~2 s to refuse a closed port)."""
    TIMEOUT = 1.0


LIVE_XP = LiveXPlane()
LIVE_REFS = {"lat": "sim/flightmodel/position/latitude", "lon": "sim/flightmodel/position/longitude",
             "hdg": "sim/flightmodel/position/true_psi",            # true heading, degrees
             "gs": "sim/flightmodel/position/groundspeed",          # m/s
             "gnd": "sim/flightmodel/failures/onground_any",
             # airborne globe map: altitude, and the sim's own clock for the day/night line
             # (names checked in X-Plane 12 Resources/plugins/DataRefs.txt, 8 Dec 2026)
             "alt": "sim/flightmodel/position/elevation",           # m MSL
             "zsec": "sim/time/zulu_time_sec",                       # s since 00:00Z
             "doy": "sim/time/zulu_date_days"}                      # days since 1 Jan
# ── airborne globe map: NASA Blue Marble NG (Dec 2004) + Black Marble 2016 imagery, Natural Earth labels,
# all in the globe folder. Only these names are served; nothing else in that folder or outside it.
GLOBE_DIR = os.path.join(HERE, "globe")
GLOBE_NAME = re.compile(r"^(?:day_4k|night_4k|day_[0-7]_(?:1[0-5]|[0-9]))\.jpg$|^labels\.json$")


def globe_file(name, base=None):
    """Absolute path of a globe asset, or None when the name is not one of ours or the file is missing."""
    if not isinstance(name, str) or not GLOBE_NAME.fullmatch(name):
        return None
    p = os.path.join(base or GLOBE_DIR, name)
    return p if os.path.isfile(p) else None


LIVE_TTL_S = 0.2              # one reading serves every client for 200 ms: at most 5 readings a second
LIVE_WS = True                # live feed over X-Plane's WebSocket (see LiveFeed); False = the REST reads exactly as before 8 Dec 2026
MS_TO_KT = 1.943844           # 1 kt = 0.514444 m/s
LIVE_CACHE = {"at": 0, "v": None}
LIVE_LOCK = threading.Lock()
AIRPORTS = taximap.AirportCache(lambda: XPLANE_DIR, lambda: os.path.join(DATA_DIR, "airports"), lambda m: log(m))
ATC_TAXI = taximap.TaxiRouteCache(lambda: os.path.join(XPLANE_DIR, "Log_ATC.txt"))
ATC_MARKS_LOCK = threading.Lock()


def _atc_marks_path():
    return os.path.join(DATA_DIR, "atc_marks.json")


def _atc_log_size():
    try:
        return os.path.getsize(os.path.join(XPLANE_DIR, "Log_ATC.txt"))
    except OSError:
        return 0


def _atc_marks_load():
    try:
        with open(_atc_marks_path(), encoding="utf-8") as fh:
            m = json.load(fh)
        return m if isinstance(m, dict) else {}
    except (OSError, ValueError):
        return {}


def _atc_marks_save(m):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = _atc_marks_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(m, fh)
    os.replace(tmp, _atc_marks_path())


def atc_mark(event):
    """Flight following logged OFF or IN: store Log_ATC.txt's size now, with the file's session
    (its creation time). A route block that starts before it is finished (OFF: departure routes,
    IN: arrival routes with a gate)."""
    try:
        with ATC_MARKS_LOCK:
            m = _atc_marks_load()
            m[event], m[event + "At"] = _atc_log_size(), round(time.time())
            m[event + "Sess"] = acars.log_atc_session(XPLANE_DIR)
            _atc_marks_save(m)
    except OSError as e:
        log(f"taxi map: {event} mark not stored ({e})")


def atc_taxi_view():
    """/atc/taxi: the newest p=0 route plus "done". Same session rule as acars.atc_gate: a mark
    from another X-Plane session (Log_ATC.txt's creation time differs, or none was stored) or a
    stored size larger than the file means X-Plane restarted, so that mark is reset."""
    r = ATC_TAXI.get()
    size = _atc_log_size()
    sess = acars.log_atc_session(XPLANE_DIR)
    with ATC_MARKS_LOCK:
        m = _atc_marks_load()
        stale = [k for k in ("off", "in") if isinstance(m.get(k), int) and
                 (m[k] > size or sess is None or m.get(k + "Sess") != sess)]
        for k in stale:
            m[k] = None
        if stale:
            try:
                _atc_marks_save(m)
            except OSError:
                pass
    if r.get("none"):
        return r
    mark = m.get("in") if r.get("gate") else m.get("off")
    return dict(r, done=isinstance(mark, int) and r["seq"] < mark)


def taxi_map_on():
    if ACARS is not None:
        return bool(ACARS.features().get("taxiMap", True))
    return bool(acars.FEATURES.get("taxiMap", True))


# ── ATC taxi route for the ToLiss OANS plugin (ND) ─────────────────────────────
# The plugin's map_engine.lua (ACD_ROUTE block) reads acd_route.txt beside itself about once a
# second: "lat lon" per waypoint, then "END <runway or gate>". Empty file = nothing drawn.
# Switch "oansRoute" (acars.FEATURES / acars.json). The only file written in the X-Plane folder.
OANS_SUB = os.path.join("plugins", "00_ToLissOANS", "assets", "a350")
OANS_FILE = "acd_route.txt"


def oans_content(view):
    """acd_route.txt text for an atc_taxi_view(): the route not yet done, else ""."""
    if not isinstance(view, dict) or view.get("none") or view.get("done") or not view.get("wpts"):
        return ""
    label = str(view.get("gate") or view.get("runway") or "")[:8].strip()
    lines = ["%.6f %.6f" % (float(p["lat"]), float(p["lon"])) for p in view["wpts"]]
    return "\n".join(lines + ["END " + label if label else "END"]) + "\n"


def oans_on():
    if ACARS is not None:
        return bool(ACARS.features().get("oansRoute", True))
    return bool(acars.FEATURES.get("oansRoute", True))


class OansRoute:
    """Every `interval` s: writes oans_content() into every Aircraft\\*\\plugins\\00_ToLissOANS\\assets\\a350\\
    (folder list refreshed every 60 s), only when the text changed; .tmp + os.replace. A file the
    plugin holds open is kept and retried next cycle (logged at most once a minute)."""
    GLOB_S, LOG_S = 60.0, 60.0

    def __init__(self, xdir_fn, view_fn, flag_fn, log_fn):
        self.xdir_fn, self.view_fn, self.flag_fn, self.log_fn = xdir_fn, view_fn, flag_fn, log_fn
        self.dirs, self.globbed_at, self.logged_at = [], None, -1e18
        self.written = {}                       # folder -> text last written (or found) there
        self.lock = threading.Lock()
        self.halt = threading.Event()
        self.thread = None

    def _targets(self, now):
        if self.globbed_at is None or now - self.globbed_at >= self.GLOB_S:
            self.globbed_at = now
            self.dirs = oans.folders(self.xdir_fn())          # aircraft folders up to three deep
        return self.dirs

    def _write(self, d, text, now):
        path = os.path.join(d, OANS_FILE)
        if d not in self.written:               # first sight: what is there already counts
            try:
                with open(path, "rb") as fh:
                    self.written[d] = fh.read().decode("utf-8", "replace")
            except OSError:
                self.written[d] = None
        if self.written[d] == text:
            return
        tmp = path + ".tmp"
        try:
            with open(tmp, "wb") as fh:
                fh.write(text.encode("ascii"))
            os.replace(tmp, path)
            self.written[d] = text
        except OSError as e:
            try:
                os.remove(tmp)
            except OSError:
                pass
            if now - self.logged_at >= self.LOG_S:
                self.logged_at = now
                self.log_fn(f"OANS route: {path} not written ({e}); retrying")

    def write_all(self, text, now=None):
        now = time.time() if now is None else now
        with self.lock:
            for d in self._targets(now):
                self._write(d, text, now)

    def step(self, now=None):
        now = time.time() if now is None else now
        try:
            text = oans_content(self.view_fn()) if self.flag_fn() else ""
        except Exception as e:                   # a bad Log_ATC.txt read never stops the loop
            text = ""
            if now - self.logged_at >= self.LOG_S:
                self.logged_at = now
                self.log_fn(f"OANS route: no route ({type(e).__name__}: {e})")
        self.write_all(text, now)

    def _run(self, interval):
        while not self.halt.wait(interval):
            if self.halt.is_set():
                break
            try:
                self.step()
            except Exception as e:
                self.log_fn(f"OANS route: cycle failed ({type(e).__name__}: {e})")

    def start(self, interval=2.0):
        """Empty file at start (no stale route survives a restart), then the background loop."""
        self.write_all("")
        self.halt.clear()
        self.thread = threading.Thread(target=self._run, args=(interval,), daemon=True)
        self.thread.start()

    def stop(self):
        """Shutdown: end the loop, then leave an empty file behind."""
        self.halt.set()
        if self.thread is not None:
            self.thread.join(5)
        self.write_all("")


OANS_ROUTE = True             # master switch for the writer thread; the page's "oansRoute" switch empties the file
OANS = OansRoute(lambda: XPLANE_DIR, lambda: atc_taxi_view(), oans_on, lambda m: log(m))


# ── /xp/live: one consistent sample per update (8 Dec 2026) ─────────────────
# X-Plane's WebSocket API (developer.x-plane.com/article/x-plane-web-api, checked 8 Dec 2026):
# ws://<host>:8086/api/v3, "dataref_subscribe_values" with REST dataref ids; the sim then pushes
# "dataref_update_values" (currently 10 Hz) holding only the datarefs that changed since the last
# message (the first one holds all). Every message is merged into one state and stamped once on
# receipt, so lat and lon always come from the same update. The socket runs in its own thread with
# its own REST connection (never LIVE_XP, never flight following), starts on the first /xp/live,
# and closes after LIVE_WS_IDLE_S without one: no request at all while nobody asks.
LIVE_WS_IDLE_S = 15.0         # no /xp/live for this long: unsubscribe, close, ask X-Plane nothing
LIVE_WS_STALE_S = 3.0         # newest update older than this (paused sim, hung socket): REST answers
LIVE_WS_SILENT_S = 10.0       # nothing at all from the socket for this long: reconnect
LIVE_SLOW_S = 1.0             # REST fallback: alt, zsec, doy at most once a second
LIVE_SLOW = {"at": 0, "v": {}}


def _live_out(v, t):
    """The /xp/live answer from one set of values (same fields and meaning as before)."""
    num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
    return {"ok": True, "lat": v["lat"], "lon": v["lon"],
            "hdg": round(float(v["hdg"]), 1) if num(v.get("hdg")) else None,
            "gs_kt": round(float(v["gs"]) * MS_TO_KT, 1) if num(v.get("gs")) else None,
            "ground": bool(v["gnd"]) if num(v.get("gnd")) else None, "t": round(t, 3),
            "alt_ft": round(float(v["alt"]) * 3.28084) if num(v.get("alt")) else None,
            "zsec": round(float(v["zsec"]), 1) if num(v.get("zsec")) else None,
            "doy": int(v["doy"]) if num(v.get("doy")) else None}


class WsClient:
    """Minimal RFC 6455 client (standard library only): text frames out (masked), text frames in,
    ping answered, close honoured. recv() returns None on a read timeout without losing data."""
    GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

    def __init__(self, host, port, path, timeout=1.0):
        import base64, hashlib
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.buf = b""
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\n"
                           f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        end = time.time() + max(2.0, timeout)
        while b"\r\n\r\n" not in self.buf:
            if time.time() > end:
                raise ConnectionError("WebSocket handshake timed out")
            try:
                chunk = self.sock.recv(4096)
            except socket.timeout:
                continue
            if not chunk:
                raise ConnectionError("WebSocket handshake: connection closed")
            self.buf += chunk
        head, self.buf = self.buf.split(b"\r\n\r\n", 1)
        lines = head.decode("latin-1").split("\r\n")
        if " 101 " not in lines[0] + " ":
            raise ConnectionError("WebSocket handshake refused: " + lines[0][:80])
        hdr = {l.split(":", 1)[0].strip().lower(): l.split(":", 1)[1].strip() for l in lines[1:] if ":" in l}
        want = base64.b64encode(hashlib.sha1((key + self.GUID).encode()).digest()).decode()
        if hdr.get("sec-websocket-accept") != want:
            raise ConnectionError("WebSocket handshake: bad Sec-WebSocket-Accept")
        self.parts = []

    def _send(self, op, data):
        n = len(data)
        head = bytes([0x80 | op])
        head += bytes([0x80 | n]) if n < 126 else (bytes([0x80 | 126]) + n.to_bytes(2, "big") if n < 65536
                                                    else bytes([0x80 | 127]) + n.to_bytes(8, "big"))
        mask = os.urandom(4)
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def send_text(self, s):
        self._send(0x1, s.encode())

    def _frame(self):
        """One complete frame from the buffer: (fin, opcode, payload) or None."""
        b = self.buf
        if len(b) < 2:
            return None
        n, i = b[1] & 0x7F, 2
        if n == 126:
            if len(b) < 4: return None
            n, i = int.from_bytes(b[2:4], "big"), 4
        elif n == 127:
            if len(b) < 10: return None
            n, i = int.from_bytes(b[2:10], "big"), 10
        mask = None
        if b[1] & 0x80:
            if len(b) < i + 4: return None
            mask, i = b[i:i + 4], i + 4
        if len(b) < i + n:
            return None
        p = b[i:i + n]
        if mask:
            p = bytes(x ^ mask[k % 4] for k, x in enumerate(p))
        self.buf = b[i + n:]
        return bool(b[0] & 0x80), b[0] & 0x0F, p

    def recv(self):
        """The next text message, or None after one read timeout (partial data stays buffered)."""
        while True:
            f = self._frame()
            if f is None:
                try:
                    chunk = self.sock.recv(65536)
                except socket.timeout:
                    return None
                if not chunk:
                    raise ConnectionError("WebSocket closed by X-Plane")
                self.buf += chunk
                continue
            fin, op, p = f
            if op == 0x9:
                self._send(0xA, p); continue
            if op == 0xA:
                continue
            if op == 0x8:
                raise ConnectionError("WebSocket close from X-Plane")
            if op in (0x1, 0x2, 0x0):
                self.parts.append(p)
                if fin:
                    msg, self.parts = b"".join(self.parts), []
                    return msg.decode("utf-8", "replace")

    def close(self):
        try:
            self._send(0x8, b"\x03\xe8")
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass


class LiveFeed:
    """Keeps the newest merged WebSocket state for /xp/live. touch() on every /xp/live (starts the
    thread when needed); latest() answers from memory, never blocking on X-Plane."""

    def __init__(self, refs, host=None, port=None, rest=None, idle_s=None, stale_s=None):
        self.refs = dict(refs)
        self.host, self.port = host, port          # None = XP_HOST / XP_PORT at connect time
        self.rest = rest or LiveXPlane()           # its own REST connection, for the dataref ids only
        self.idle_s, self.stale_s = idle_s, stale_s
        self.lock = threading.Lock()
        self.vals, self.t = {}, None
        self.asked = 0.0
        self.thread = None
        self.connected = False
        self.updates = 0                            # update messages taken (for tests and the rate report)
        self.sessions = 0                           # successful subscriptions (reconnects + 1)
        self.last_err = ""

    def touch(self):
        self.asked = time.time()
        with self.lock:
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._run, name="live-ws", daemon=True)
                self.thread.start()

    def latest(self):
        with self.lock:
            if not self.connected or self.t is None or "lat" not in self.vals or "lon" not in self.vals:
                return None
            if time.time() - self.t > (self.stale_s if self.stale_s is not None else LIVE_WS_STALE_S):
                return None
            return _live_out(self.vals, self.t)

    def _idle(self):
        return time.time() - self.asked > (self.idle_s if self.idle_s is not None else LIVE_WS_IDLE_S)

    def _run(self):
        wait = 1.0
        while not self._idle():
            try:
                self._session()
                wait = 1.0
            except Exception as e:
                self.last_err = f"{type(e).__name__}: {e}"[:160]
            with self.lock:
                self.connected = False
            if self._idle():
                break
            end = time.time() + wait
            while time.time() < end and not self._idle():
                time.sleep(0.1)
            wait = min(wait * 2, 8.0)

    def _ids(self):
        """{key: id} for every live dataref, one REST request (repeated filter[name] = OR)."""
        names = list(self.refs.values())
        self.rest.down_until = 0
        try:
            st, body = self.rest._req("/api/v2/datarefs?" + urllib.parse.urlencode([("filter[name]", n) for n in names]))
        finally:
            try: self.rest.conn.close()
            except Exception: pass
            self.rest.conn = None
        byname = {d.get("name"): d.get("id") for d in (json.loads(body or b"{}").get("data") or [])} if st == 200 else {}
        if st != 200:                    # one unknown name can fail the whole list: ask one by one
            self.rest._forget_names()
            for n in names:
                try:
                    i = self.rest._named_id(n)
                except Exception:
                    break
                if i is not None:
                    byname[n] = i
            try: self.rest.conn.close()
            except Exception: pass
            self.rest.conn = None
        return {k: byname[n] for k, n in self.refs.items() if byname.get(n) is not None}

    def _api_path(self):
        try:
            st, body = self.rest._req("/api/capabilities")
            vers = (json.loads(body or b"{}").get("api") or {}).get("versions") or [] if st == 200 else []
        except Exception:
            vers = []
        finally:
            try: self.rest.conn.close()
            except Exception: pass
            self.rest.conn = None
        for v in ("v3", "v2", "v1"):
            if v in vers:
                return "/api/" + v
        return "/api/v3"

    def _session(self):
        host, port = self.host or XP_HOST, self.port or XP_PORT
        self.rest.down_until = 0
        ids = self._ids()
        if "lat" not in ids or "lon" not in ids:
            raise RuntimeError("no position datarefs (no flight loaded)")
        path = self._api_path()
        ws = WsClient(host, port, path, timeout=1.0)
        try:
            key_of = {str(i): k for k, i in ids.items()}
            ws.send_text(json.dumps({"req_id": 1, "type": "dataref_subscribe_values",
                                     "params": {"datarefs": [{"id": i} for i in ids.values()]}}))
            heard = time.time()
            with self.lock:
                self.vals, self.t = {}, None
            self.sessions += 1
            while not self._idle():
                msg = ws.recv()
                now = time.time()
                if msg is None:
                    if now - heard > LIVE_WS_SILENT_S:
                        raise ConnectionError("no WebSocket message for %d s" % LIVE_WS_SILENT_S)
                    continue
                heard = now
                m = json.loads(msg)
                if m.get("type") == "result" and m.get("success") is False:
                    raise RuntimeError("subscribe refused: %s" % (m.get("error_message") or m.get("error_code")))
                if m.get("type") != "dataref_update_values":
                    continue
                got = {key_of[i.strip()]: v for i, v in (m.get("data") or {}).items() if i.strip() in key_of}
                if not got:
                    continue
                with self.lock:
                    self.vals.update(got)
                    self.t = now                          # stamped once, on receipt of this update
                    self.updates += 1
                    self.connected = True
            try:
                ws.send_text(json.dumps({"req_id": 2, "type": "dataref_unsubscribe_values", "params": {"datarefs": "all"}}))
            except Exception:
                pass
        finally:
            ws.close()


LIVE_FEED = LiveFeed(LIVE_REFS)
LIVE_SLOW_REFS = ("alt", "zsec", "doy")


def _xp_live_rest():
    """REST fallback while the WebSocket is not delivering: lat and lon read back to back with "t"
    stamped between them, heading/speed/ground next, alt/zsec/doy at most once a second."""
    num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
    with LIVE_LOCK:
        if LIVE_CACHE["v"] is not None and time.time() - LIVE_CACHE["at"] < LIVE_TTL_S:
            return LIVE_CACHE["v"]
        v = {"lat": LIVE_XP.read_named(LIVE_REFS["lat"])}
        t = time.time()
        v["lon"] = LIVE_XP.read_named(LIVE_REFS["lon"])
        if num(v["lat"]) and num(v["lon"]):
            for k in ("hdg", "gs", "gnd"):
                v[k] = LIVE_XP.read_named(LIVE_REFS[k])
            if time.time() - LIVE_SLOW["at"] >= LIVE_SLOW_S:
                LIVE_SLOW.update(at=time.time(), v={k: LIVE_XP.read_named(LIVE_REFS[k]) for k in LIVE_SLOW_REFS})
            v.update(LIVE_SLOW["v"])
            out = _live_out(v, t)
        elif time.time() < getattr(LIVE_XP, "down_until", 0):
            out = {"ok": False, "state": "api_off" if process_running() else "not_running"}
        else:
            out = {"ok": False, "state": "no_flight"}
        LIVE_CACHE.update(at=time.time(), v=out)
        return out


def xp_live():
    """{ok, lat, lon, hdg, gs_kt, ground, t, alt_ft, zsec, doy} or {ok: False, state}."""
    v = LINK.read_many(LIVE_REFS.values())                    # the plugin: ten times a second, no web API needed
    if v is not pluglink.UNKNOWN:
        v = {k: v[n] for k, n in LIVE_REFS.items()}
        return _live_out(v, LINK.at) if LINK.flight and v["lat"] is not None and v["lon"] is not None \
            else {"ok": False, "state": "no_flight"}
    if not LIVE_WS:
        return _xp_live_old()
    LIVE_FEED.touch()
    v = LIVE_FEED.latest()
    return v if v is not None else _xp_live_rest()




def _xp_live_old():
    """{ok, lat, lon, hdg, gs_kt, ground, t} or {ok: False, state}; cached LIVE_TTL_S."""
    num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
    with LIVE_LOCK:
        if LIVE_CACHE["v"] is not None and time.time() - LIVE_CACHE["at"] < LIVE_TTL_S:
            return LIVE_CACHE["v"]
        v = {k: LIVE_XP.read_named(n) for k, n in LIVE_REFS.items()}
        now = time.time()
        if num(v["lat"]) and num(v["lon"]):
            out = {"ok": True, "lat": v["lat"], "lon": v["lon"],
                   "hdg": round(float(v["hdg"]), 1) if num(v["hdg"]) else None,
                   "gs_kt": round(float(v["gs"]) * MS_TO_KT, 1) if num(v["gs"]) else None,
                   "ground": bool(v["gnd"]) if num(v["gnd"]) else None, "t": round(now, 3),
                   "alt_ft": round(float(v["alt"]) * 3.28084) if num(v["alt"]) else None,
                   "zsec": round(float(v["zsec"]), 1) if num(v["zsec"]) else None,
                   "doy": int(v["doy"]) if num(v["doy"]) else None}
        elif now < getattr(LIVE_XP, "down_until", 0):
            out = {"ok": False, "state": "api_off" if process_running() else "not_running"}
        else:
            out = {"ok": False, "state": "no_flight"}
        LIVE_CACHE.update(at=now, v=out)
        return out
# ── Load panel (10 Dec 2026): passengers, payload stations, fuel and CG, read only ──────────
# X-Plane's own names were checked in Resources/plugins/DataRefs.txt; SimLoad Manager's in its
# manual and plugin file; the ToLiss ones in its plugin file. A name that the loaded aircraft or
# plugin does not publish comes back None and the page falls back to the next source.
LOAD_PANEL = True             # False = /xp/load answers {"off": true}; the page then shows the booked load only
LOAD_TTL_S = 1.0              # one reading serves every client for a second
LOAD_STATIC_S = 30.0          # empty and maximum weight: they change only with the aircraft
LOAD_REFS = {"icao": "sim/aircraft/view/acf_ICAO",
             "stations": "sim/flightmodel/weight/m_stations",      # kg per payload station
             "fuel": "sim/flightmodel/weight/m_fuel",              # kg per tank
             "gross": "sim/flightmodel/weight/m_total",            # kg
             "cgM": "sim/flightmodel2/misc/cg_offset_z",           # m from the aircraft's reference CG, with fuel
             "cgMac": "sim/flightmodel2/misc/cg_offset_z_mac",     # % MAC, with fuel
             "gnd": "sim/flightmodel/failures/onground_any"}
LOAD_STATIC_REFS = {"empty": "sim/aircraft/weight/acf_m_empty", "max": "sim/aircraft/weight/acf_m_max"}   # kg
LOAD_SLM_REFS = {"total": "SimLoadManager/pax_total", "done": "SimLoadManager/pax_done",
                 "boarding": "SimLoadManager/boarding_active", "deboarding": "SimLoadManager/deboarding_active",
                 "boarded": "SimLoadManager/boarding_done", "deboarded": "SimLoadManager/deboarding_done",
                 "actual": "SimLoadManager/loadsheet/actual_pax",
                 "cargo": "SimLoadManager/cargo_total", "cargoFrac": "SimLoadManager/cargo_fraction"}   # kg planned, 0..1 loaded (names published by the plugin)
LOAD_TOLISS_REFS = {"pax": "AirbusFBW/NoPax", "cg": "AirbusFBW/CGLocationPercent"}
LOAD_XP = LiveXPlane()        # its own connection: a slow reading here never delays the map or the flight following
LOAD_LOCK = threading.Lock()
LOAD_CACHE = {"at": 0, "v": None}
LOAD_STATIC = {"at": 0, "icao": None, "v": {}}


def _load_num(x):
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) else None


def _load_list(x):
    return [round(_load_num(i) or 0.0, 1) for i in x] if isinstance(x, list) else None


def load_out(v, static, slm, tol):
    """The answer of /xp/load from raw dataref values (no X-Plane needed, so it can be tested)."""
    def n(x, d=1):
        return None if _load_num(x) is None else round(_load_num(x), d)
    out = {"ok": True, "icao": v.get("icao") or "", "stations": _load_list(v.get("stations")), "fuel": _load_list(v.get("fuel")),
           "gross": n(v.get("gross")), "cgM": n(v.get("cgM"), 3), "cgMac": n(v.get("cgMac"), 1),
           "ground": None if _load_num(v.get("gnd")) is None else bool(v["gnd"]),
           "empty": n(static.get("empty")), "max": n(static.get("max")), "slm": None, "toliss": None}
    if _load_num(slm.get("total")) is not None:
        out["slm"] = {k: int(_load_num(slm.get(k)) or 0) for k in LOAD_SLM_REFS if k not in ("cargo", "cargoFrac")}
        out["slm"].update(cargo=n(slm.get("cargo"), 0), cargoFrac=n(slm.get("cargoFrac"), 3))
    if _load_num(tol.get("pax")) is not None:
        out["toliss"] = {"pax": int(_load_num(tol["pax"])), "cg": n(tol.get("cg"), 1)}
    return out


def xp_load():
    """{ok, icao, stations, fuel, gross, empty, max, cgM, cgMac, ground, slm, toliss} or {ok: False, state}."""
    if not LOAD_PANEL or not feature("loadPanel"):
        return {"off": True}
    with LOAD_LOCK:
        if LOAD_CACHE["v"] is not None and time.time() - LOAD_CACHE["at"] < LOAD_TTL_S:
            return LOAD_CACHE["v"]
        gross = LOAD_XP.read_named(LOAD_REFS["gross"])
        if _load_num(gross) is None:
            down = time.time() < getattr(LOAD_XP, "down_until", 0)
            out = {"ok": False, "state": ("api_off" if process_running() else "not_running") if down else "no_flight"}
        else:
            v = {k: LOAD_XP.read_named(n) for k, n in LOAD_REFS.items() if k != "gross"}
            v["gross"] = gross
            v["icao"] = decode_bytes(v["icao"]) if v.get("icao") else ""
            if v["icao"] != LOAD_STATIC["icao"] or time.time() - LOAD_STATIC["at"] > LOAD_STATIC_S:
                LOAD_STATIC.update(at=time.time(), icao=v["icao"], v={k: LOAD_XP.read_named(n) for k, n in LOAD_STATIC_REFS.items()})
            out = load_out(v, LOAD_STATIC["v"], {k: LOAD_XP.read_named(n) for k, n in LOAD_SLM_REFS.items()},
                           {k: LOAD_XP.read_named(n) for k, n in LOAD_TOLISS_REFS.items()})
        LOAD_CACHE.update(at=time.time(), v=out)
        return out


# Created only when the real program starts (main), never on import: a test that imports
# this module must never get an ACARS engine running on the user's real config and log.
ACARS = None


# ── SimBrief ─────────────────────────────────────────────────────────────────
class _SimBriefOnly(urllib.request.HTTPRedirectHandler):
    """Follow redirects only while they stay on SimBrief over https."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        t = urllib.parse.urlparse(newurl)
        if t.scheme != "https" or t.hostname not in ALLOWED:
            raise urllib.error.HTTPError(newurl, 403, "Redirect away from SimBrief refused", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


SB_OPENER = urllib.request.build_opener(_SimBriefOnly)


SB_MAX = 32 * 1024 * 1024       # an OFP with everything is a few MB


def sb_fetch(url):
    """GET a SimBrief URL. Returns (status, body, headers). Raises ValueError for non-SimBrief."""
    t = urllib.parse.urlparse(url)
    if t.scheme != "https" or t.hostname not in ALLOWED:
        raise ValueError("Only SimBrief is allowed")
    req = urllib.request.Request(url, headers={"User-Agent": "Dispatcher/1.0"})
    try:
        with SB_OPENER.open(req, timeout=20) as r:
            body = r.read(SB_MAX + 1)
            if len(body) > SB_MAX:
                raise OSError("SimBrief's answer is too large")
            return r.status, body, r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read(SB_MAX) if e.fp else b"", e.headers


# ── FMS plan for X-Plane ─────────────────────────────────────────────────────
# The one place Dispatcher writes inside the X-Plane folder: SimBrief's X-Plane
# 11/12 .fms, under SimBrief's own filename, into Output\FMS plans. A same-named
# file with different bytes is kept as .bak first; nothing else there is touched.
FMS_DIR = os.path.join(XPLANE_DIR, "Output", "FMS plans")
FMS_NAME = re.compile(r"^[A-Za-z0-9_\-]{1,64}\.fms$")
FMS_LINK = re.compile(r"^[A-Za-z0-9_\-]{1,96}\.fms$")
FMS_LOCK = threading.Lock()


def save_fms(directory, link, fallback_name):
    if not FMS_LINK.match(link or ""):
        return {"ok": False, "error": "OFP has no X-Plane 11/12 flight plan link"}
    url = (directory or "").rstrip("/") + "/" + link
    try:
        st, body, hdr = sb_fetch(url)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:
        return {"ok": False, "error": "SimBrief download failed: " + str(e)[:120]}
    if st != 200 or not body:
        return {"ok": False, "error": f"SimBrief download failed (HTTP {st})"}
    if not body.lstrip().startswith((b"I", b"A")) or b"Version" not in body[:40]:
        return {"ok": False, "error": "SimBrief did not return an X-Plane .fms file"}
    name = hdr.get_filename() if hasattr(hdr, "get_filename") else None
    if not name or not FMS_NAME.match(name):
        name = fallback_name if FMS_NAME.match(fallback_name or "") else link
    if not os.path.isdir(FMS_DIR):
        if not xplink.is_xplane(XPLANE_DIR):
            return {"ok": False, "error": "X-Plane 12 was not found. Enter its folder in Settings"}
        try:
            os.makedirs(FMS_DIR, exist_ok=True)       # an X-Plane that has no plans yet
        except OSError as e:
            return {"ok": False, "error": "Could not make " + FMS_DIR + ": " + (e.strerror or str(e))}
    path = os.path.join(FMS_DIR, name)
    with FMS_LOCK:
        try:
            if os.path.exists(path):
                with open(path, "rb") as f:
                    old = f.read()
                if old == body:
                    return {"ok": True, "file": name, "bytes": len(body), "status": "unchanged"}
                bak = path + ".bak"
                n = 1
                while os.path.exists(bak):           # never lose an older backup either
                    with open(bak, "rb") as f:
                        if f.read() == old:
                            break
                    n += 1; bak = f"{path}.{n}.bak"
                if os.path.exists(bak):
                    os.remove(path)                   # identical copy already kept
                else:
                    os.replace(path, bak)
                backup = os.path.basename(bak)
            else:
                backup = None
            with open(path, "xb") as f:
                f.write(body)
        except OSError as e:
            return {"ok": False, "error": "Could not write " + name + ": " + (e.strerror or str(e))}
    log(f"FMS saved {name} ({len(body)} bytes)" + (f", old kept as {backup}" if backup else ""))
    return {"ok": True, "file": name, "bytes": len(body), "status": "saved", "backup": backup}


# ── X-Plane settings (10 Dec 2026, xplink.py) ────────────────────────────────
# One folder and one port for the whole program. A change on the page applies at once; only the
# crash capture keeps the folder it started with until the next start.
SETTINGS = xplink.Settings(lambda: os.path.join(DATA_DIR, "xplane.json"), XPLANE_DIR)
ATC_PLAN = xplink.AtcPlanCache(lambda: os.path.join(XPLANE_DIR, "Log_ATC.txt"))
FLEET = xplink.Fleet(log)


def own_files():
    """When the program's own files were last changed (troubleshooter: updated while running?)."""
    out = {}
    for n in ("Dispatcher.pyw", "acars.py", "xplink.py", "pluglink.py", "doctor.py", "plat.py", "taximap.py", "pilot.py"):
        try:
            out[n] = os.path.getmtime(os.path.join(HERE, n))
        except OSError:
            pass
    return out


START_FILES = own_files()
FILES_CHECK = selfcheck.verify(HERE)          # None in a working copy (no manifest.json)


def filed_id():
    """The plan filed with X-Plane's ATC for the open release, as an id, or None. A log last written before the
    release is not this flight's."""
    r = FOLLOW.armed or {}
    p = ATC_PLAN.get() if r.get("dep") else None
    if not p or p["dest"] != r.get("dest") or p["dep"] not in (None, r.get("dep")):
        return None
    return p["id"] if p["at"] >= float(r.get("stamp") or 0) / 1000 else None


FOLLOW.atc_id = filed_id
STATUS_XP = LiveXPlane()      # its own connection: the Settings window never delays the flight following
STATUS_LOCK = threading.Lock()
STATUS_TTL_S = 2.0
STATUS_CACHE = {"at": 0, "v": None}
PLUGIN_SRC = os.path.join(HERE, "plugin", "Dispatcher")      # the built plugin, Windows and Linux in one folder


def apply_settings():
    global XPLANE_DIR, XP_PORT, FMS_DIR, TOUCHDOWN_FILE
    d, port = SETTINGS.xplane_dir()[0], SETTINGS.v["port"]
    if d != XPLANE_DIR:
        XPLANE_DIR = d
        FMS_DIR = os.path.join(d, "Output", "FMS plans")
        TOUCHDOWN_FILE = os.path.join(d, "Output", "acd_touchdowns.jsonl")
        if ACARS is not None:
            ACARS.xdir, ACARS.stands = d, {}
            for icao in (ACARS.flight or {}).get("dest"), (ACARS.flight or {}).get("altn"):
                if icao:
                    ACARS.stands[icao] = None
                    threading.Thread(target=ACARS._prepare, args=(icao,), daemon=True).start()
        log("X-Plane folder: " + d)
    if port != XP_PORT:
        XP_PORT = port
        for x in (XP, LIVE_XP, LOAD_XP, STATUS_XP):
            with x.lock:
                if x.conn is not None:
                    x.conn.close()
                x.conn, x.down_until = None, 0
                x.ids.clear(); x.missing.clear(); x._forget_names()
        log(f"X-Plane web API port: {port}")


def settings_view(error=""):
    d, src = SETTINGS.xplane_dir()
    return {"settings": SETTINGS.v, "dir": d, "dirSrc": src, "plugins": xplink.plugins(d), "error": error,
            "linux": not plat.WIN}


# ── the plugin's window in X-Plane (pluglink.py) ─────────────────────────────
PLUGIN_UI_S = 1.0
PLAN_TYPES = ("A333",)            # X-Plane's own FMS takes the plan; the ToLiss and the Q400 have their own


def plugin_view():
    """What the window in X-Plane shows: the same flight, times and messages as the page."""
    snap, f, t = FOLLOW.snapshot(), (ACARS.flight if ACARS is not None else None) or {}, {}
    msgs = ACARS.state()["messages"] if ACARS is not None else []
    if f:
        t = snap["times"]
    live = snap["live"]
    msg = next((m for m in reversed(msgs) if m.get("rel") == f.get("id") and m.get("type") not in ("REQ", "TEST")), None) if f else None
    if not f:
        note = "No flight open. Request a release in Dispatcher."
    elif live.get("replay"):
        note = "Replay: no times are logged."
    elif live.get("gated"):
        note = "OUT waits until boarding is complete."
    elif live.get("waitEng"):
        note = "Brake set. IN logs when the engines are off."
    else:
        note = {"gate": "At the gate. OUT logs when you move.", "out": "Taxiing out.", "off": "Airborne.",
                "on": "Landed. Taxi to the stand.", "in": "Flight closed."}[snap["phase"]]
    plan = xplink.fms_route(XPLANE_DIR, f.get("dep"), f.get("dest")) if f.get("ac") in PLAN_TYPES else None
    gate = f.get("_gate")
    return {"flt": f"AC{f.get('flt')}  {f.get('cs')}  {f.get('dep')} - {f.get('dest')}" if f else "",
            "times": "\t".join((t.get(e) or {}).get("z") or "--:--" for e in ("out", "off", "on", "in")),
            "note": note, "gate": f"Stand {acars.clean(gate)}" if gate else "",
            "msg": msg["text"] if msg else "",
            "msgt": f"{msg['type']} {time.strftime('%H%MZ', time.gmtime(msg['created']))}" if msg else "",
            "ask": "1" if f and feature("deskAsk") else "0", "plan": plan["file"] if plan else "",
            # read by other plugins as dispatcher/flight/* (plugin/src/dispatcher.cpp)
            "d_flt": f"AC{f.get('flt')}" if f else "", "d_cs": f.get("cs") or "", "d_dep": f.get("dep") or "",
            "d_dest": f.get("dest") or "", "d_alt": f.get("altn") or "", "d_ac": f.get("ac") or "",
            "d_stand": acars.clean(gate) if gate else "", "d_phase": snap["phase"] if f else ""}


# ── the open channel (integrations.py) ──────────────────────────────────────
API = None


def api_flight():
    """The open release as other programs see it (GET /api/v1/flight, the dispatcher/flight/* datarefs)."""
    f = (ACARS.flight if ACARS is not None else None) or {}
    if not f.get("id"):
        return None
    snap = FOLLOW.snapshot()
    times = {e: (snap["times"].get(e) or {}).get("z") for e in ("out", "off", "on", "in")}
    gate = f.get("_gate")
    return {"id": f["id"], "number": f"AC{f.get('flt')}", "callsign": f.get("cs"), "origin": f.get("dep"),
            "destination": f.get("dest"), "alternate": f.get("altn"), "aircraft": f.get("ac"), "aircraftName": f.get("acName"),
            "passengers": f.get("pax"), "filed": bool(f.get("filed")), "scheduledOut": f.get("schedOut"),
            "phase": snap["phase"], "times": times, "stand": acars.clean(gate) if gate else None}


def api_connection():
    s = LINK.status() if hasattr(LINK, "status") else {}
    return {"xplane": FOLLOW.snapshot()["xp"]["state"], "plugin": bool(LINK.fresh()), "pluginInfo": s}


def _api_secret(data, protect):
    if plat.WIN:
        return acars._dpapi(data, protect)
    return plat.linux_protect(data, account="sayintentions-devkey") if protect else plat.linux_unprotect(data, account="sayintentions-devkey")


def start_api():
    global API
    API = integrations.Hub(DATA_DIR, PORT, VERSION, log, api_flight, lambda: ACARS.state()["messages"] if ACARS else [],
                           api_connection, lambda frm, text: ACARS.external(frm, text), _api_secret, plat.private_write)
    try:
        API.publish()
    except OSError as e:
        log(f"integration.json not written: {e}")
    threading.Thread(target=API.run, daemon=True).start()


def plugin_ask(code):
    """A button in the plugin's window: the same request as the button on the page."""
    why = ACARS.desk_request(code) if ACARS is not None else "Not ready"
    LINK.show({"answer": ""})
    LINK.show({"answer": why or f"{code} sent to operations"})


def plugin_plan():
    """The plugin wants this leg's flight plan for the FMS."""
    f = (ACARS.flight if ACARS is not None else None) or {}
    p = xplink.fms_route(XPLANE_DIR, f.get("dep"), f.get("dest")) if f.get("ac") in PLAN_TYPES else None
    LINK.show({"answer": ""})
    if not p:
        return LINK.show({"answer": "No flight plan for this leg"})
    try:
        with open(os.path.join(FMS_DIR, p["file"]), "rb") as fh:
            body = fh.read(500_000)
    except OSError as e:
        return LINK.show({"answer": "Flight plan not readable: " + (e.strerror or "")})
    LINK.send_plan(p["file"], base64.b64encode(body).decode())
    FOLLOW.crew_sign("fms")


def plugin_loop():
    while True:
        time.sleep(PLUGIN_UI_S)
        if LINK.fresh():
            try:
                LINK.show(plugin_view())
            except Exception as e:
                log(f"plugin window: {type(e).__name__}: {e}")


def xp_status():
    """What is connected right now, for the Settings window. Read only, at most every STATUS_TTL_S."""
    with STATUS_LOCK:
        if STATUS_CACHE["v"] is not None and time.time() - STATUS_CACHE["at"] < STATUS_TTL_S:
            return STATUS_CACHE["v"]
        d, src = SETTINGS.xplane_dir()
        out = {"state": "not_running", "version": None, "port": XP_PORT, "dir": d, "dirSrc": src, "dirOk": xplink.is_xplane(d),
               "fmsDir": os.path.isdir(FMS_DIR), "atcLog": os.path.isfile(os.path.join(XPLANE_DIR, "Log_ATC.txt")),
               "plugins": xplink.plugins(d), "icao": "", "toliss": None, "flightId": None, "slm": False, "tgUp": False,
               "airac": xplink.airac(d), "link": LINK.status(), "pluginFile": xplink.plugin_state(d, PLUGIN_SRC),
               "weather": None}
        via = LINK.fresh()                               # the plugin answers; the web API is not asked
        try:
            st, body = (200, b"{}") if via else STATUS_XP.raw("/api/capabilities")
            if st == 403:                            # X-Plane: Settings > Network > "Disable Incoming Traffic"
                out["state"] = "blocked"
            else:
                try:
                    out["version"] = str(((json.loads(body or b"{}").get("x-plane") or {}).get("version")) or "") or None
                except (ValueError, AttributeError):
                    pass
                if via:
                    out["version"] = xplink.log_version(d)
                icao = STATUS_XP.read_named("sim/aircraft/view/acf_ICAO") if not via or LINK.flight else None
                out["state"] = "connected" if isinstance(icao, str) else "no_flight"
                if isinstance(icao, str):
                    text = lambda n: (lambda v: decode_bytes(v) if isinstance(v, str) else None)(STATUS_XP.read_named(n))
                    out.update(icao=decode_bytes(icao), toliss=text("toliss_airbus/init/flight_no"),
                               flightId=text("sim/cockpit2/radios/actuators/flight_id"),
                               slm=_load_num(STATUS_XP.read_named("SimLoadManager/pax_total")) is not None,
                               tgUp=isinstance(STATUS_XP.read_named("trafficglobal/user_parking"), str),
                               weather=_load_num(STATUS_XP.read_named("sim/weather/region/weather_source")))
        except Exception:
            out["state"] = "api_off" if process_running() else "not_running"
            if out["state"] == "api_off":
                out["version"] = xplink.log_version(d)     # an X-Plane too old for the web interface is named
        STATUS_CACHE.update(at=time.time(), v=out)
        return out


_PORT2 = {"at": 0, "hit": None}


def other_port():
    """X-Plane's usual port, when it answers there and not on the one in Settings. Asked at most every 10 s."""
    if XP_PORT == xplink.DEFAULT_PORT:
        return None
    if time.time() - _PORT2["at"] > 10:
        _PORT2.update(at=time.time(), hit=None)
        c = http.client.HTTPConnection(XP_HOST, xplink.DEFAULT_PORT, timeout=2)
        try:
            c.request("GET", "/api/capabilities", headers={"Accept": "application/json"})
            r = c.getresponse()
            if r.status == 200 and b"x-plane" in r.read(4000):
                _PORT2["hit"] = xplink.DEFAULT_PORT
        except Exception:
            pass
        finally:
            c.close()
    return _PORT2["hit"]


def data_writable():
    p = os.path.join(DATA_DIR, "write_test.tmp")
    try:
        with open(p, "w") as fh:
            fh.write("ok")
        os.remove(p)
        return True
    except OSError:
        return False


def doctor_view(ofp):
    """Every check of the troubleshooter with the facts as they are now. Changes nothing."""
    s, snap = xp_status(), FOLLOW.snapshot()
    f = (ACARS.flight if ACARS is not None else None) or {}
    a = ACARS.state() if ACARS is not None else {}
    rel, link = FOLLOW.armed or {}, s["link"]
    nm, ll = None, rel.get("depLL")
    if f and s["state"] == "connected" and isinstance(ll, list) and len(ll) == 2:
        la, lo = (STATUS_XP.read_named(POS_REFS[k]) for k in ("lat", "lon"))
        if isinstance(la, (int, float)) and isinstance(lo, (int, float)):
            nm = gc_nm(la, lo, ll[0], ll[1])
    fms = xplink.fms_route(XPLANE_DIR, f.get("dep"), f.get("dest")) if f else None
    q = doctor.run({
        "stale": own_files() != START_FILES, "dataOk": data_writable(), "data": DATA_DIR,
        "windowFailed": bool(WINDOW_WHY[0]), "installed": os.path.isfile(os.path.join(HERE, "installed-by-setup.txt")),
        "dir": s["dir"], "dirOk": s["dirOk"], "found": None if s["dirOk"] else next(iter(SETTINGS.detect()), None),
        "state": s["state"], "version": s["version"], "port": XP_PORT,
        "otherPort": other_port() if s["state"] == "api_off" else None, "icao": s["icao"],
        "plugin": {"file": s["pluginFile"], "on": link["on"], "live": link["connected"] and link["fresh"]},
        "flight": f, "phase": snap["phase"] if f else None, "live": snap["live"], "depNm": nm, "ofp": ofp,
        "fmsDir": s["fmsDir"], "fmsFile": fms["file"] if fms else None, "features": a.get("features") or {},
        "deskWhy": a.get("deskWhy"), "canLink": acars.LINK_OF.get(f.get("ac")) in xplink.CAN_LINK,
        "logonSaved": a.get("configured"), "callsignSrc": SETTINGS.v["callsignSrc"], "toliss": s["toliss"] is not None,
        "callsign": a.get("callsign"), "online": a.get("online"), "weather": s["weather"],
        "files": FILES_CHECK, "repairs": list(selfcheck.REPAIRS), "win": plat.WIN, "pluginWhy": REPAIR_WHY["plugin"]})
    return {"checks": q, "now": (doctor.first(q) or {}).get("id")}


USER_REMOVED = "plugin_removed_by_user"        # in DATA_DIR: the plugin is not put back by itself
WINDOW_WHY = [""]                              # Windows: its own window did not open and a browser window is used instead
REPAIR_WHY = {"plugin": "", "oans": ""}        # why the last try did not work ("" = it did, or was not needed): shown in Set up
REPAIR_FIRST_S, REPAIR_EVERY_S = 20, 60


def repair_once():
    """The repairs that cannot do harm, each only when its check says so. Returns what was done."""
    done = []
    xdir = SETTINGS.xplane_dir()[0]                    # the one set, else the one found (installer list, Steam)
    if xplink.is_xplane(xdir) and not process_running():
        st = xplink.plugin_state(xdir, PLUGIN_SRC)
        removed = os.path.exists(os.path.join(DATA_DIR, USER_REMOVED))
        if st == "old" or (st == "absent" and not removed):
            why = re.sub(r"^Not (installed|removed): ", "", xplink.plugin_install(xdir, PLUGIN_SRC, DATA_DIR))
            if not why:                                  # a repair that worked is on Troubleshoot's list of repairs
                selfcheck.note("Plugin", ("updated" if st == "old" else "installed") + " in X-Plane", log)
                done.append("plugin")
            elif why != REPAIR_WHY["plugin"]:            # one that did not: said once in the log, shown in Set up and Troubleshoot
                log(f"self-repair: Plugin: not installed: {why}")
            REPAIR_WHY["plugin"] = why
        elif st == "ok":
            REPAIR_WHY["plugin"] = ""
    if xplink.is_xplane(xdir) and not process_running() and feature("oansRoute"):
        failed = ""
        for d in oans.folders(xdir):                   # the airport-map plugin as delivered: add the taxi route
            if oans.state(d) == "plain":
                why = oans.install(d)
                if not why:
                    selfcheck.note("Taxi route", "added to the aircraft's airport map", log)
                    done.append("oans")
                else:
                    failed = why
        if failed and failed != REPAIR_WHY["oans"]:
            log(f"self-repair: Airport map: taxi route not added: {failed}")
        REPAIR_WHY["oans"] = failed
    if done:
        STATUS_CACHE["v"] = None
    return done


def setup_view():
    """What the Set up window shows: each step done or not, read only."""
    xdir, src = SETTINGS.xplane_dir()
    found = xplink.is_xplane(xdir)
    a = ACARS.state() if ACARS is not None else {}
    p = dict(PILOT.v)
    sb = p.get("simbrief") or {}
    return {"version": VERSION, "running": bool(process_running()),
            "xplane": {"found": found, "dir": xdir if found else "", "auto": src == "auto"},
            "plugin": xplink.plugin_state(xdir, PLUGIN_SRC) if found else "absent",
            "pluginRemoved": os.path.exists(os.path.join(DATA_DIR, USER_REMOVED)),
            "pilot": bool(p.get("first") or p.get("last")),
            "simbrief": bool(sb.get("username") or sb.get("pilotId")),
            "hoppie": bool(a.get("configured")), "station": a.get("station"), "rxStation": a.get("rxStation"),
            "oans": [{"aircraft": o["aircraft"], "state": o["state"]} for o in oans.view(xdir)] if found else [],
            "autoRepair": feature("autoRepair"), "pluginWhy": REPAIR_WHY["plugin"], "oansWhy": REPAIR_WHY["oans"],
            "others": [d for d in SETTINGS.detect() if os.path.normcase(d) != os.path.normcase(xdir)][:3] if found else []}


def repair_loop():
    time.sleep(REPAIR_FIRST_S)
    if UPDATES.view() is None:                            # the updater has ended by now: its unpacked package goes
        update_cleanup()
    while True:
        try:
            UPDATES.look()
            if feature("autoRepair"):
                repair_once()
        except Exception as e:                        # a repair never stops the program
            log(f"self-repair: {type(e).__name__}: {e}")
        time.sleep(REPAIR_EVERY_S)


UPDATES = update.Checker(VERSION, lambda: feature("updateCheck"), lambda m: log(m))


UPDATE_DIR = os.path.join(DATA_DIR, "update")                 # the download and the unpacked package, only during an update
UPDATE_RESULT = os.path.join(DATA_DIR, "update-result.json")  # written by updater.py, read once at the next start
UPDATE_DONE = None                                            # that result, for the page to show once
PAGE_SEEN = [0.0]                                             # when a page last asked /update (a browser window is open)


def update_view():
    return {"version": VERSION, "offer": UPDATES.view(), "result": UPDATE_DONE}


def update_blocked():
    """Why an update cannot start now, or ""."""
    if FOLLOW.snapshot()["phase"] == "off":
        return "You are airborne. Update after landing: Dispatcher closes for a few seconds."
    if selfcheck.verify(HERE) is None:
        return "This is a source copy (no manifest.json). Update it the way you got it (git pull)."
    for d in (HERE, os.path.dirname(HERE)):
        if not os.access(d, os.W_OK):
            return f"Your user cannot change {d}. Download the new version from the release page."
    return ""


def quit_for_update():
    """Close like the window's own close button, so everything is saved; at most 8 s later the process ends."""
    t = threading.Timer(8.0, lambda: os._exit(0))
    t.daemon = True                                    # it ends the process only if something still holds it open
    t.start()
    try:
        if APP_WIN is not None:
            APP_WIN.close()
            return
    except Exception as e:
        log(f"update: window not closed ({type(e).__name__})")
    if OANS_ROUTE:
        OANS.stop()
    os._exit(0)


def _update_job():
    try:
        stage = UPDATES.prepare(UPDATE_DIR, selfcheck.verify)
        new = (UPDATES.view() or {}).get("version") or "?"
        py = os.path.join(stage, "runtime", "pythonw.exe") if plat.WIN else sys.executable
        if not os.path.isfile(py):
            raise update.Stop("The package has no Python to install itself with.")
        args = [py, os.path.join(stage, "updater.py"), "apply", HERE, DATA_DIR, str(os.getpid()), VERSION, new]
        if plat.WIN:
            subprocess.Popen(args, cwd=stage, close_fds=True, creationflags=0x00000008 | 0x00000200)
        else:
            env = {k: v for k, v in os.environ.items() if k not in ("LD_PRELOAD", "LD_LIBRARY_PATH")}
            subprocess.Popen(args, cwd=stage, env=env, start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        log(f"update: {VERSION} -> {new} handed over, closing")
        UPDATES._state(state="restart")
        threading.Timer(1.0, quit_for_update).start()   # the page shows "restarting" first
    except Exception as e:
        why = str(e) if isinstance(e, update.Stop) else f"It did not work ({type(e).__name__}: {e})."
        log("update: not started: " + why)
        UPDATES.failed(why)
        shutil.rmtree(UPDATE_DIR, ignore_errors=True)


def update_start():
    """Starts the update in the background. "" or why not."""
    why = update_blocked()
    if why:
        return why
    v = UPDATES.view()
    if not v:
        return "No newer version is known."
    if not v.get("oneClick"):
        return "This version has no one-click update. Download it from the release page."
    if v["job"]["state"] in ("start", "download", "check", "unpack", "handover", "restart"):
        return ""
    UPDATES._state(state="start", done=0, error="")
    threading.Thread(target=_update_job, daemon=True).start()
    return ""


def update_cleanup():
    """No downloads, unpacked packages or old program copies stay behind."""
    shutil.rmtree(UPDATE_DIR, ignore_errors=True)
    left = [HERE + ".update-old", HERE + ".update-new"]
    if os.path.isfile(os.path.join(HERE, "installed-by-setup.txt")):   # the installer's own spare folders (setup.py)
        left += [HERE + ".old", HERE + ".new"]
    for d in left:
        if os.path.isfile(os.path.join(d, "Dispatcher.pyw")):
            shutil.rmtree(d, ignore_errors=True)


def update_result():
    """What updater.py left for us, once."""
    global UPDATE_DONE
    try:
        with open(UPDATE_RESULT, encoding="utf-8") as f:
            r = json.load(f)
        os.remove(UPDATE_RESULT)
    except (OSError, ValueError):
        return
    if isinstance(r, dict) and time.time() - float(r.get("at") or 0) < 3600:
        ok = bool(r.get("ok")) and r.get("to") == VERSION
        UPDATE_DONE = {"ok": ok, "from": str(r.get("from") or ""), "to": str(r.get("to") or ""), "at": float(r.get("at") or 0),
                       "why": "" if ok else str(r.get("why") or "The new version did not start.")[:300]}
        log(f"update result: {UPDATE_DONE}")


def doctor_fix(what):
    """Make one change from doctor.FIXES. "" or why not."""
    if what not in doctor.FIXES or what.startswith("page_") or ACARS is None:
        return "Unknown change"
    err = ""
    if what == "dir":
        d = next(iter(SETTINGS.detect()), None)
        err = SETTINGS.set("xplaneDir", d) if d else "No X-Plane folder found"
    elif what == "port":
        p = other_port()
        err = SETTINGS.set("port", p) if p else "X-Plane does not answer there either"
    elif what == "plugin_put":
        err = "Close X-Plane first" if process_running() else \
            xplink.plugin_install(SETTINGS.xplane_dir()[0], PLUGIN_SRC, DATA_DIR)
    elif what == "boardHold":
        FOLLOW.set_skip_gate()
    elif what in ("mcduTx", "twoway", "plugin_on"):
        err = ACARS.set_feature("plugin" if what == "plugin_on" else what, True)
    elif what == "link":
        k = acars.LINK_OF.get((ACARS.flight or {}).get("ac"))
        err = SETTINGS.set("links", dict(SETTINGS.v["links"], **{k: True})) if k in xplink.CAN_LINK else "No link for this aircraft"
    elif what == "callsign":
        err = SETTINGS.set("callsignSrc", "auto")
    err = err or ""
    if not err:
        apply_settings()
    STATUS_CACHE["v"] = None
    log(f"troubleshooter: {what}: {err or 'done'}")
    return err


def xp_route(dep, dest):
    """Where the flight route can come from besides SimBrief: the .fms plan and the plan filed with X-Plane's ATC."""
    p = ATC_PLAN.get()
    return {"fms": xplink.fms_route(XPLANE_DIR, dep, dest),
            "atc": p if p and p["dest"] == dest and p["dep"] in (None, dep) else None}


# ── Weather category (aviationweather.gov, free), cached 10 min ─────────────
_WX_CAT = {}   # icao -> (time, {"cat", "raw"})


def wx_categories(ids):
    now, out, need = time.time(), {}, []
    for i in ids:
        hit = _WX_CAT.get(i)
        if hit and now - hit[0] < 600:
            out[i] = hit[1]
        else:
            need.append(i)
    if need:
        try:
            for icao, rec in acars.wx.fetch("metar", need).items():
                s = acars.wx.summary(rec)
                _WX_CAT[icao] = (now, {"cat": s["cat"], "raw": s["raw"]})
                out[icao] = _WX_CAT[icao][1]
        except Exception as e:
            log(f"weather category fetch failed: {type(e).__name__}")
    return out


# ── Page data: the server copy is the single source of truth ─────────────────
# The app window and the AviTab tablet are different browsers with separate storage. Both
# sync with this copy (POST /storage/sync): each sends only what it changed since its last
# sync, every value carries the time it was changed, and a change is applied only if it is
# at least as new as what is stored, so one client never overwrites the other's newer data.
# List keys (the release log and the flown logbook) merge record by record, by id; a removed
# record is kept as a dated tombstone so the removal reaches the other client too.
# Per-device view settings (text size, panel states, desk inputs) are never shared.
STORAGE_FILE = "page_storage.json"
STORAGE_HISTORY = "page_storage_history"
STORAGE_KEEP = 20                       # newest timestamped copies kept
STORAGE_DAYS = 14                       # and the last copy of each of the newest days: real backups, not 300 copies of this minute
STORAGE_MAX_BYTES = 20_000_000
STORAGE_FORMAT = 2
TOMBSTONE_DAYS = 90
LIST_IDS = {"ac.log": lambda r: ("R" + str(r["stamp"])) if isinstance(r, dict) and r.get("stamp") is not None else None,
            "ac.flown": lambda r: str(r["id"]) if isinstance(r, dict) and r.get("id") else None}
LOCAL_ONLY = re.compile(r"^(__|ac\.(textScale|secexp|secsort|flownMin|dep|scope|pref|sync\.|tab\.|ui\.))")
_STORAGE_LOCK = threading.Lock()


def _list_sort_key(key, r):
    if key == "ac.log":
        return str(r.get("stamp") or 0).zfill(16)
    return f"{r.get('date') or ''} {r.get('depZ') or r.get('out') or r.get('off') or r.get('on') or r.get('in') or ''}"


def load_state(data_dir):
    """The stored page data in format 2: {"format", "version", "savedAt", "keys": {k: {"t", "v"}},
    "lists": {k: {id: {"t", "r"} | {"t", "del": True}}}}. A format-1 file (the earlier whole-storage
    copy) is read as format 2 with every value dated t=1, the oldest possible change."""
    d = selfcheck.load_json(os.path.join(data_dir, STORAGE_FILE), None, history=os.path.join(data_dir, STORAGE_HISTORY),
                            valid=lambda v: isinstance(v, dict), log=log)       # a damaged file: the newest good copy
    if isinstance(d, dict) and d.get("format") == STORAGE_FORMAT:
        d.setdefault("keys", {}); d.setdefault("lists", {})
        return d
    state = {"format": STORAGE_FORMAT, "version": 0, "savedAt": None, "keys": {}, "lists": {}}
    if isinstance(d, dict) and isinstance(d.get("items"), dict):
        for k, v in d["items"].items():
            if isinstance(k, str) and isinstance(v, str) and not LOCAL_ONLY.match(k):
                _apply_value(state, k, v, 1)
        state["version"] = 1
    return state


def _apply_value(state, k, v, t):
    """A whole value for key k (as the page stores it) applied at time t; list keys record by record."""
    changed = False
    if k in LIST_IDS:
        try:
            recs = json.loads(v) if isinstance(v, str) else None
        except ValueError:
            recs = None
        if isinstance(recs, list):
            for r in recs:
                rid = LIST_IDS[k](r)
                if rid:
                    changed |= _apply_record(state, k, rid, r, False, t)
            return changed
    return _apply_key(state, k, v, t)


def _apply_key(state, k, v, t):
    cur = state["keys"].get(k)
    if cur is not None and (t < cur["t"] or cur.get("v") == v):
        return False
    state["keys"][k] = {"t": t, "v": v}
    return True


def _apply_record(state, k, rid, r, deleted, t):
    recs = state["lists"].setdefault(k, {})
    cur = recs.get(rid)
    if cur is not None:
        if t < cur["t"]:
            return False
        if deleted and cur.get("del"):
            return False
        if not deleted and not cur.get("del") and cur.get("r") == r:
            return False
    recs[rid] = {"t": t, "del": True} if deleted else {"t": t, "r": r}
    return True


def _write_state(data_dir, state, now):
    cutoff = (now - TOMBSTONE_DAYS * 86400) * 1000
    for recs in state["lists"].values():
        for rid in [i for i, x in recs.items() if x.get("del") and x["t"] < cutoff]:
            del recs[rid]
    state["savedAt"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now))
    body = json.dumps(state, ensure_ascii=False, indent=1)
    path = os.path.join(data_dir, STORAGE_FILE)
    os.makedirs(os.path.join(data_dir, STORAGE_HISTORY), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        f.write(body)
    os.replace(path + ".tmp", path)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now)) + f"-{int(now * 1000) % 1000:03d}-v{state['version']}"
    with open(os.path.join(data_dir, STORAGE_HISTORY, f"page_storage-{stamp}.json"), "w", encoding="utf-8") as f:
        f.write(body)
    hist = sorted(n for n in os.listdir(os.path.join(data_dir, STORAGE_HISTORY)) if n.startswith("page_storage-"))
    days = {}
    for n in hist:                                       # page_storage-YYYYMMDD-...: the last of each day
        days[n[13:21]] = n
    keep = set(hist[-STORAGE_KEEP:]) | {days[d] for d in sorted(days)[-STORAGE_DAYS:]}
    for n in [x for x in hist if x not in keep]:
        try: os.remove(os.path.join(data_dir, STORAGE_HISTORY, n))
        except OSError: pass


def sync_storage(data_dir, changes, since=None, now=None):
    """Apply a client's changes, then answer with the merged state (or {"version", "unchanged"}
    when the client already has the current version). Change forms:
      {"k", "v", "t"}                 a value (v None = removed)
      {"k", "id", "r", "t"}           one record of a list key
      {"k", "id", "del": true, "t"}   a removed record
    t is the change time in ms; t=0 means "age unknown" (only fills what the server lacks)."""
    if not isinstance(changes, list):
        return {"ok": False, "error": "changes must be a list"}
    now = time.time() if now is None else now
    with _STORAGE_LOCK:
        state = load_state(data_dir)
        changed, refused = False, 0
        for c in changes:
            if not isinstance(c, dict) or not isinstance(c.get("k"), str) or LOCAL_ONLY.match(c["k"]):
                refused += 1
                continue
            try:
                t = max(0, int(c.get("t") or 0))
            except (TypeError, ValueError):
                refused += 1
                continue
            k = c["k"]
            if "id" in c:
                if k not in LIST_IDS or not isinstance(c["id"], str) or not c["id"]:
                    refused += 1
                    continue
                if c.get("del"):
                    changed |= _apply_record(state, k, c["id"], None, True, t)
                elif isinstance(c.get("r"), dict) and LIST_IDS[k](c["r"]) == c["id"]:
                    changed |= _apply_record(state, k, c["id"], c["r"], False, t)
                else:
                    refused += 1
            elif c.get("v") is None or isinstance(c.get("v"), str):
                if k in LIST_IDS and isinstance(c.get("v"), str):
                    changed |= _apply_value(state, k, c["v"], t)
                else:
                    changed |= _apply_key(state, k, c.get("v"), t)
            else:
                refused += 1
        if changed:
            state["version"] = int(state.get("version") or 0) + 1
            _write_state(data_dir, state, now)
    if since is not None and since == state["version"]:
        return {"ok": True, "version": state["version"], "unchanged": True, "refused": refused}
    return dict(state, ok=True, refused=refused)


def items_view(state):
    """The stored data as the page's localStorage would hold it ({key: string}); lists newest first."""
    out = {k: x["v"] for k, x in state["keys"].items() if x.get("v") is not None}
    for k, recs in state["lists"].items():
        live = [x["r"] for x in recs.values() if not x.get("del")]
        live.sort(key=lambda r: _list_sort_key(k, r), reverse=True)
        out[k] = json.dumps(live, ensure_ascii=False)
    return out


def load_storage(data_dir):
    """Compatibility view: {"items": {key: string}, "count", "savedAt", "version"} or None."""
    try:
        open(os.path.join(data_dir, STORAGE_FILE)).close()
    except OSError:
        return None
    st = load_state(data_dir)
    items = items_view(st)
    return {"items": items, "count": len(items), "savedAt": st.get("savedAt"), "version": st.get("version")}


def save_storage(data_dir, items, now=None):
    """Compatibility for an older page that posts its whole storage: merged with age unknown
    (t=0), so it only fills what the server lacks and never overwrites anything."""
    if not isinstance(items, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in items.items()):
        return {"ok": False, "error": "items must be an object of strings"}
    r = sync_storage(data_dir, [{"k": k, "v": v, "t": 0} for k, v in items.items()], now=now)
    return {"ok": r.get("ok", False), "version": r.get("version"), "count": len(items)}


# ── Logbook CSV export (8 Dec 2026) ──────────────────────────────────────────
# The logbook as the server holds it (page storage, ac.flown), newest first, written to one
# fixed file. Written to a temporary file first and then moved over the old one, so a failed
# write never leaves half a file. Times are UTC; empty cells are values the logbook lacks.
LOGBOOK_CSV = os.path.join(PILOT.files_dir(), "logbook.csv")
LOGBOOK_COLS = [("date", "date"), ("out_utc", "out"), ("off_utc", "off"), ("on_utc", "on"), ("in_utc", "in"),
                ("callsign", "cs"), ("flight", "flt"), ("from", "dep"), ("to", "dest"), ("aircraft", "ac"),
                ("registration", "reg"), ("block_min", "blockMin"), ("air_min", "airMin"), ("planned_min", "planMin"),
                ("landing_fpm", "landingFpm"), ("landing_g", "landingG"), ("bounces", "bounces"),
                ("runway", "landingRwy"), ("past_threshold_m", "landingPastM"), ("centreline_offset_m", "landingOffM"),
                ("pitch_deg", "landingPitch"), ("punctuality", "punctuality"), ("source", "source")]


def export_logbook(data_dir, path=None):
    """{"ok", "file", "rows"} or {"ok": False, "error"}."""
    import csv, io
    path = path or LOGBOOK_CSV
    try:
        flown = json.loads(items_view(load_state(data_dir)).get("ac.flown") or "[]")
    except (ValueError, TypeError) as e:
        return {"ok": False, "error": f"logbook unreadable: {e}"}
    if not isinstance(flown, list):
        return {"ok": False, "error": "logbook unreadable"}
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow([c for c, _ in LOGBOOK_COLS])
    n = 0
    for e in flown:
        if not isinstance(e, dict):
            continue
        row = []
        for c, k in LOGBOOK_COLS:
            v = e.get(k)
            if k == "source":
                v = v or "dispatcher"
            row.append("" if v is None or isinstance(v, (dict, list)) else v)
        w.writerow(row); n += 1
    tmp = path + ".tmp"
    try:
        if path == LOGBOOK_CSV:
            os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(tmp, "w", encoding="utf-8-sig", newline="") as f:   # BOM: Excel reads it as UTF-8
            f.write(buf.getvalue())
        os.replace(tmp, path)
    except OSError as e:
        return {"ok": False, "error": f"cannot write {path}: {e.strerror or e}"}
    return {"ok": True, "file": path, "rows": n}


# ── Volanta flight history (one-time logbook import) ─────────────────────────
# Reads exactly one file, read only. Each row becomes a logbook entry in the format the
# page's ffClose() writes, with nothing invented: no registration, no flight number and
# no OUT/OFF/ON/IN times (Volanta gives a departure time and a duration only).
VOLANTA_CSV = os.path.join(PILOT.files_dir(), "volanta_flights.csv")
VOLANTA_AC = {"A321": "A321-200", "A330": "A330-300"}       # as the logbook shows types (FLEET short names)
_MONTHS = {m: i for i, m in enumerate(("JAN", "FEB", "MAR", "APR", "MAY", "JUN",
                                       "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"), 1)}


def volanta_entry(row):
    """One CSV row -> logbook entry, or raises ValueError naming what is wrong."""
    m = re.fullmatch(r"\s*(\d{1,2}) ([A-Za-z]{3}) (\d{4}) - (\d{2}):(\d{2})\s*", row.get("departure_utc") or "")
    if not m or m.group(2).upper() not in _MONTHS:
        raise ValueError("departure_utc not like '24 NOV 2026 - 23:25'")
    day, mon, year, hh, mm = int(m.group(1)), _MONTHS[m.group(2).upper()], int(m.group(3)), int(m.group(4)), int(m.group(5))
    if not (1 <= day <= calendar.monthrange(year, mon)[1] and hh < 24 and mm < 60):
        raise ValueError("departure_utc is not a real date/time")
    d = re.fullmatch(r"\s*(\d{1,3}):(\d{2})\s*", row.get("duration") or "")
    if not d or int(d.group(2)) >= 60:
        raise ValueError("duration not like 03:12")
    dep, dest = (row.get("from") or "").strip().upper(), (row.get("to") or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{3,4}", dep) or not re.fullmatch(r"[A-Z0-9]{3,4}", dest):
        raise ValueError("from/to not ICAO codes")
    cs = (row.get("callsign") or "").strip().upper()
    ac = (row.get("aircraft") or "").strip().upper()
    lr = (row.get("landing_rate_fpm") or "").strip()
    date, depz = f"{year:04d}-{mon:02d}-{day:02d}", f"{hh:02d}:{mm:02d}"
    return {
        "id": f"volanta-{date}-{hh:02d}{mm:02d}-{dep}-{dest}", "source": "volanta",
        "date": date, "depZ": depz, "flt": None, "cs": cs, "dep": dep, "dest": dest,
        "ac": VOLANTA_AC.get(ac, ac), "reg": "",
        "out": None, "off": None, "on": None, "in": None,
        "blockMin": int(d.group(1)) * 60 + int(d.group(2)), "airMin": None, "planMin": None, "planSrc": None, "dly": None,
        "landingFpm": int(lr) if re.fullmatch(r"-?\d+", lr) else None,
        "punctuality": (row.get("punctuality") or "").strip() or None,
        "volantaAircraft": (row.get("volanta_aircraft") or "").strip() or None,
    }


def volanta_import(path=None):
    """{"file", "rows", "entries": [...], "errors": [{"line", "error"}]} from the Volanta CSV."""
    import csv
    path = path or VOLANTA_CSV
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    entries, errors = [], []
    for line, row in enumerate(rows, 2):                    # line 1 is the header
        try:
            entries.append(volanta_entry(row))
        except ValueError as e:
            errors.append({"line": line, "error": str(e)})
    return {"file": path, "rows": len(rows), "entries": entries, "errors": errors}


# ── Volanta flight list (ACARS and logbook sync, 8 Dec 2026) ─────────────────
# volanta_flights.json in the files folder: the flights in Volanta (callsign, route, real
# UTC times OUT/OFF/ON/IN, block, air, planned block, landing rate). Written by Claude from
# the signed-in Volanta web app; this app holds no Volanta login. The page syncs the ACARS
# telex list and the logbook to it.
VOLANTA_JSON = os.path.join(PILOT.files_dir(), "volanta_flights.json")


def volanta_flights(path=None):
    """The checked Volanta list, or raises ValueError / OSError."""
    with open(path or VOLANTA_JSON, encoding="utf-8-sig") as f:
        d = json.load(f)
    if not isinstance(d, dict) or not isinstance(d.get("flights"), list):
        raise ValueError("no flights list")
    out = []
    for x in d["flights"]:
        if not isinstance(x, dict):
            continue
        cs, dep, dest = (str(x.get(k) or "").strip().upper() for k in ("cs", "dep", "dest"))
        on = x.get("on")
        if not cs or not dep or not dest or not isinstance(on, (int, float)):
            continue
        num = lambda k: x.get(k) if isinstance(x.get(k), (int, float)) and not isinstance(x.get(k), bool) else None
        out.append({"id": str(x.get("id") or ""), "cs": cs, "dep": dep, "dest": dest,
                    "off": num("off"), "toff": num("toff"), "ldg": num("ldg"), "on": on,
                    "blk": num("blk"), "air": num("air"), "plan": num("plan"), "lr": num("lr"),
                    "type": str(x.get("type") or ""), "reg": str(x.get("reg") or ""),
                    "deleted": bool(x.get("deleted"))})
    return {"format": 2, "syncedAt": d.get("syncedAt"), "since": d.get("since"), "total": d.get("total"), "flights": out}


def pilot_view(error=""):
    v = {k: x for k, x in PILOT.v.items() if k != "filesDir"}
    return {"pilot": v, "logbook": LOGBOOK_CSV, "volanta": os.path.isfile(VOLANTA_CSV), "error": error}


# ── HTTP ─────────────────────────────────────────────────────────────────────
class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=HERE, **kw)

    # index.html goes out with "Cache-Control: no-store". Without it the window kept serving
    # itself a days-old copy from its HTTP cache after index.html changed (2 Dec 2026).
    _no_store = False

    server_version, sys_version = "Dispatcher", ""      # not the Python version

    def end_headers(self):
        if self._no_store:
            self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")          # a reply is only ever what its type says
        self.send_header("X-Frame-Options", "DENY")                    # no web page can show Dispatcher inside itself
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        super().end_headers()

    def _user_ok(self):
        """Linux: changes are taken from this user's programs only (another user of the computer reaches 127.0.0.1 too)."""
        return plat.WIN or plat.linux_peer_is_me(self.client_address[1])

    def log_message(self, *a):
        pass

    def _host_ok(self):
        """Only requests addressed to this machine by name are answered. A web page whose
        domain is re-pointed at 127.0.0.1 (DNS rebinding) sends its own name as Host, so it
        cannot read the logbook, the ACARS state or X-Plane data through this server."""
        host = self.headers.get("Host")
        if host is None:                       # HTTP/1.0 tools; browsers always send Host
            return True
        port = self.server.server_address[1]
        return host.strip().lower() in (f"127.0.0.1:{port}", f"localhost:{port}")

    def send_json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._no_store = False                 # one handler serves several requests (keep-alive)
        if not self._host_ok() or not self._user_ok():
            return self.send_error(403)
        q = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(q.query)
        target = qs.get("url", [None])[0]
        if q.path == "/" and target:
            return self.proxy(target)
        if q.path in ("/", "/index.html"):
            self.path = "/index.html"
            self._no_store = True
            try:
                return super().do_GET()
            finally:
                self._no_store = False
        if q.path == "/favicon.ico":
            self.path = "/Dispatcher.ico"
            return super().do_GET()
        if q.path == "/api/v1" or q.path.startswith("/api/v1/"):   # the open channel for other programs (integrations.py)
            return self.api_get(q.path[7:].strip("/"), qs)
        if q.path == "/health":
            return self.send_json({"ok": True, "app": TITLE, "version": VERSION})
        if q.path == "/pilot":                       # who flies; asked once, before the page is painted
            return self.send_json(pilot_view())
        if q.path == "/plugin/link":
            return self.plugin_link()
        if q.path == "/ff":
            if "probe" in qs and FOLLOW.armed is None:   # one-off check when nothing is armed
                FOLLOW.xp.sample()
            return self.send_json(FOLLOW.snapshot())
        if q.path == "/acars":
            return self.send_json(ACARS.state())
        if q.path == "/volanta/import":              # read only, and only VOLANTA_CSV (no path from the page)
            try:
                return self.send_json(volanta_import())
            except OSError as e:
                return self.send_json({"error": f"cannot read {VOLANTA_CSV}: {e.strerror or e}"}, 404)
        if q.path == "/volanta/flights":             # read only, and only VOLANTA_JSON
            try:
                return self.send_json(volanta_flights())
            except (OSError, ValueError) as e:
                return self.send_json({"error": f"cannot read {VOLANTA_JSON}: {getattr(e, 'strerror', None) or e}"}, 404)
        if q.path == "/storage":                     # compatibility: the stored data as one storage object
            d = load_storage(DATA_DIR)
            return self.send_json(d) if d else self.send_json({"items": {}}, 404)
        if q.path == "/storage/state":               # cheap version check, full state only when it changed
            try: since = int((qs.get("since") or [""])[0])
            except ValueError: since = None
            return self.send_json(sync_storage(DATA_DIR, [], since))
        if q.path == "/wx/cat":                      # flight category for the home-return weighting
            ids = re.findall(r"[A-Z]{4}", (qs.get("ids") or [""])[0].upper())[:4]
            return self.send_json(wx_categories(ids))
        if q.path == "/xp/load":                     # load panel: passengers, weights, CG, read only
            return self.send_json(xp_load())
        if q.path == "/xp/settings":
            return self.send_json(settings_view())
        if q.path == "/xp/fleet":                    # aircraft installed in X-Plane, read only
            return self.send_json({"types": FLEET.get(XPLANE_DIR) if xplink.is_xplane(XPLANE_DIR) else []})
        if q.path == "/update":                      # the update chip, read only
            PAGE_SEEN[0] = time.time()
            return self.send_json(update_view())
        if q.path == "/setup":                       # Set up window, read only
            return self.send_json(setup_view())
        if q.path == "/doctor":                      # troubleshooter, read only
            o = (qs.get("ofp") or [""])[0]
            return self.send_json(doctor_view(o if o in ("filed", "other", "error") else "none"))
        if q.path == "/xp/status":                   # Settings window: what is connected, read only
            return self.send_json(xp_status())
        if q.path == "/xp/route":                    # flight route: .fms plan and ATC's filed plan, read only
            leg = [(qs.get(k) or [""])[0].upper() for k in ("dep", "dest")]
            if not all(re.fullmatch(r"[A-Z0-9]{3,4}", x) for x in leg):
                return self.send_json({"error": "bad airport"}, 400)
            return self.send_json(xp_route(*leg))
        if q.path == "/simload/eta":                 # read once per release request
            v = XP.read_named("SimLoadManager/eta_total_sec")
            return self.send_json({"sec": v if isinstance(v, (int, float)) and v > 0 else None})
        if q.path.startswith("/airport/") or q.path in ("/atc/taxi", "/xp/live"):   # live taxi map, read only
            if not taxi_map_on():
                return self.send_json({"off": True}, 404)
            if q.path == "/xp/live":
                return self.send_json(xp_live())
            if q.path == "/atc/taxi":
                return self.send_json(atc_taxi_view())
            icao = q.path[len("/airport/"):].upper()
            if not re.fullmatch(r"[A-Z0-9]{3,7}", icao):
                return self.send_json({"error": "bad ICAO"}, 400)
            st, val = AIRPORTS.get(icao, raw=True)        # never builds in this thread
            if st == "building":
                return self.send_json({"building": True}, 202)
            if st == "error":
                return self.send_json({"error": val, "icao": icao}, 404)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(val)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return self.wfile.write(val)
        if q.path.startswith("/globe/"):                     # globe map imagery and labels, read only
            f = globe_file(q.path[len("/globe/"):])
            if not f:
                return self.send_error(404)
            try:
                with open(f, "rb") as fh:
                    body = fh.read()
            except OSError:
                return self.send_error(404)
            self.send_response(200)
            self.send_header("Content-Type", "application/json" if f.endswith(".json") else "image/jpeg")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "max-age=604800, immutable")
            self.end_headers()
            return self.wfile.write(body)
        if q.path.startswith("/xp/api/v2/"):                # read-only passthrough to X-Plane
            try:
                st, body = XP.raw(self.path[3:])
            except Exception as e:
                return self.send_json({"error": str(e)[:200]}, 502)
            self.send_response(st)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            return self.wfile.write(body)
        self.send_error(404)

    def plugin_link(self):
        """The plugin's own connection. A web page cannot open it: browsers never let a page set Upgrade."""
        if self.headers.get("Upgrade") != pluglink.PROTO or self.headers.get("Origin") is not None:
            return self.send_error(400)
        if not feature("plugin"):
            return self.send_error(403, "Switched off in Settings")
        self.close_connection = True
        self.connection.settimeout(None)
        self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.connection.sendall(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: " + pluglink.PROTO +
                                 "\r\nConnection: Upgrade\r\n\r\n").encode())
        LINK.serve(self.rfile, self.connection.sendall)

    def do_POST(self):
        q = urllib.parse.urlparse(self.path)
        port = self.server.server_address[1]
        if not self._host_ok() or not self._user_ok() or \
           self.headers.get("Origin") not in (None, f"http://127.0.0.1:{port}", f"http://localhost:{port}"):
            return self.send_error(403)
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n > STORAGE_MAX_BYTES:
                return self.send_error(413)
            data = json.loads(self.rfile.read(n) or b"{}") if n else {}
        except Exception:
            return self.send_error(400)
        if q.path == "/api/v1/message":              # another program's message for the pilot (key needed)
            if API is None:
                return self.send_json({"ok": False, "error": "starting"}, 503)
            if not API.authorized(self.headers.get("Authorization")):
                return self.send_json({"ok": False, "error": "key missing or wrong (see integration.json)"}, 401)
            code, why = API.post_message(data)
            return self.send_json({"ok": not why, "error": why}, code)
        if q.path == "/api/v1/integrations":         # Settings on the page: adapters on or off, the developer key
            why = API.set(data) if API is not None else "starting"
            return self.send_json(dict(API.view() if API is not None else {}, ok=not why, error=why), 200 if not why else 400)
        if q.path == "/storage/sync":                # one client's changes in, the merged state out
            if not isinstance(data, dict):
                return self.send_json({"ok": False, "error": "bad request"}, 400)
            since = data.get("since") if isinstance(data.get("since"), int) else None
            r = sync_storage(DATA_DIR, data.get("changes") or [], since)
            if not r.get("ok"):
                log(f"page storage sync refused: {r.get('error')}")
            return self.send_json(r, 200 if r.get("ok") else 400)
        if q.path == "/storage/save":                # compatibility: an older page's whole storage, age unknown
            r = save_storage(DATA_DIR, data.get("items") if isinstance(data, dict) else None)
            if not r.get("ok"):
                log(f"page storage not saved: {r.get('error')}")
            return self.send_json(r, 200 if r.get("ok") else 409)
        if q.path == "/logbook/export":             # writes LOGBOOK_CSV only, from the server's own copy
            r = export_logbook(DATA_DIR)
            if not r.get("ok"):
                log(f"logbook export failed: {r.get('error')}")
            return self.send_json(r, 200 if r.get("ok") else 500)
        if q.path == "/ff/arm" and data.get("id"):
            FOLLOW.arm(data)
        elif q.path == "/ff/disarm":
            FOLLOW.disarm(data.get("id"))
        elif q.path == "/ff/reset":
            FOLLOW.reset()
        elif q.path == "/ff/crew":                   # Change flight: the cockpit as it is now is the new start
            FOLLOW.crew_reset()
        elif q.path == "/update/start":              # the update chip: download, check, install, restart
            return self.send_json({"error": update_start()})
        elif q.path == "/doctor/fix":
            return self.send_json({"error": doctor_fix(str(data.get("id") or "") if isinstance(data, dict) else "")})
        elif q.path == "/ff/skipgate":
            FOLLOW.set_skip_gate()
        elif q.path == "/acars/logon":
            err = ACARS.set_logon(str(data.get("code") or ""))
            return self.send_json(dict(ACARS.state(), error=err))
        elif q.path == "/acars/flight":
            ACARS.set_flight(data if isinstance(data, dict) else None)
            return self.send_json(ACARS.state())
        elif q.path == "/acars/features":
            err = ACARS.set_feature(str(data.get("key") or ""), bool(data.get("on")))
            return self.send_json(dict(ACARS.state(), error=err))
        elif q.path == "/acars/ask":
            err = ACARS.desk_request(data.get("code") if isinstance(data, dict) else None)
            return self.send_json(dict(ACARS.state(), error=err))
        elif q.path == "/xp/settings":
            err = SETTINGS.set(str(data.get("key") or ""), data.get("value"))
            if not err:
                apply_settings()
                STATUS_CACHE["v"] = None
            return self.send_json(settings_view(err))
        elif q.path == "/plugin/install":            # copy the built plugin into X-Plane, or take it out again
            out = isinstance(data, dict) and data.get("remove") is True
            xdir = SETTINGS.xplane_dir()[0]
            err = "Close X-Plane first" if process_running() else \
                xplink.plugin_remove(xdir, DATA_DIR) if out else xplink.plugin_install(xdir, PLUGIN_SRC, DATA_DIR)
            if not err:                               # Remove is the pilot's choice: the self-repair respects it
                mark = os.path.join(DATA_DIR, USER_REMOVED)
                try:
                    if out:
                        open(mark, "w").close()
                    elif os.path.exists(mark):
                        os.remove(mark)
                except OSError:
                    pass
            log("plugin " + ("remove" if out else "install") + ": " + (err or "done"))
            STATUS_CACHE["v"] = None
            return self.send_json(settings_view(err))
        elif q.path == "/pilot":
            err = PILOT.save(data)
            log("pilot: " + (err or "saved"))
            return self.send_json(pilot_view(err))
        elif q.path == "/app/focus":                 # a second start on Linux: bring the window up
            return self.send_json({"ok": bool(APP_WIN and APP_WIN._focus())})
        elif q.path == "/acars/next":
            err = ACARS.set_next(data if isinstance(data, dict) else None)
            return self.send_json(dict(ACARS.state(), error=err))
        elif q.path == "/acars/widthtest":
            err = ACARS.width_test()
            return self.send_json(dict(ACARS.state(), error=err))
        elif q.path == "/acars/resend":
            err = ACARS.resend(str(data.get("id") or ""))
            return self.send_json(dict(ACARS.state(), error=err))
        elif q.path == "/position":                  # read-only: the page sends its station coordinates
            st = data.get("stations") if isinstance(data, dict) else None
            if not USE_SIM_POSITION or not feature("simPos"):
                return self.send_json({"enabled": False})
            return self.send_json(locate(sim_position(XP), st if isinstance(st, dict) else {}))
        elif q.path == "/fms/save":
            return self.send_json(save_fms(str(data.get("directory") or ""), str(data.get("link") or ""),
                                           str(data.get("fallback") or "")))
        else:
            return self.send_error(404)
        return self.send_json(FOLLOW.snapshot())

    def api_get(self, what, qs):
        if API is None:
            return self.send_json({"error": "starting"}, 503)
        one = lambda k, d="": (qs.get(k) or [d])[0]
        if what == "":
            return self.send_json({"api": integrations.API, "app": "Dispatcher", "version": VERSION,
                                   "read": ["status", "flight", "messages?since=<id>", "events?since=<n>&wait=<s>", "integrations"],
                                   "write": ["POST message {from, text} with Authorization: Bearer <key>"],
                                   "datarefs": ["dispatcher/flight/number", "dispatcher/flight/callsign", "dispatcher/flight/origin",
                                                "dispatcher/flight/destination", "dispatcher/flight/alternate", "dispatcher/flight/aircraft",
                                                "dispatcher/flight/stand", "dispatcher/flight/phase", "dispatcher/message/text",
                                                "dispatcher/message/header", "dispatcher/connected", "dispatcher/inbox (write)"]})
        if what == "status":
            return self.send_json(API.status())
        if what == "flight":
            return self.send_json({"flight": API.flight()})
        if what == "messages":
            return self.send_json({"messages": API.messages(one("since"))})
        if what == "events":
            try:
                since, wait = int(one("since", "0")), float(one("wait", "0"))
            except ValueError:
                return self.send_json({"error": "since and wait are numbers"}, 400)
            return self.send_json(API.wait(since, wait))
        if what == "integrations":
            return self.send_json(API.view())
        return self.send_json({"error": "no such endpoint", "see": "/api/v1"}, 404)

    def proxy(self, target):
        try:
            code, body, hdr = sb_fetch(target)
        except ValueError:
            return self.send_error(403, "Only SimBrief is allowed")
        except Exception as e:
            return self.send_error(502, str(e)[:200])
        ctype = (hdr.get("Content-Type") if hdr else None) or "application/json"
        if not re.match(r"(?i)\s*(application/(json|xml|octet-stream)|text/(xml|plain))\b", ctype):
            ctype = "text/plain; charset=utf-8"           # data only: a page from elsewhere never runs at Dispatcher's address
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


# ── window ───────────────────────────────────────────────────────────────────
def find_browser():
    if not plat.WIN:
        return plat.linux_browser()
    pf, pf86, la = (os.environ.get(k, "") for k in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"))
    for p in (
        os.path.join(pf86, r"Microsoft\Edge\Application\msedge.exe"),
        os.path.join(pf, r"Microsoft\Edge\Application\msedge.exe"),
        os.path.join(pf, r"Google\Chrome\Application\chrome.exe"),
        os.path.join(pf86, r"Google\Chrome\Application\chrome.exe"),
        os.path.join(la, r"Google\Chrome\Application\chrome.exe"),
    ):
        if p and os.path.isfile(p):
            return p
    return shutil.which("msedge") or shutil.which("chrome")


# ── app window (pywebview 6.2.1 on WebView2) ────────────────────────────────
ICON = os.path.join(HERE, "Dispatcher.ico" if plat.WIN else "Dispatcher.png")
APP_GEOMETRY = os.path.join(DATA_DIR, "app_window.json")       # size, position, maximized
APP_STORAGE = os.path.join(DATA_DIR, "webview2")               # the app window's own browser profile
APP_MIN = (900, 600)
SIMBRIEF_OPEN = re.compile(r"^https://((dispatch\.|www\.)?simbrief\.com/|www\.hoppie\.nl/acars/system/(register|account)\.html$)", re.I)


def webview2_runtime():
    """Installed WebView2 Runtime version, or None (registry keys documented by Microsoft)."""
    if not plat.WIN:
        return None
    import winreg
    guid = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    for root, key in ((winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\WOW6432Node\\Microsoft\\EdgeUpdate\\Clients\\" + guid),
                      (winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\Microsoft\\EdgeUpdate\\Clients\\" + guid),
                      (winreg.HKEY_CURRENT_USER, "Software\\Microsoft\\EdgeUpdate\\Clients\\" + guid)):
        try:
            with winreg.OpenKey(root, key) as k:
                v = winreg.QueryValueEx(k, "pv")[0]
                if v and v != "0.0.0.0":
                    return v
        except OSError:
            continue
    return None


def app_window_problem():
    """None when the app window can run, else why not (then Edge is used)."""
    try:
        import webview  # noqa: F401
    except Exception as e:
        return f"pywebview not available ({type(e).__name__})"
    if plat.WIN and not webview2_runtime():
        return "WebView2 Runtime not installed"
    if not plat.WIN and not linux_web_view():
        return "no web view on this system (WebKitGTK with python3-gi, or PyQt with QtWebEngine)"
    return None


def linux_web_view():
    """The toolkit pywebview can use on this Linux: "gtk", "qt" or "" (then the browser window is used)."""
    import importlib.util
    try:
        if importlib.util.find_spec("gi"):
            import gi
            for v in ("4.1", "4.0"):
                try:
                    gi.require_version("WebKit2", v)
                    return "gtk"
                except ValueError:
                    continue
    except Exception:
        pass
    try:
        if importlib.util.find_spec("qtpy") and any(importlib.util.find_spec(q) and importlib.util.find_spec(q + ".QtWebEngineWidgets")
                                                    for q in ("PyQt6", "PyQt5")):
            return "qt"
    except Exception:
        pass
    return ""


def load_geometry():
    try:
        g = json.load(open(APP_GEOMETRY, encoding="utf-8"))
        w, h, x, y = int(g["width"]), int(g["height"]), int(g["x"]), int(g["y"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not plat.WIN:                                  # the window manager places it
        return {"width": max(w, APP_MIN[0]), "height": max(h, APP_MIN[1]), "x": None, "y": None,
                "maximized": bool(g.get("maximized"))}
    # still on a screen? (virtual desktop = all monitors)
    vx, vy = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)
    vw, vh = user32.GetSystemMetrics(78), user32.GetSystemMetrics(79)
    if w < APP_MIN[0] or h < APP_MIN[1] or x + 100 > vx + vw or y + 40 > vy + vh or x + w < vx + 100 or y < vy - 10:
        return None
    return {"width": w, "height": h, "x": x, "y": y, "maximized": bool(g.get("maximized"))}


APP_WIN = None                    # the open window's AppApi


class AppApi:
    """Called from the page's title bar (window.pywebview.api). Attributes starting with
    "_" are not exposed to the page (pywebview skips them)."""

    def __init__(self):
        self._win = None
        self._max = False
        self._normal = None                   # last size/position while not maximized

    def _fit_maximized(self):
        # A borderless WinForms form maximizes over the taskbar: limit it to the work area
        # of the screen it is on (MaximizedBounds is relative to that screen).
        if not plat.WIN:
            return
        try:
            from System import Action
            from System.Drawing import Rectangle
            from System.Windows.Forms import Screen
            form = self._win.native

            def fit():
                scr = Screen.FromControl(form)
                wa, b = scr.WorkingArea, scr.Bounds
                form.MaximizedBounds = Rectangle(wa.X - b.X, wa.Y - b.Y, wa.Width, wa.Height)
            form.Invoke(Action(fit))
        except Exception as e:
            log(f"app window: work-area fit failed: {type(e).__name__}: {e}")

    def minimize(self):
        self._win.minimize()

    def is_maximized(self):
        return self._max

    def toggle_maximize(self):
        # The flag changes BEFORE the window does: the resize events in between must not
        # record the maximized size as the normal one (or vice versa).
        if self._max:
            self._max = False
            self._win.restore()
        else:
            self._track()                      # the normal size, just before maximizing
            self._max = True
            self._fit_maximized()
            self._win.maximize()
        return self._max

    def close(self):
        self._win.destroy()

    def resize_to(self, width, height):
        if not self._max:
            self._win.resize(max(APP_MIN[0], int(width)), max(APP_MIN[1], int(height)))
        return True

    def open_external(self, url):
        """SimBrief opens in the default browser (WebView2 popups are not kept in the app)."""
        url = str(url or "")
        if not (SIMBRIEF_OPEN.match(url) or update.PAGE.match(url)):   # SimBrief, Hoppie, this program's release page
            return False
        import webbrowser
        return bool(webbrowser.open(url))

    def _set_page_visible(self, visible):
        """Minimized: hide the WebView2 control (its Visible drives CoreWebView2Controller.IsVisible),
        so the page reports document.hidden and pauses its timers; shown again on restore."""
        if not plat.WIN:
            return
        try:
            from System import Action
            form = self._win.native
            wv = getattr(form, "webview", None)
            if wv is not None:
                form.BeginInvoke(Action(lambda: setattr(wv, "Visible", bool(visible))))
        except Exception as e:
            log(f"app window: page visibility not set: {type(e).__name__}: {e}")

    def _focus(self):
        try:
            self._win.restore()
            self._win.show()
            return True
        except Exception as e:
            log(f"app window: focus failed: {type(e).__name__}: {e}")
            return False

    # window events
    def _track(self, *a):
        if self._win is not None and not self._max:
            try:
                self._normal = {"width": self._win.width, "height": self._win.height, "x": self._win.x, "y": self._win.y}
            except Exception:
                pass

    def _save(self, *a):
        self._track()
        g = dict(self._normal or {}, maximized=self._max)
        if "width" in g:
            try:
                os.makedirs(DATA_DIR, exist_ok=True)
                with open(APP_GEOMETRY + ".tmp", "w", encoding="utf-8") as f:
                    json.dump(g, f)
                os.replace(APP_GEOMETRY + ".tmp", APP_GEOMETRY)
            except OSError as e:
                log(f"app window: geometry not saved: {e}")


def app_url():
    """The window's address. v = index.html's modification time, so a changed page is a new
    address and can never come out of a copy the window cached before the change."""
    try:
        v = int(os.path.getmtime(os.path.join(HERE, "index.html")))
    except OSError:
        v = 0
    return URL + f"?app=1&v={v}"


def run_app_window():
    """Show Dispatcher in its own frameless window; returns when the window is closed."""
    global APP_WIN
    import webview
    # The window carries Dispatcher.ico (pywebview sets it on the WinForms form). No own
    # taskbar ID: started from the Start menu / Desktop shortcut it groups with that shortcut.
    # first start: wide enough for the wide desk layout (1400 px and up)
    g = load_geometry() or {"width": 1600, "height": 1000, "x": None, "y": None, "maximized": False}
    api = AppApi()
    win = webview.create_window(
        TITLE, app_url(), js_api=api, width=g["width"], height=g["height"], x=g["x"], y=g["y"],
        min_size=APP_MIN, frameless=plat.WIN, easy_drag=False, shadow=False,  # shadow=False: square corners; Linux: the desktop's frame
        background_color="#000000", text_select=True, zoomable=True)
    api._win = win
    APP_WIN = api
    api._normal = {k: g[k] for k in ("width", "height", "x", "y")} if g.get("x") is not None else None
    win.events.moved += api._track
    win.events.resized += api._track
    win.events.maximized += lambda *a: (setattr(api, "_max", True), api._set_page_visible(True))
    win.events.restored += lambda *a: (setattr(api, "_max", False), api._set_page_visible(True))
    win.events.minimized += lambda *a: api._set_page_visible(False)
    win.events.closing += api._save

    def started():
        if not win.events.shown.wait(15):
            return
        # pywebview sizes the form before removing its border, so a frameless window ends up
        # border-sized smaller than asked (16x39 px here) and would shrink on every launch:
        # set the exact saved size once it is shown, before any maximize.
        try:
            if (win.width, win.height) != (g["width"], g["height"]):
                win.resize(g["width"], g["height"])
        except Exception as e:
            log(f"app window: size not set: {type(e).__name__}: {e}")
        api._track()
        if g.get("maximized"):
            api.toggle_maximize()
    os.makedirs(APP_STORAGE, exist_ok=True)
    log("app window (pywebview, " + ("WebView2 " + str(webview2_runtime()) if plat.WIN else "the system's web view") + ")")
    webview.start(started, gui="edgechromium" if plat.WIN else (linux_web_view() or None), private_mode=False, storage_path=APP_STORAGE,
                  icon=ICON if os.path.isfile(ICON) else None)


def port_in_use():
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def ours_on_port():
    """Is it an Dispatcher (or the older Dispatcher) that answers on the port?"""
    try:
        with urllib.request.urlopen(URL, timeout=5) as r:
            head = r.read(4096).decode("utf-8", "replace")
        return bool(re.search(r"<title>\s*(Dispatcher|(AC|Flip) Dispatch)", head, re.I))
    except (OSError, ValueError, http.client.HTTPException):
        return False


def open_url():
    if plat.WIN:
        os.startfile(URL)
    else:
        import webbrowser
        webbrowser.open(URL)


def single_instance():
    """(something to keep while the program runs, True when this is the only one)."""
    if plat.WIN:
        kernel32.CreateMutexW.restype = wt.HANDLE
        h = kernel32.CreateMutexW(None, False, MUTEX_NAME)
        return h, ctypes.get_last_error() != 183          # ERROR_ALREADY_EXISTS
    os.makedirs(DATA_DIR, exist_ok=True)
    f = plat.linux_lock(os.path.join(DATA_DIR, "dispatcher.lock"))
    return f, f is not None


def release_instance(h):
    if plat.WIN:
        kernel32.CloseHandle(h)
    elif h:
        h.close()


def open_window(browser):
    args = [browser, f"--app={URL}", f"--user-data-dir={PROFILE}",
            "--no-first-run", "--no-default-browser-check", "--window-size=1400,900",
            # Keep the page's timers running when the window is minimized or covered, so
            # company messages (delay reports, next leg, NEXT at start of day) never lag.
            "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
            "--disable-backgrounding-occluded-windows"]
    return subprocess.Popen(args)


def focus_existing(timeout=8.0):
    if not plat.WIN:
        try:
            with urllib.request.urlopen(urllib.request.Request(URL + "app/focus", data=b"{}"), timeout=timeout) as r:
                return bool(json.loads(r.read()).get("ok"))
        except (OSError, ValueError):
            return False
    end = time.time() + timeout
    while time.time() < end:
        wins = find_app_windows()
        if wins:
            focus_window(wins[0])
            return True
        time.sleep(0.25)
    return False


def window_still_open():
    """After an update in a browser window: is that window still there (it asks /update every few seconds)?"""
    if plat.WIN and find_app_windows():
        return True
    end = time.time() + 12
    while time.time() < end:
        if time.time() - PAGE_SEEN[0] < 6:
            return True
        time.sleep(0.3)
    return False


def main():
    mutex, first = single_instance()
    if not first:
        log("second launch: focusing the open window")
        if not focus_existing():
            b = find_browser()
            if b: open_window(b)                          # first instance has no window yet/anymore
            elif not plat.WIN: open_url()
        return
    browser = find_browser()
    os.makedirs(DATA_DIR, exist_ok=True)                  # first start on this PC: the log needs it already
    plat.private_dir(DATA_DIR)
    log_trim()
    if port_in_use() and not ours_on_port():
        who = plat.port_owner(PORT)
        log(f"port {PORT} is used by another program: {who or 'unknown'}")
        return plat.alert(TITLE, f"Dispatcher cannot start: {who or 'another program'} already uses port {PORT} on this "
                                 f"computer.\n\nClose that program, then start Dispatcher again.")
    if port_in_use():                                     # an older one that this start could not see
        log("port 8797 already served by another Dispatcher; opening a window onto it")
        if browser: open_window(browser)
        else: open_url()
        return
    global ACARS
    SETTINGS.load()
    apply_settings()
    ACARS = acars.Acars(XP, FOLLOW, DATA_DIR, XPLANE_DIR, log)
    ACARS.opts = lambda: SETTINGS.v
    start_api()
    update_result()
    update_cleanup()                                      # an earlier update's download and old copy
    threading.Thread(target=repair_loop, daemon=True).start()
    LINK.log, LINK.on_ask, LINK.on_plan = log, plugin_ask, plugin_plan
    LINK.on_inbox = lambda text: ACARS.external("X-PLANE", text)
    LINK.enabled = lambda: feature("plugin")
    threading.Thread(target=plugin_loop, daemon=True).start()
    why = plat.write_launch(DATA_DIR, sys.executable, os.path.abspath(__file__), PORT)
    if why:
        log("plugin.ini not written: " + why)
    try:                                                  # X-Plane crash capture + session ledger
        if plat.WIN:                                      # it reads Windows' own crash records
            import crash_watch
            crash_watch.start(XPLANE_DIR, CRASH_DIR, log, process_running, lambda: feature("crashWatch"))
    except Exception as e:                                # never let it stop Dispatcher
        log(f"crash watch not started: {e}")
    if OANS_ROUTE:                                        # ATC taxi route file for the ToLiss OANS plugin
        OANS.start()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    log("started")
    if APP_WINDOW:
        why = app_window_problem()
        if why is None:
            try:
                run_app_window()                          # returns when the window is closed
                log("window closed, shutting down")
                if OANS_ROUTE: OANS.stop()
                server.shutdown()
                release_instance(mutex)
                return
            except Exception as e:
                log(f"app window failed ({type(e).__name__}: {e}) - using Edge")
                WINDOW_WHY[0] = "failed"
        else:
            log(f"app window not available ({why}) - using Edge")
    if "--updated" in sys.argv[1:] and window_still_open():  # the browser window of the old version reloads by itself
        log("update: the open window came back")
        while find_app_windows() if plat.WIN else time.time() - PAGE_SEEN[0] < 180:
            time.sleep(2)
        log("window closed, shutting down")
        if OANS_ROUTE: OANS.stop()
        server.shutdown()
        release_instance(mutex)
        return
    if not browser:
        open_url()
        threading.Event().wait()
    os.makedirs(PROFILE, exist_ok=True)
    open_window(browser).wait()
    # Edge can hand the window to a process that was already running for this
    # profile; keep serving for as long as an app window is open.
    time.sleep(2)
    while find_app_windows():
        time.sleep(2)
    log("window closed, shutting down")
    if OANS_ROUTE: OANS.stop()
    server.shutdown()
    release_instance(mutex)


if __name__ == "__main__":
    main()
