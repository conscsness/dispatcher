"""Company ACARS for Dispatcher, over the Hoppie network.

Dispatcher is the company dispatch office: its station (DSP + the inbound station) sends company telexes to
the aircraft (the ToLiss MCDU shows them under MCDU MENU > ATSU > AOC MENU > Received
Messages). It never polls as the aircraft's callsign, because a Hoppie poll takes the
messages out of the aircraft's mailbox. Crew requests come in on its own inbound station.
Both names are made once per installation (stations() below) and kept in acars.json: every pilot on the Hoppie
network has a mailbox of their own, so no installation can read another's requests. The inbound name starts with a
digit, which no ICAO location indicator or ATC station does.

Hoppie usage rules followed (hoppie.nl/acars/system/tech.html):
  * HTTP POST to connect.html, 15 s timeout, no immediate retry after a failed connect;
    a failed RLS or GATE is sent again on a later tick, at least 30 s apart and at most
    3 attempts in total; other telexes get one resend after a few seconds; then manual only;
  * never several requests within 2 s;
  * nothing is sent to an aircraft that is not online: its callsign is pinged first,
    at most once per 45-75 s (randomised), and only while a release is open;
  * a ping does not register the dispatch station as online;
  * the inbound station is polled every 45-75 s (randomised) while X-Plane runs and
    two-way is switched on; the first poll after a start only drains what queued meanwhile.
The logon code is kept only on this PC, encrypted with Windows DPAPI for this user, is
never sent anywhere but hoppie.nl, never shown in full and never logged.

Messages (uppercase, lines of at most 24 characters, AC flight number, date/time Z):
  RLS   dispatch release, once the release is filed in SimBrief and the aircraft is online
  DLA   delay notice, once, only if there is no OUT 15 min after the OFP scheduled off-block
  GATE  arrival gate in cruise, at 35 min to go or top of descent, whichever comes first;
        at the latest 20 min before arrival (a sector flown below FL100)
  STND  after landing (ON, before IN), once per flight: X-Plane ATC's gate differs from the
        company stand; says whether ATC's gate is occupied by a Traffic Global AI (switch atcgate)
"""
import base64, json, math, os, random, re, threading, time
import urllib.error, urllib.parse, urllib.request
import plat
import wx

if plat.WIN:
    import ctypes, ctypes.wintypes as wt

STATION = "DSP0000"                 # replaced by stations() at start: DSP + RX_STATION
# Test hook: the offline test points this at a local fake. Never set in normal use.
HOPPIE_URL = os.environ.get("ACD_HOPPIE_URL") or "https://www.hoppie.nl/acars/system/connect.html"
MCDU_W = 24     # ToLiss AOC MSG DISPLAY width, measured live: a long word hard-breaks after col 24
LINE = MCDU_W
GATE_TBA = "GATE TBA - CONTACT RAMP ON ARRIVAL"
DEP_DELAY_S = 15 * 60          # DLA only when still no OUT 15 min after scheduled off-block
GATE_AT_MIN = 35               # arrival gate at 35 min to go (or top of descent if sooner)
GATE_LATE_MIN = 20             # fallback: no GATE yet and 20 min to go while airborne (any altitude)
EXCLUDED_REMARKS = re.compile(r"FUEL|W&B|WEIGHT|BALANCE|LOADSHEET", re.I)

RX_STATION = "0000"            # inbound mailbox (ToLiss STATION field takes exactly 4 characters); see stations()
STATION_RE = re.compile(r"[0-9][A-Z0-9]{3}")


def stations(cfg):
    """This installation's (dispatch station, inbound station), made once and kept in cfg["rx"].
    A digit first, then three letters or digits: 10 x 36^3 names, none of them an ICAO code or ATC station."""
    rx = cfg.get("rx") if isinstance(cfg.get("rx"), str) else ""
    if not STATION_RE.fullmatch(rx):
        r = random.SystemRandom()
        rx = r.choice("123456789") + "".join(r.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(3))
        cfg["rx"] = rx
    return "DSP" + rx, rx
# the airline's joint-venture partners (United, Lufthansa, Swiss, Austrian, Brussels): first choice at an airport
# whose data name no the airline stand that fits.
PARTNERS = {"UAL", "DLH", "SWR", "AUA", "BEL"}
HUBS = ("CYYZ", "CYUL", "CYVR", "CYYC")
FEATURES = {"wx": True, "divert": True, "cnx": True, "next": True, "twoway": True, "atcgate": True, "taxiMap": True, "oansRoute": True,
            # 10 Dec 2026, X-Plane settings on the page:
            "mcduTx": True,      # send telexes to the aircraft's MCDU
            "desk": True,        # no datalink (aircraft, no code, sending off): show the messages on the page only
            "deskAsk": True,     # "Ask ops" buttons on the page
            "boardHold": True,   # no OUT while SimLoad Manager is boarding
            "planCheck": True,   # say so when X-Plane's ATC has another route than the OFP
            "fixNames": True,    # waypoint names on the flight map
            "loadPanel": True,   # live passengers, cargo, fuel and CG
            "simPos": True,      # "Use my position"
            # 10 Dec 2026, after the audit against X-Plane's manuals:
            "plugin": True,      # take X-Plane's data from the Dispatcher plugin when it is there
            "inEngines": True,   # IN is the parking brake time, logged once the engines or the beacon are off
            "wxReal": True,      # no automatic weather messages while X-Plane flies in preset weather
            # 10 Dec 2026, crew aboard:
            "crewSeat": True,    # filing and rerolling go away once the crew works in the cockpit
            "anyStand": True,    # an airport whose data name no the airline stand: another airline stand that fits
            "acDetect": True,    # the aircraft list shows what is installed in X-Plane
            "doctor": True,      # look for problems in the background and count them on the button
            "autoRepair": True,
            "crashWatch": True,  # Windows: after an X-Plane crash, copy its logs and Windows' crash record into the data folder
            "updateCheck": True} # once a day, ask the program's own GitHub repository whether a newer version is there  # repairs that cannot do harm run by themselves (selfcheck.py, repair_loop)
# taxiMap: live taxi map endpoints in Dispatcher.pyw; oansRoute: ATC route file for the ToLiss OANS plugin
DESK = "DESK"                  # "to" of a message shown on the page only
NO_LINK = re.compile(r"B[37]\d|MD8")   # the Boeings and the MD-80 have no company datalink: messages stay on the page
LINK_OF = {"A321": "A321", "A21N": "XLR", "A333": "A330", "DH8D": "Q400"}   # release type -> settings "links" key
WX_EVERY_S = 10 * 60           # en-route weather check, at most every 10 min
WX_PER_APT_S = 30 * 60         # at most one weather message per airport per 30 min
WX_CACHE_S = 60                # weather data reused for at most 60 s
STALE_REQ_S = 10 * 60
SIM_CHECK_S = 30               # X-Plane up/down check; Hoppie stops within ~30 s of X-Plane closing
RETRY_TYPES = ("RLS", "GATE")  # a failed RLS / GATE is sent again on a later tick ...
TELEX_MAX_TRIES = 3            # ... at most 3 attempts in total ...
TELEX_RETRY_S = 30             # ... at least 30 s apart (each one still 2.2 s spaced and online-checked)
GATE_RETRY_S = 120             # Traffic Global not readable: choose the gate once more, 2 min later

if plat.WIN:
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


# The ToLiss ignores line breaks, collapses repeated spaces and word-wraps at 24 columns.
# So every telex is built as rows of exactly 24 characters that never end in a space:
# label/value rows use dot leaders, headers and sign-offs dash padding, free text dot
# padding. Rows are sent joined by one space, so the aircraft's own word-wrap breaks
# exactly between rows.
def row_kv(label, value):
    label, value = clean(label).strip(), clean(value).strip()
    fill = MCDU_W - len(label) - len(value)
    if fill < 1:
        return row_text(f"{label} {value}")
    return [label + "." * fill + value]


def row_text(text, pad="."):
    return [l.ljust(MCDU_W, pad) for l in wrap(text, MCDU_W)]


def row_head(text):
    return row_text(text, "-")


def mcdu_packet(text):
    return " ".join(r for r in str(text).split("\n") if r)


# ── local secret (DPAPI, current Windows user only) ──────────────────────────
if plat.WIN:
    class _BLOB(ctypes.Structure):
        _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data, protect):
    if not plat.WIN:                                   # the keyring, else a file only this user can read
        return plat.linux_protect(data) if protect else plat.linux_unprotect(data)
    buf = ctypes.create_string_buffer(data, len(data))
    src = _BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    dst = _BLOB()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    ok = fn(ctypes.byref(src), None, None, None, None, 0x1, ctypes.byref(dst))  # UI_FORBIDDEN
    if not ok:
        raise OSError("DPAPI failed")
    try:
        return ctypes.string_at(dst.pbData, dst.cbData)
    finally:
        kernel32.LocalFree(dst.pbData)


def mask(code):
    return ("•" * 4 + code[-4:]) if code else ""


# ── telex formatting ─────────────────────────────────────────────────────────
def clean(s):
    s = str(s or "").upper().replace("—", "-").replace("–", "-").replace("→", "-").replace("·", " ")
    s = s.encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Z0-9 .,:;/()+\-'?]", " ", s).replace("_", " ")


def wrap(text, width=LINE):
    out = []
    for para in str(text).split("\n"):
        words, line = clean(para).split(), ""
        if not words:
            continue
        for w in words:
            while len(w) > width:
                if line: out.append(line); line = ""
                out.append(w[:width]); w = w[width:]
            if not line: line = w
            elif len(line) + 1 + len(w) <= width: line += " " + w
            else: out.append(line); line = w
        if line: out.append(line)
    return out


def zstamp(epoch):
    t = time.gmtime(epoch)
    return time.strftime("%d%b", t).upper() + " " + time.strftime("%H%MZ", t)


def hhmmz(epoch):
    return time.strftime("%H%MZ", time.gmtime(epoch))


def hm(minutes):
    minutes = int(round(minutes))
    return f"{minutes // 60}H{minutes % 60:02d}"


def nm_between(la1, lo1, la2, lo2):
    p1, p2 = math.radians(la1), math.radians(la2)
    dp, dl = p2 - p1, math.radians(lo2 - lo1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 3440.065 * math.asin(math.sqrt(a))


def m_between(la1, lo1, la2, lo2):
    return nm_between(la1, lo1, la2, lo2) * 1852.0


# A leg as the page sends it: "ac" is the ICAO type (A333, A321, DH8D) for the stand size class,
# "acName" the display name used in telex text ("A330-300").
LEG_KEYS = ("flt", "cs", "dep", "dest", "ac", "acName", "std", "blockMin", "pax", "cap")


def fno(f):
    """The flight number as the release shows it: the first two letters of its own callsign, then the number
    (a release issued before the installation had its own airline code keeps the code it was issued with)."""
    cs = str(f.get("cs") or "").upper()
    return (cs[:2] if re.match(r"[A-Z]{3}", cs) else "") + str(f.get("flt") or "")


def ac_text(f):
    return f.get("acName") or f.get("ac") or ""


def telex_release(f, now):
    R = row_head(f"{fno(f)} DISPATCH RELEASE") + row_text(zstamp(now))
    R += row_kv("CALLSIGN", f["cs"]) + row_text(f"{f['dep']}-{f['dest']}") + row_kv("ACFT", ac_text(f))
    if f.get("std"):
        R += row_kv("STD", hhmmz(f["std"]))
    R += row_kv("BLOCK", hm(f["blockMin"])) + row_kv("PAX", f"{f['pax']}/{f['cap']}")
    R += row_kv("RLS", f"{int(f.get('release') or 1):02d}") + row_text("DSP OPS CTR YYZ")
    R += row_head("RELEASED - CAPT AUTH")
    # Remarks are the last section: the full rows above make "RMK" start a new line,
    # and the remark text then wraps naturally on the MCDU, with no dot fill.
    # Only remarks from the real SimBrief OFP (remarksSrc "OFP") are sent; anything else, such
    # as the random remarks older releases still carry, never goes to the aircraft.
    rmk = [r for r in (f.get("remarks") or []) if not EXCLUDED_REMARKS.search(r)] \
        if f.get("remarksSrc") == "OFP" else []
    if rmk:
        lines = wrap("RMK " + " ".join(rmk[:2]), MCDU_W)
        lines[-1] = lines[-1].ljust(MCDU_W, ".")     # only the last remark row: the reminder starts a new row
        R += lines
    R += reminder_rows()
    return "\n".join(R)


def reminder_rows():
    """How to reach dispatch from the ToLiss: PDC page, STATION, STAND codes (24 cols)."""
    return row_text(f"REQ VIA PDC STN {RX_STATION}") + row_text("STAND WX GATE NEXT DLYNN")


def telex_delay(f, std, etd, now):
    R = row_head(f"{fno(f)} DELAY NOTICE") + row_text(zstamp(now)) + row_text(f"{f['dep']}-{f['dest']}")
    R += row_kv("STD", hhmmz(std)) + row_kv("OUT", "NIL") + row_kv("REVISED ETD", hhmmz(etd))
    R += row_text("ADVISE OPS IF UNABLE") + row_head("DSP OPS CTR YYZ")
    return "\n".join(R)


def gate_rows(gate):
    if not gate:
        return row_text(GATE_TBA)
    m = re.search(r"\bGATE\s+(\S+)$", gate)
    if m:                                       # "TERMINAL 1 GATE C15" -> GATE....C15
        return row_kv("GATE", m.group(1))
    return row_kv("STAND", re.sub(r"^STAND\s+", "", gate))


def connections(f):
    """Connecting passengers at an the airline hub: a stable share (25-40 %) of the release's
    own pax figure, derived from the release id so every message agrees."""
    if f.get("dest") not in HUBS or not f.get("pax"):
        return None
    h = sum(ord(c) * (i + 1) for i, c in enumerate(str(f.get("id") or f.get("cs")))) % 16
    return int(round(int(f["pax"]) * (0.25 + h / 100.0)))


def telex_gate(f, gate, eta, now, cnx=None):
    R = row_head(f"{fno(f)} ARRIVAL INFO") + row_text(zstamp(now))
    R += row_kv("DEST", f["dest"]) + row_kv("ETA", hhmmz(eta)) + gate_rows(gate)
    if cnx:
        R += row_kv("CNX PAX", f"{cnx}/{f['pax']}")
    R += row_head("DSP OPS CTR YYZ")
    return "\n".join(R)


def telex_stand(f, atc, mine, occupied, now):
    """After landing: X-Plane ATC gave another gate than the company stand. `occupied` True adds
    the occupied row; False (free) or None (ATC's gate not in the stands index) leaves it out."""
    R = row_head(f"{fno(f)} STAND CHANGE") + row_text(zstamp(now)) + row_kv("ATC GATE", atc)
    if occupied:
        R += row_text("ATC GATE OCCUPIED")
    R += row_kv("COMPANY STAND", mine) + row_text("TAXI TO COMPANY STAND") + row_head("DSP OPS CTR YYZ")
    return "\n".join(R)


def telex_wx(f, icao, role, s, old_cat, reasons, now):
    R = row_head(f"{fno(f)} WX UPDATE") + row_text(zstamp(now))
    R += row_kv(role, icao) + row_kv("CAT", f"{s['cat']} (WAS {old_cat})" if old_cat and old_cat != s["cat"] else s["cat"])
    R += row_kv("WIND", wx.wind_str(s))
    for r in reasons:
        R += row_text(r)
    R += row_head("DSP OPS CTR YYZ")
    if s.get("raw"):
        R += wrap(s["raw"], MCDU_W)             # raw METAR last, free-wrapped
    return "\n".join(R)


def telex_divert(f, reason, dest_s, altn, altn_s, now):
    R = row_head(f"{fno(f)} DIVERSION ADVISORY") + row_text(zstamp(now))
    R += row_kv("DEST", f["dest"]) + row_text(reason)
    if dest_s:
        R += row_text(wx.short(dest_s))
    if altn and altn_s:
        R += row_kv("OFP ALTN", altn) + row_text(wx.short(altn_s)) + row_kv("WIND", wx.wind_str(altn_s))
    elif altn:
        R += row_kv("OFP ALTN", altn) + row_text("ALTN WX NOT AVAILABLE")
    else:
        R += row_text("NO ALTN IN OFP - CONTACT OPS")
    R += row_text("ADVISORY ONLY - CAPT DECISION") + row_head("DSP OPS CTR YYZ")
    if altn_s and altn_s.get("raw"):
        R += wrap(altn_s["raw"], MCDU_W)
    return "\n".join(R)


def next_rows(n):
    return (row_kv("FLT", fno(n)) + row_kv("CALLSIGN", n["cs"]) + row_text(f"{n['dep']}-{n['dest']}")
            + row_kv("ACFT", ac_text(n)) + row_kv("STD", hhmmz(n["std"])) + row_kv("BLOCK", hm(n["blockMin"]))
            + row_kv("PAX", f"{n['pax']}/{n['cap']}"))


def telex_next(f, n, now):
    R = row_head(f"{fno(f)} NEXT ASSIGNMENT") + row_text(zstamp(now)) + next_rows(n)
    R += row_text("FILE VIA DISPATCHER") + row_head("DSP OPS CTR YYZ")
    return "\n".join(R)


def telex_ack(f, code, rows, now, tail=None):
    who = fno(f) if f and f.get("flt") else STATION
    R = row_head(f"{who} ACK {code}") + row_text(zstamp(now)) + rows + row_head("DSP OPS CTR YYZ")
    if tail:
        R += wrap(tail, MCDU_W)
    return "\n".join(R)


REQ_RE = re.compile(r"REQUEST\s+PREDEP\s+CLEARANCE\s+(\S+)\s+(\S+)\s+TO\s+(\S+)\s+AT\s+(\S+)\s+STAND\s+(\S+)(?:\s+ATIS\b.*)?",
                    re.I)


def parse_request(packet):
    """Departure clearance request of the ToLiss or of X-Plane's A330 -> (callsign, code) or None.
    Codes: WX, GATE, NEXT, DLY5..DLY999. The ATIS letter may be left empty; the A330 can add free text."""
    m = REQ_RE.search(str(packet or ""))
    if not m:
        return None
    code = m.group(5).upper()
    d = re.fullmatch(r"DLY(\d{1,3})", code)
    if d:
        n = int(d.group(1))
        code = f"DLY{n}" if 5 <= n <= 999 else "?"
    elif code not in ("WX", "GATE", "NEXT"):
        code = "?"
    return m.group(1).upper(), code


def bearing(la1, lo1, la2, lo2):
    p1, p2, dl = math.radians(la1), math.radians(la2), math.radians(lo2 - lo1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return math.degrees(math.atan2(y, x)) % 360


# ── apt.dat stands (read only) ───────────────────────────────────────────────
def active_aptdats(xplane_dir):
    """apt.dat files in scenery priority order (custom packs above Global Airports first)."""
    ini = os.path.join(xplane_dir, "Custom Scenery", "scenery_packs.ini")
    out = []
    try:
        lines = open(ini, encoding="utf-8", errors="replace").read().splitlines()
    except OSError:
        lines = []
    for line in lines:
        if not line.startswith("SCENERY_PACK "):
            continue
        p = line[len("SCENERY_PACK "):].strip()
        base = os.path.join(xplane_dir, "Global Scenery", "Global Airports") if p == "*GLOBAL_AIRPORTS*" \
            else os.path.join(xplane_dir, p.replace("/", os.sep))
        for sub in ("Earth nav data", "earth nav data"):
            a = os.path.join(base, sub, "apt.dat")
            if os.path.isfile(a) and os.path.getsize(a) > 200:
                out.append(a); break
    g = os.path.join(xplane_dir, "Global Scenery", "Global Airports", "Earth nav data", "apt.dat")
    if g not in out and os.path.isfile(g):
        out.append(g)
    return out


AC_GATES_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gates.json")
# ICAO aerodrome reference code letter by wingspan (A <15 m, B <24, C <36, D <52, E <65, F <80)
ACFT_CLASS = {"B": ("CRJ7", "CRJX", "E145", "DH8A", "DH8B", "DH8C"),
              "C": ("CRJ9", "A318", "A319", "A320", "A321", "A19N", "A20N", "A21N", "BCS1", "BCS3", "B736", "B737",
                    "B738", "B739", "B37M", "B38M", "B39M", "B3XM", "E170", "E175", "E75L", "E75S", "E190",
                    "E195", "E290", "E295", "DH8D", "AT72", "AT76"),
              "D": ("B752", "B753", "B762", "B763", "B764", "A310"),
              "E": ("A332", "A333", "A338", "A339", "A359", "B772", "B77L", "B77W", "B773", "B788", "B789",
                    "B78X"),
              "F": ("A388", "B748")}
US_PREFIXES = ("K", "PA", "PH", "PG", "TJ", "TI")   # USA incl. Alaska, Hawaii, Guam, Puerto Rico, USVI
# never a company arrival stand: maintenance/base ramps, cargo, hangars, de-icing, GA, airline base areas
NON_PAX = re.compile(r"RAMP|CARGO|HANGAR|DE-?IC|MAINT|\bFBO\b|\bGA\b|^COMPANY\b", re.I)


def acft_class(ac):
    """Aerodrome reference code letter for an ICAO aircraft type, or None if unknown."""
    t = (ac or "").upper().strip()
    return next((k for k, v in ACFT_CLASS.items() if t in v), None)


def arrival_area(dep, dest):
    """Gate area of an arrival at a Canadian airport, by where the flight comes from."""
    d = (dep or "").upper()
    if d.startswith("C"):
        return "domestic"
    if d.startswith(US_PREFIXES):
        return "transborder"
    return "international"


def load_ac_gates(path=AC_GATES_PATH):
    try:
        return json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def log_atc_size(xplane_dir):
    """Current size of Log_ATC.txt (0 if missing): taken at takeoff as the start of this flight."""
    try:
        return os.path.getsize(os.path.join(xplane_dir, "Log_ATC.txt"))
    except OSError:
        return 0


def log_atc_session(xplane_dir):
    """Which X-Plane session Log_ATC.txt belongs to: the file's creation time (X-Plane writes a new
    file at every start; its creation time equals the "X-Plane Started on" line in its header).
    st_birthtime (Python 3.12+ on Windows), else st_ctime, which is the creation time on Windows.
    None if the file is missing."""
    try:
        st = os.stat(os.path.join(xplane_dir, "Log_ATC.txt"))
    except OSError:
        return None
    return round(float(getattr(st, "st_birthtime", st.st_ctime)), 3)


def atc_gate(xplane_dir, start=0, max_bytes=2_000_000, session=None):
    """The stand X-Plane ATC last sent the user's aircraft (p=0) to, read from Log_ATC.txt:
    the end of the latest taxi route ('gate = NAME') or an 'Assigning parking NAME to p=0' line.
    Only bytes from `start` on are read (the file size at this flight's takeoff), so an earlier
    leg in the same X-Plane session is never reported. If the file is now shorter than `start`,
    X-Plane was restarted and the whole new file belongs to this flight. The same holds when
    `session` (log_atc_session() at takeoff) is given and the file now belongs to another session.
    Returns (name, how) or (None, None). Read only."""
    p = os.path.join(xplane_dir, "Log_ATC.txt")
    try:
        size = os.path.getsize(p)
        if start > size or (session is not None and log_atc_session(xplane_dir) != session):
            start = 0
        with open(p, "rb") as fh:
            fh.seek(max(start, size - max_bytes))
            lines = fh.read().decode("latin-1").splitlines()
    except OSError:
        return None, None
    found, in_route = (None, None), False
    for l in lines:
        if "Route change for p=0 " in l:
            in_route = True
        elif in_route and "gate = " in l:
            found = (re.sub(r"\s*\(\d+\)\s*$", "", l.split("gate = ", 1)[1]).strip(), "taxi route")
        elif re.search(r"D/ATC: Route change for p=\d", l):
            in_route = False
        m = re.search(r"Assigning parking (.+?)\s+to p=0\b", l)
        if m:
            found = (m.group(1).strip(), "assigned")
    return found


_SIX_FIELDS = re.compile(r"^\s*(?:\S+\s+){5}\S+\s+")


def stand_name_exact(line):
    """The stand name of a 1300 row as apt.dat holds it: everything after the sixth field
    (and the blank that separates it), with only the line ending removed."""
    line = line.rstrip("\r\n")
    m = _SIX_FIELDS.match(line)
    return line[m.end():] if m else ""


def load_stands(xplane_dir, icao):
    """Stands (1300 + 1301) of the airport definition X-Plane actually uses."""
    key = icao.encode()
    for path in active_aptdats(xplane_dir):
        stands, ref, rwys, inside = [], [], [], False
        with open(path, "rb") as f:
            for raw in f:
                c = raw[:5]
                if c.startswith((b"1 ", b"16 ", b"17 ")):
                    if inside:
                        break
                    sp = raw.split(None, 5)
                    inside = len(sp) >= 5 and sp[4] == key
                    continue
                if not inside:
                    continue
                if c.startswith(b"99"):
                    break
                sp = raw.decode("latin-1").split()
                if not sp:
                    continue
                if sp[0] == "1300" and len(sp) >= 6:
                    # "name": trimmed, for display and matching. "tg_name": the apt.dat name exactly
                    # (everything after the sixth field, only the line ending removed), because
                    # Traffic Global's user_parking must match apt.dat EXACTLY (DatarefTest.cpp).
                    stands.append({"lat": float(sp[1]), "lon": float(sp[2]), "kind": sp[4],
                                   "equip": set(sp[5].split("|")), "name": " ".join(sp[6:]).strip(),
                                   "tg_name": stand_name_exact(raw.decode("latin-1")),
                                   "size": "", "ops": "none", "airlines": set()})
                elif sp[0] == "1301" and stands:
                    s = stands[-1]
                    s["size"] = sp[1] if len(sp) > 1 else ""
                    s["ops"] = sp[2] if len(sp) > 2 else "none"
                    s["airlines"] = set(re.split(r"[ ,]+", " ".join(sp[3:]).upper())) - {""}
                elif sp[0] == "100" and len(sp) > 19:
                    a, b = (float(sp[9]), float(sp[10])), (float(sp[18]), float(sp[19]))
                    ref += [a, b]
                    h = bearing(a[0], a[1], b[0], b[1])          # true heading of the first end
                    rwys += [(sp[8], h), (sp[17], (h + 180) % 360)]
        if inside or stands:
            pts = ref or [(s["lat"], s["lon"]) for s in stands]
            lat = sum(p[0] for p in pts) / len(pts) if pts else None
            lon = sum(p[1] for p in pts) / len(pts) if pts else None
            return {"file": path, "stands": stands, "lat": lat, "lon": lon, "runways": rwys}
    return None


# ── the engine ───────────────────────────────────────────────────────────────
class Acars:
    def __init__(self, xp, follow, data_dir, xplane_dir, log):
        self.xp, self.follow, self.dir, self.xdir, self.log = xp, follow, data_dir, xplane_dir, log
        self.lock = threading.RLock()
        self.cfg_path = os.path.join(data_dir, "acars.json")
        self.log_path = os.path.join(data_dir, "acars_log.json")
        self.cfg = self._load(self.cfg_path, {})
        global STATION, RX_STATION
        had = self.cfg.get("rx")
        STATION, RX_STATION = stations(self.cfg)
        if had != RX_STATION:
            self._save(self.cfg_path, self.cfg)
        self.msgs = self._load(self.log_path, [])
        self.flight = None
        self.callsign = ""
        self.online = None
        self.next_ping = 0
        self.last_req = 0
        self.pos = {}
        self.stands = {}          # icao -> load_stands result (prepared in the background)
        self.descent = 0
        self.max_alt = 0
        self.gate_note = ""
        self.atc = None               # stand X-Plane ATC sent us to (Log_ATC.txt), after landing
        # two-way (this installation's inbound mailbox, RX_STATION)
        self.rx_drained = False       # first poll after start: discard what queued while we were not listening
        self.next_poll = 0
        self.rx_note = ""
        self.last_reply = {}          # code -> time, so a stuck key cannot make a reply loop
        self.next_request = None      # NEXT received with no open flight: {"to", "at"}
        self.last_closed_cs = ""      # callsign of the last closed flight (from the page)
        self.sim_up = False           # X-Plane web API reachable
        self.next_sim_check = 0
        # weather
        self.wxs = {}                 # icao -> baseline / last reported state for this flight
        self.wx_busy = False
        self.next_wx = 0
        self.wx_cache = {}            # (kind, ids) -> (time, data)
        self.wx_out = []              # weather messages waiting to be sent (current flight)
        self.diverted_for = None      # flight id that already had its diversion advisory
        self.opts = lambda: {}        # X-Plane settings (xplink.Settings.v), set by Dispatcher.pyw
        threading.Thread(target=self._run, daemon=True).start()

    # X-Plane settings
    def desk_why(self):
        """"" = telexes go to the aircraft; else why they are shown on the page only:
        "off" (sending switched off), "aircraft" (no datalink, or switched off for it), "logon" (no Hoppie code)."""
        if not self.features()["mcduTx"]:
            return "off"
        k = LINK_OF.get((self.flight or {}).get("ac"))
        if k and not (self.opts().get("links") or {}).get(k, k != "Q400"):
            return "aircraft"
        if NO_LINK.match(str((self.flight or {}).get("ac") or "")):
            return "aircraft"
        return "" if self.logon() else "logon"

    def _named_text(self, name):
        v = self.xp.read_named(name)
        if not isinstance(v, str):
            return None
        try:
            return base64.b64decode(v).split(b"\0")[0].decode("ascii", "ignore").strip().upper()
        except Exception:
            return ""

    def _read_callsign(self):
        """The callsign the aircraft uses on Hoppie, or None when it cannot be read now.
        auto: the ToLiss flight number; an aircraft that does not publish one (X-Plane's A330) logs on
        with the flight number typed in its MCDU, which is the release's callsign. An A321 is a ToLiss
        here, so until its number is there the telexes wait."""
        src, f = self.opts().get("callsignSrc", "auto"), self.flight or {}
        if src in ("auto", "toliss"):
            v = self._named_text("toliss_airbus/init/flight_no")
            if v is not None or src == "toliss" or f.get("ac") in ("A321", "A21N", None):
                return v
        elif src == "flightid":
            return self._named_text("sim/cockpit2/radios/actuators/flight_id")
        return str(f.get("cs") or "").upper()[:10]

    def desk_request(self, code):
        """A crew request made on the page: same codes and answers as the MCDU page, no Hoppie. "" or why not."""
        code = str(code or "").strip().upper()
        d = re.fullmatch(r"DLY(\d{1,3})", code)
        if code not in ("WX", "GATE", "NEXT") and not (d and 5 <= int(d.group(1)) <= 999):
            return "Unknown request"
        if not self.features()["deskAsk"]:
            return "Switched off in Settings"
        f = self.flight
        if not f:
            return "No flight open"
        if d:
            code = f"DLY{int(d.group(1))}"
        now = time.time()
        if now - self.last_reply.get(code, 0) < 60:
            return "Already asked less than a minute ago"
        with self.lock:
            self.msgs.append({"id": f"RX-{int(now * 1000)}-{random.randint(100, 999)}", "rel": f["id"], "type": "REQ",
                              "to": RX_STATION, "from": DESK, "text": code, "created": now, "sentAt": now,
                              "status": "received", "error": "", "note": f"code {code} (asked on the page)"})
            self._save(self.log_path, self.msgs[-200:])
        threading.Thread(target=self._answer, args=(code, DESK), daemon=True).start()
        return ""

    def external(self, frm, text):
        """A message from another program (integrations.py, or a plugin through dispatcher/inbox): kept with the
        telexes, shown on the page and in the plugin's window. Never sent over Hoppie. "" or why not."""
        now = time.time()
        with self.lock:
            f = self.flight or {}
            self.msgs.append({"id": f"EXT-{int(now * 1000)}-{random.randint(100, 999)}", "rel": f.get("id"), "type": "EXT",
                              "to": DESK, "from": str(frm)[:24], "text": str(text)[:400], "created": now, "sentAt": now,
                              "status": "received", "error": "", "note": "from another program"})
            self._save(self.log_path, self.msgs[-200:])
        return ""

    # switches
    def features(self):
        f = dict(FEATURES)
        f.update({k: bool(v) for k, v in (self.cfg.get("features") or {}).items() if k in FEATURES})
        return f

    def set_feature(self, key, on):
        if key not in FEATURES:
            return "unknown switch"
        with self.lock:
            self.cfg.setdefault("features", {})[key] = bool(on)
            self._save(self.cfg_path, self.cfg)
        return ""

    # storage
    @staticmethod
    def _load(path, default):
        import selfcheck
        return selfcheck.load_json(path, default, valid=lambda v: isinstance(v, type(default)))

    def _save(self, path, obj):
        tmp = path + ".tmp"
        plat.private_write(tmp, json.dumps(obj, indent=1))
        os.replace(tmp, path)

    def logon(self):
        b = self.cfg.get("logon_dpapi")
        if not b:
            return ""
        try:
            return _dpapi(base64.b64decode(b), False).decode()
        except Exception:
            return ""

    def set_logon(self, code):
        code = (code or "").strip()
        with self.lock:
            if not code:
                self.cfg.pop("logon_dpapi", None)
                if not plat.WIN:
                    plat.linux_forget()
            else:
                if not re.fullmatch(r"[A-Za-z0-9]{4,40}", code):
                    return "That does not look like a Hoppie logon code (letters and digits only)."
                self.cfg["logon_dpapi"] = base64.b64encode(_dpapi(code.encode(), True)).decode()
            self._save(self.cfg_path, self.cfg)
            self.online, self.next_ping = None, 0
        return ""

    # page-facing
    def state(self):
        with self.lock:
            f = self.flight or {}
            rid = f.get("id")
            nw = None
            if f.get("_nextWant") and not f.get("_next"):
                nw = {"id": rid, "dest": f["dest"], "eta": f["_nextWant"]}
            return {"station": STATION, "rxStation": RX_STATION, "configured": bool(self.cfg.get("logon_dpapi")),
                    "masked": mask(self.logon()), "callsign": self.callsign, "online": self.online,
                    "desk": bool(rid) and bool(self.desk_why()), "deskWhy": self.desk_why() if rid else "",
                    "ac": f.get("ac"), "flight": rid, "gateNote": self.gate_note, "features": self.features(),
                    "atcGate": self.atc,
                    "nextWant": nw, "next": f.get("_next"), "rxNote": self.rx_note,
                    "pilotDelay": f.get("_pilotDelay"),
                    "nextRequest": self.next_request, "simUp": self.sim_up,
                    # the last 40 telexes of all flights, newest last; the page groups them by
                    # flight (rel) and picks the open flight's own where it needs them
                    "messages": self.msgs[-40:]}

    def set_flight(self, f):
        with self.lock:
            if not f or not f.get("id"):
                self.flight = None
                if f and f.get("lastClosedCs"):
                    self.last_closed_cs = str(f["lastClosedCs"]).upper()[:10]
                return
            same = self.flight and self.flight.get("id") == f["id"]
            if same:                              # keep what this flight has already decided
                for k in ("_gate", "_gateRetryAt", "_eta", "_nextWant", "_next", "_pilotDelay", "_atcOff", "_atcSess"):
                    if k in self.flight and k not in f:
                        f[k] = self.flight[k]
            if f.get("pilotDelay") and not f.get("_pilotDelay"):
                f["_pilotDelay"] = f["pilotDelay"]   # recorded on the release (survives a restart)
            self.flight = f
            if not same:
                self.descent, self.max_alt, self.gate_note, self.atc = 0, 0, "", None
                self.online, self.next_ping = None, 0
                self.wxs, self.next_wx, self.wx_out = {}, 0, []
        for icao in (f.get("dest"), f.get("altn")):
            if icao and icao not in self.stands:
                self.stands[icao] = None
                threading.Thread(target=self._prepare, args=(icao,), daemon=True).start()
        # Start of day: the release the page issued for a NEXT request is now on the desk.
        # The answer goes with whichever flight replaces the one on the desk when NEXT came in:
        # a freshly issued release, or a pending next leg created earlier.
        req = self.next_request
        if req and time.time() - req["at"] < 15 * 60:
            if f["id"] != req.get("prev"):
                self.next_request = None
                n = {k: f.get(k) for k in LEG_KEYS}
                rows = next_rows(n) + row_text("FILE VIA DISPATCHER")
                self._queue("ACK", telex_ack(f, "NEXT", rows, time.time()), note="answer to NEXT (new release)",
                            key=f"ACK-NEXT-{int(time.time())}", to=req["to"])
        elif req:
            self.next_request = None

    def set_next(self, leg):
        """The page built the next leg (pending release); the NEXT telex follows."""
        with self.lock:
            f = self.flight
            if not f or not leg or leg.get("parent") != f.get("id"):
                return "no matching flight"
            if leg.get("none"):
                f["_next"] = {"none": True, "reason": str(leg.get("reason") or "")[:80]}
            else:
                f["_next"] = {k: leg.get(k) for k in LEG_KEYS}
        return ""

    def _prepare(self, icao):
        try:
            self.stands[icao] = load_stands(self.xdir, icao) or {"stands": [], "lat": None, "lon": None, "file": None}
        except Exception as e:
            self.log(f"ACARS stand index for {icao} failed: {e}")
            self.stands.pop(icao, None)

    def resend(self, mid):
        """Send a telex again: only the open flight's own outbound telexes, and only while the
        callsign is the one it went to (on Hoppie an old callsign may now be another pilot).
        Returns "" when sent, else the reason the page shows."""
        with self.lock:
            m = next((x for x in self.msgs if x["id"] == mid), None)
            f = self.flight
            cs = self.callsign
        if not m:
            return "Nothing to resend"
        if m["status"] == "received":
            return "Received telexes are not sent again"
        if not f or m.get("rel") != f.get("id") or not cs or m.get("to") != cs:
            return "Only telexes of the open flight can be sent again"
        if m["status"] == "sending":
            return "Already being sent"
        if m["type"] == "RLS" and f and m["rel"] == f.get("id"):
            m["text"] = telex_release(f, time.time())       # current layout, STD and ops centre
        threading.Thread(target=self._send, args=(m, True), daemon=True).start()
        return ""

    def width_test(self):
        """One-off telex to measure the MCDU message width: a ruler with no spaces shows
        exactly where the aircraft breaks the row."""
        if not self.callsign or not self.logon():
            return "No callsign or no logon code yet"
        text = STATION + " WIDTH TEST\n" + "123456789012345678901234567890" + "\nEND OF TEST"
        m = {"id": f"TEST-{int(time.time())}", "rel": (self.flight or {}).get("id", ""), "type": "TEST",
             "to": self.callsign, "text": text, "created": time.time(), "sentAt": None,
             "status": "queued", "error": "", "note": "", "raw": True}
        with self.lock:
            self.msgs.append(m)
        threading.Thread(target=self._send, args=(m, True), daemon=True).start()
        return ""

    # Hoppie
    def _hoppie(self, to, typ, packet, frm=None, raw=False):
        if not self.sim_up:                            # no Hoppie traffic at all without X-Plane
            raise RuntimeError("ACARS paused - X-Plane not running")
        code = self.logon()
        if not code:
            raise RuntimeError("no Hoppie logon code")
        with self.lock:
            wait = 2.2 - (time.time() - self.last_req)
            self.last_req = time.time() + max(0, wait)
        if wait > 0:
            time.sleep(wait)
        body = urllib.parse.urlencode({"logon": code, "from": frm or STATION, "to": to,
                                       "type": typ, "packet": packet}).encode()
        req = urllib.request.Request(HOPPIE_URL, data=body, headers={
            "User-Agent": "Dispatcher/1.0", "Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                txt = r.read(65536).decode("latin-1", "replace").strip()
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"Hoppie HTTP {e.code}") from None
        except Exception as e:
            raise RuntimeError("Hoppie not reachable (" + type(e).__name__ + ")") from None
        if raw:
            if re.match(r"(?i)^error\b", txt):
                raise RuntimeError("Hoppie: " + txt[5:].strip(" {}")[:80])
            if not re.match(r"(?i)^ok\b", txt):
                raise RuntimeError("unexpected Hoppie reply")
            return txt[2:].strip()
        m = re.match(r"(?is)^(ok|error)\b\s*(?:\{(.*?)\})?", txt)
        if not m:
            raise RuntimeError("unexpected Hoppie reply")
        if m.group(1).lower() == "error":
            raise RuntimeError("Hoppie: " + (m.group(2) or "error").strip()[:80])
        return (m.group(2) or "").strip()

    def _ping(self, cs):
        try:
            online = self._hoppie("SERVER", "ping", cs)
            self.online = cs.upper() in online.upper().split()
        except RuntimeError as e:
            self.online = None
            self.gate_note = str(e)
        self.next_ping = time.time() + random.uniform(45, 75)

    def _send(self, m, manual=False):
        with self.lock:
            m["status"] = "sending"; m["error"] = ""
        # RLS / GATE: one attempt per call, a failure is retried on a later tick (_send_due).
        # Other telexes keep one quick resend. Manual resend: one attempt.
        tries = 1 if (manual or m.get("type") in RETRY_TYPES) else 2
        for i in range(tries):
            with self.lock:
                m["attempts"] = int(m.get("attempts") or 0) + 1
                m["triedAt"] = time.time()
            try:
                # The ruler line of the width test must not be cut or padded.
                packet = m["text"].replace("\n", " ") if m.get("raw") else mcdu_packet(m["text"])
                self._hoppie(m["to"], "telex", packet)
                with self.lock:
                    m["status"], m["sentAt"] = "sent", time.time()
                self.log(f"ACARS {m['type']} sent to {m['to']}")
                break
            except RuntimeError as e:
                with self.lock:
                    m["status"], m["error"] = "failed", str(e)
                if i + 1 < tries:
                    time.sleep(5)
        with self.lock:
            self._save(self.log_path, self.msgs[-200:])

    def _queue(self, typ, text, note="", key=None, to=None):
        f = self.flight
        fid = f["id"] if f else "FREE"
        m = {"id": f"{fid}-{key or typ}", "rel": f["id"] if f else "", "type": typ, "to": to or self.callsign,
             "text": text, "flightKey": f"{f['cs']} {f['dep']}-{f['dest']}" if f else "",
             "created": time.time(), "sentAt": None, "status": "queued", "error": "", "note": note}
        desk = to == DESK or (to is None and f and bool(self.desk_why()))
        if desk:                                       # shown on the page only, nothing goes to Hoppie
            m.update(to=DESK, status="desk", sentAt=m["created"])
        with self.lock:
            if any(x["id"] == m["id"] for x in self.msgs):
                return None
            self.msgs.append(m)
            self._save(self.log_path, self.msgs[-200:])
        if desk:
            return m
        threading.Thread(target=self._send, args=(m,), daemon=True).start()
        return m

    def _msg(self, typ):
        """This flight's message of that type (its id is <flight id>-<type>), or None."""
        f = self.flight
        return next((x for x in self.msgs if x["id"] == f"{f['id']}-{typ}"), None)

    @staticmethod
    def _retryable(m):
        # an entry logged by an older version has no attempt count: it counts as one attempt
        return m["status"] == "failed" and int(m.get("attempts") or 1) < TELEX_MAX_TRIES

    def _send_due(self, typ, build, note=""):
        """Queue a due RLS / GATE, or send its failed copy again (fresh text) once TELEX_RETRY_S
        has passed since the last attempt. Called only after the aircraft was seen online."""
        m = self._msg(typ)
        if m is None:
            return self._queue(typ, build(), note)
        if not self._retryable(m) or time.time() - (m.get("triedAt") or 0) < TELEX_RETRY_S:
            return None
        with self.lock:
            m["text"] = build()
            if note: m["note"] = note
        self.log(f"ACARS {typ} retry, attempt {int(m.get('attempts') or 1) + 1} of {TELEX_MAX_TRIES}")
        threading.Thread(target=self._send, args=(m,), daemon=True).start()
        return m

    def _done(self, typ):
        f = self.flight
        m = self._msg(typ)
        if m is not None:
            # a failed RLS / GATE with attempts left is still due (sent again by _send_due)
            return not (typ in RETRY_TYPES and self._retryable(m))
        # The same flight issued again (same callsign and route) does not get a second
        # release: one RLS per flight within 12 h, whatever the release id.
        if typ == "RLS":
            key = f"{f['cs']} {f['dep']}-{f['dest']}"
            return any(x["type"] == "RLS" and x.get("flightKey") == key and x["status"] in ("sent", "desk")
                       and time.time() - (x.get("sentAt") or 0) < 12 * 3600 for x in self.msgs)
        return False

    # two-way: this installation's inbound mailbox (never the aircraft's callsign)
    def _poll_rx(self):
        self.next_poll = time.time() + random.uniform(45, 75)
        try:
            body = self._hoppie("SERVER", "poll", "", frm=RX_STATION, raw=True)
        except RuntimeError as e:
            self.rx_note = str(e)
            return
        msgs = re.findall(r"\{(\S+)\s+(\S+)\s+\{(.*?)\}\s*\}", body, re.S)
        # The first poll after Dispatcher starts, or after X-Plane comes back, collects what
        # was queued while it was not listening (Hoppie gives no timestamps): logged, never
        # answered. Everything after that is new.
        first = not self.rx_drained
        self.rx_drained = True
        self.rx_note = f"listening on {RX_STATION}"
        open_flight = bool(self.flight) and self.follow.snapshot()["armed"] == self.flight.get("id")
        senders = {}                                   # callsign -> rule that accepts it
        if msgs and not first:
            if open_flight:
                if self.callsign:
                    senders[self.callsign.upper()] = "open flight callsign"
            else:
                live = self._live_callsign()
                if live:
                    senders[live] = "callsign in the ToLiss"
                if self.last_closed_cs:
                    senders.setdefault(self.last_closed_cs.upper(), "last closed flight")
        for frm, typ, packet in msgs:
            frm = frm.upper()
            rec = {"id": f"RX-{int(time.time() * 1000)}-{random.randint(100, 999)}",
                   "rel": (self.flight or {}).get("id", "") if open_flight else "",
                   "type": "REQ", "to": RX_STATION, "from": frm, "text": " ".join(packet.split())[:300],
                   "created": time.time(), "sentAt": time.time(), "status": "received", "error": "", "note": ""}
            req = parse_request(packet) if typ.lower() == "telex" else None
            rule = senders.get(frm)
            if first:
                rec["note"] = "queued while Dispatcher was not listening - not answered"
            elif not senders:
                rec["note"] = "aircraft not identified - not answered"
            elif not rule:
                rec["note"] = "not from your aircraft - not answered"
            elif not req:
                rec["note"] = "not a PDC-page request - not answered"
            else:
                rec["note"] = ("unknown code" if req[1] == "?" else f"code {req[1]}") + f" (matched: {rule})"
            rec["rule"] = rule if (rule and req and not first) else None
            with self.lock:
                self.msgs.append(rec)
                self._save(self.log_path, self.msgs[-200:])
            self.log(f"ACARS request from {frm} on {RX_STATION}: {rec['note']}")
            if rec["rule"] and open_flight and hasattr(self.follow, "crew_sign"):
                self.follow.crew_sign("msg")           # somebody typed it in the cockpit
            if rec["rule"]:
                if open_flight:
                    self._answer(req[1])
                else:
                    self._answer_no_flight(req[1], frm)

    def _live_callsign(self):
        """The aircraft's own flight number, read live (used when no flight is open): the ToLiss one,
        or X-Plane's flight ID when that is the source chosen in Settings."""
        return self._named_text("sim/cockpit2/radios/actuators/flight_id" if self.opts().get("callsignSrc") == "flightid"
                                else "toliss_airbus/init/flight_no") or ""

    def _answer_no_flight(self, code, to):
        """Start of day: NEXT issues the release for the next leg (the page does it with the
        normal release logic, then the answer follows). Anything else: no open flight."""
        now = time.time()
        if now - self.last_reply.get("free-" + code, 0) < 60:
            return
        self.last_reply["free-" + code] = now
        if code == "NEXT":
            with self.lock:
                self.next_request = {"to": to, "at": now, "prev": (self.flight or {}).get("id")}
            return
        rows = row_text("NO OPEN FLIGHT") + row_text("SEND NEXT FOR YOUR NEXT LEG")
        self._queue("ACK", telex_ack(None, "REQ" if code == "?" else code, rows, now),
                    note="no open flight", key=f"ACK-free-{code}-{int(now)}", to=to)

    def _sim_check(self):
        """Is X-Plane running (web API answering)? Checked every SIM_CHECK_S. Hoppie traffic
        of any kind only happens while it is; when it comes back, the inbox is drained first."""
        now = time.time()
        if now < self.next_sim_check:
            return self.sim_up
        self.next_sim_check = now + SIM_CHECK_S
        up = self.xp.reachable()
        if up and not self.sim_up:
            self.rx_drained = False                    # drain what queued while paused
            self.next_poll = 0
            self.log("ACARS active - X-Plane running")
        elif self.sim_up and not up:
            self.online = None
            self.log("ACARS paused - X-Plane not running")
        self.sim_up = up
        return up

    def _rx_tick(self):
        """Two-way runs whenever Dispatcher and X-Plane both run."""
        if not self._sim_check():
            return
        if not self.features()["twoway"] or not self.logon():
            return
        if not self.rx_drained or time.time() >= self.next_poll:
            self._poll_rx()

    def _answer(self, code, to=None):
        f, now = self.flight, time.time()
        if now - self.last_reply.get(code, 0) < 60:          # one answer per code per minute
            return
        self.last_reply[code] = now
        snap = self.follow.snapshot()
        times = snap["times"]
        tail, label = None, code
        if code == "WX":
            ids = [i for i in (f.get("dest"), f.get("altn")) if i]
            met = self._wx_get("metar", ids)
            rows = []
            for icao in ids:
                rec = (met or {}).get(icao)
                if rec:
                    s = wx.summary(rec, (self.stands.get(icao) or {}).get("runways"))
                    rows += row_kv("DEST" if icao == f.get("dest") else "ALTN", icao) + row_text(wx.short(s)) \
                        + row_kv("WIND", wx.wind_str(s))
                    if icao == f.get("dest"):
                        tail = s.get("raw")
                else:
                    rows += row_kv("DEST" if icao == f.get("dest") else "ALTN", icao) + row_text("WX NOT AVAILABLE")
            if not self.real_weather():
                rows += row_text("REAL WX - SIM USES PRESET")
        elif code == "GATE":
            gate = f.get("_gate")
            if gate:
                rows = gate_rows(clean(gate))
            else:
                cur = self._tg_strings("trafficglobal/user_parking") or [""]
                c = (cur[0] if cur else "").strip()
                rows = gate_rows(clean(c.split("/", 1)[1])) if c.upper().startswith(f["dest"] + "/") \
                    else row_text("STAND ADVISED ABOUT 35 MIN BEFORE ARRIVAL")
        elif code == "NEXT":
            n = f.get("_next")
            rows = next_rows(n) if n and not n.get("none") else \
                row_text(n.get("reason") or "NO FURTHER ASSIGNMENT") if n else row_text("NEXT LEG ISSUED IN CRUISE")
        elif code.startswith("DLY"):
            mins = int(code[3:])
            # Crew delay report: replaces the automatic delay notice for this flight; the page
            # shows the revised time on the release and records it with the flight.
            if not times.get("out"):
                base = max(now, f.get("schedOut") or now)
                t = math.ceil((base + mins * 60) / 300) * 300
                f["_pilotDelay"] = {"min": mins, "kind": "ETD", "time": t, "at": now}
                rows = row_kv("DELAY", f"{mins} MIN") + row_kv("REVISED ETD", hhmmz(t))
            else:
                base = f.get("_eta") or now
                t = math.ceil((base + mins * 60) / 300) * 300
                f["_pilotDelay"] = {"min": mins, "kind": "ETA", "time": t, "at": now}
                rows = row_kv("DELAY", f"{mins} MIN") + row_kv("REVISED ETA", hhmmz(t))
            rows += row_text("NOTED BY OPS")
        else:
            label = "REQ"
            rows = row_text("UNKNOWN CODE") + row_text("STAND FIELD CODES:") + row_text("WX GATE NEXT DLY5-DLY999")
        self._queue("ACK", telex_ack(f, label, rows, now, tail), note="answer to unknown code" if code == "?" else f"answer to {code}",
                    key=f"ACK-{code}-{int(now)}", to=to)

    def real_weather(self):
        """False only when X-Plane says its weather is a preset or the instructor's: then the real METAR is not
        what the aircraft flies in. sim/weather/region/weather_source: 0 preset, 1 real, 2 control pad, 3 plugin."""
        return not self.features()["wxReal"] or self.xp.read_named("sim/weather/region/weather_source") not in (0, 2)

    # weather (aviationweather.gov, free)
    def _wx_get(self, kind, ids, max_age=120):
        k = (kind, ",".join(ids))
        hit = self.wx_cache.get(k)
        if hit and time.time() - hit[0] < max_age:
            return hit[1]
        try:
            data = wx.fetch(kind, ids)
        except Exception as e:
            self.log(f"ACARS weather fetch failed: {type(e).__name__}")
            return None
        self.wx_cache[k] = (time.time(), data)
        return data

    def _wx_check(self, now):
        try:
            self._wx_evaluate(now)
        except Exception as e:
            self.log(f"ACARS weather check error: {type(e).__name__}: {e}")
        finally:
            self.wx_busy = False

    def _wx_evaluate(self, now):
        f, feats = self.flight, self.features()
        if not self.real_weather():
            return
        dest, altn = f.get("dest"), f.get("altn")
        ids = [i for i in (dest, altn) if i]
        met = self._wx_get("metar", ids, max_age=WX_CACHE_S) or {}
        taf = (self._wx_get("taf", ids, max_age=WX_CACHE_S) or {}) if feats["wx"] else {}
        eta = f.get("_eta") or now + 2 * 3600
        out = []
        for icao in ids:
            rec = met.get(icao)
            if not rec:
                continue
            s = wx.summary(rec, (self.stands.get(icao) or {}).get("runways"))
            t = taf.get(icao)
            tw = wx.taf_worst(t, eta - 3600, eta + 3600) if t else None
            xw_over = s["xwind"] is not None and s["xwind"] > wx.XWIND_LIMIT_KT
            st = self.wxs.get(icao)
            if st is None:                                   # first look this flight: baseline only
                self.wxs[icao] = {"cat": s["cat"], "taf": wx.taf_issue(t) if t else "", "tafWorst": tw,
                                  "xw": xw_over, "sent": 0}
                continue
            reasons = []
            if wx.worse(s["cat"], st["cat"]):
                reasons.append(f"WORSE {st['cat']} TO {s['cat']}")
            if t and wx.taf_issue(t) != st["taf"] and tw and (not st["tafWorst"] or wx.worse(tw, st["tafWorst"])):
                reasons.append(("TAF AMD " if wx.is_amendment(t) else "NEW TAF ") + f"{tw} AT ETA")
            if xw_over and not st["xw"]:
                reasons.append(f"XWIND {int(s['xwind'])}KT LIMIT {wx.XWIND_LIMIT_KT}KT")
            if not wx.worse(s["cat"], st["cat"]):
                st["cat"] = s["cat"]                         # improvements reset the baseline quietly
            if not xw_over:
                st["xw"] = False
            if t and not reasons:
                st["taf"], st["tafWorst"] = wx.taf_issue(t), tw
            if reasons and feats["wx"] and now - st["sent"] >= WX_PER_APT_S:
                out.append(("WX", icao, s, st["cat"], reasons))
                st.update({"cat": s["cat"], "xw": xw_over, "sent": now,
                           "taf": wx.taf_issue(t) if t else st["taf"], "tafWorst": tw or st["tafWorst"]})
            if icao == dest and feats["divert"] and self.diverted_for != f["id"]:
                why = "BELOW CAT I MINIMA" if wx.below_cat1(s) else wx.closed(s["raw"], f.get("destRwy"))
                if why:
                    asum = wx.summary(met[altn], (self.stands.get(altn) or {}).get("runways")) if altn and met.get(altn) else None
                    self.diverted_for = f["id"]
                    out.append(("DIV", icao, s, why, asum))
        with self.lock:
            if self.flight and self.flight.get("id") == f["id"]:
                self.wx_out += out

    def _atc_tick(self, times):
        """Step 4: the stand X-Plane ATC gives us, compared with the company stand.
        Log_ATC.txt is read only from where it stood at this flight's takeoff (f['_atcOff']),
        so a previous leg flown in the same X-Plane session never shows up."""
        f = self.flight
        if not f or not times.get("off"):
            return
        if "_atcOff" not in f:              # first tick after takeoff (or after an Dispatcher restart)
            f["_atcOff"] = log_atc_size(self.xdir)
            f["_atcSess"] = log_atc_session(self.xdir)   # the offset only counts in this X-Plane session
        if times.get("on") and not times.get("in"):
            g, how = atc_gate(self.xdir, f["_atcOff"], session=f.get("_atcSess"))
            if g:
                mine = f.get("_gate")
                self.atc = {"name": g, "how": how, "reserved": mine,
                            "match": bool(mine) and g.strip().upper() == str(mine).strip().upper()}

    def _stand_check(self, f):
        """After ON: X-Plane ATC's gate (self.atc, from _atc_tick) against the company stand
        (f['_gate']). Returns (atc gate, company stand, occupied) when they differ, else None.
        occupied: True / False when ATC's gate is in the destination's stands index (exact apt.dat
        name) - True if a Traffic Global AI is within 30 m of it, the same position datarefs and
        30 m rule as _choose_gate; None when the gate is not in the index or positions are unreadable."""
        atc, mine = ((self.atc or {}).get("name") or "").strip(), str(f.get("_gate") or "").strip()
        if not atc or not mine or atc.upper() == mine.upper():
            return None
        idx = self.stands.get(f["dest"]) or {}
        s = next((s for s in idx.get("stands") or [] if atc in (s["name"], s.get("tg_name"))), None)
        occupied = None
        if s:
            lat = self.xp.read_named("trafficglobal/ai/position_lat")
            lon = self.xp.read_named("trafficglobal/ai/position_long")
            if isinstance(lat, list) and isinstance(lon, list):
                occupied = any(isinstance(a, (int, float)) and isinstance(o, (int, float)) and abs(a) > 0.01
                               and abs(a - s["lat"]) < 0.01 and abs(o - s["lon"]) < 0.01
                               and m_between(s["lat"], s["lon"], a, o) < 30 for a, o in zip(lat, lon))
        return atc, mine, occupied

    # gate
    def _tg_strings(self, name):
        v = self.xp.read_named(name)
        if not isinstance(v, str):
            return None
        try:
            raw = base64.b64decode(v)
        except Exception:
            return None
        parts = raw.split(b"\0")
        if parts and parts[-1] == b"":
            parts = parts[:-1]
        return [p.decode("latin-1") for p in parts]

    def arrival_leg(self, f):
        """The leg with the passengers who boarded, when SimLoad Manager has finished boarding; else the release's."""
        try:
            rd = self.xp.read_named
            if rd("SimLoadManager/boarding_done") == 1:
                n = next((x for x in (rd("SimLoadManager/loadsheet/actual_pax"), rd("SimLoadManager/pax_total"))
                          if isinstance(x, (int, float)) and x > 0), None)
                if n:
                    return dict(f, pax=int(n))
        except Exception:
            pass
        return f

    def _choose_gate(self, f):
        """Returns (stand name or None, note). Never overwrites a reservation the pilot made.
        Order: a free stand from gates.json for the flight's area (domestic/transborder/
        international) whose size class fits the aircraft; otherwise any free the airline stand
        that fits. Stands of the wrong size are never chosen.
        Setting gateSrc: "tg" (as before), "table" (the airport data only, nothing read from or written
        to Traffic Global), "auto" (Traffic Global when it is there, else the airport data), "off"."""
        src = self.opts().get("gateSrc", "tg")
        if src == "off":
            return None, "stand choice is off in Settings"
        dest = f["dest"]
        need = acft_class(f.get("ac")) or "C"
        area = arrival_area(f.get("dep"), dest)
        table = (load_ac_gates().get(dest) or {}).get(area) or []
        cur = self._tg_strings("trafficglobal/user_parking") if src != "table" else None
        use_tg = cur is not None
        if not use_tg and (src == "tg" or (src == "auto" and not f.get("_gateRetryAt") and
                           os.path.isdir(os.path.join(self.xdir, "Resources", "plugins", "Traffic Global")))):
            return None, "Traffic Global not readable"       # installed: tried once more 2 min later
        cur = (cur[0] if cur else "").strip()
        if cur.upper().startswith(dest + "/"):
            return cur.split("/", 1)[1], "your Traffic Global reservation"
        idx = self.stands.get(dest)
        if not idx or not idx["stands"]:
            return None, "no stand data for " + dest
        # Through the web API Traffic Global gives source/dest airports only as navaid refs, so
        # the airport of an AI is unknown: any AI holding a stand of that name anywhere counts
        # (errs on the safe side), plus anything physically on or next to the stand.
        names = self._tg_strings("trafficglobal/ai/parking") if use_tg else []
        if names is None:
            return None, "Traffic Global AI parking not readable"
        lat = (self.xp.read_named("trafficglobal/ai/position_lat") or []) if use_tg else []
        lon = (self.xp.read_named("trafficglobal/ai/position_long") or []) if use_tg else []
        taken = {n.split("/", 1)[-1].strip() for n in names if n.strip()}
        ai_pos = [(lat[i], lon[i]) for i in range(min(len(lat), len(lon)))
                  if isinstance(lat[i], (int, float)) and abs(lat[i]) > 0.01]
        best = None
        sizes = "ABCDEF"
        # X-Plane's own airport data name no the airline stand of this size at half of the network or more (London, Rome ...)
        any_ok = self.features()["anyStand"] and not any(
            s["kind"] == "gate" and "ACA" in s["airlines"] and s["ops"] in ("airline", "none") and
            s["size"] in sizes and sizes.index(s["size"]) >= sizes.index(need) for s in idx["stands"])
        rank = {n: i for i, n in enumerate(table)}
        for s in idx["stands"]:
            if s["kind"] != "gate" or not ({"jets", "heavy"} & s["equip"]):
                continue                                # passenger gates only (no tie-down/hangar/misc)
            if NON_PAX.search(s["name"]):
                continue                                # maintenance, cargo, hangar, de-ice, ramps
            if s["size"] not in sizes or sizes.index(s["size"]) < sizes.index(need):
                continue                                # too small for this aircraft
            # only stands tagged for the airline; operation type "none" means "no restrictions"
            # (Traffic Global manual), e.g. CYYZ GATE 140 and GATE 169
            if s["ops"] not in ("airline", "none") or not (any_ok or "ACA" in s["airlines"]):
                continue
            if s["name"] in taken:
                continue
            near = [m_between(s["lat"], s["lon"], a, b) for a, b in ai_pos
                    if abs(a - s["lat"]) < 0.01 and abs(b - s["lon"]) < 0.01]
            if any(d < 30 for d in near):            # something is physically on the stand
                continue
            neighbours = sum(1 for d in near if d < 70)
            score = (0 if s["name"] in rank else 1,              # the area's the airline stands first
                     rank.get(s["name"], 0),                     # in the table's preference order
                     0 if "ACA" in s["airlines"] else 1 if s["airlines"] & PARTNERS else 2 if not s["airlines"] else 3,
                     sizes.index(s["size"]) - sizes.index(need),  # smallest stand that fits
                     neighbours, 0 if s["ops"] == "airline" else 1)
            if best is None or score < best[0]:
                best = (score, s)
        if not best:
            return None, f"no free class {need} stand"
        s = best[1]
        kind = "the airline stand" if "ACA" in s["airlines"] else "partner airline's stand" if s["airlines"] & PARTNERS else \
            "stand without airline codes" if not s["airlines"] else "another airline's stand"
        where = f"{area} stand" if s["name"] in rank else \
            (f"no free {area} stand in the table, other {kind}" if table else kind)
        if not use_tg:
            return s["name"], f"from the airport data, no traffic checked ({where}, class {s['size']} for {need})"
        # Re-check right before writing: a destination reservation made meanwhile (End key) wins.
        # A reservation at another airport (Traffic Global's own one at the departure gate) is replaced.
        cur2 = self._tg_strings("trafficglobal/user_parking")
        if cur2 is None:
            return None, "Traffic Global not readable"
        c = (cur2[0] if cur2 else "").strip()
        if c.upper().startswith(dest + "/"):
            return c.split("/", 1)[1], "your Traffic Global reservation"
        want = f"{dest}/{s.get('tg_name') or s['name']}"        # exact apt.dat name, trailing blanks too
        if not self.xp.write_named("trafficglobal/user_parking", base64.b64encode(want.encode("latin-1") + b"\0").decode()):
            return None, "Traffic Global reservation not writable"
        time.sleep(1.0)
        back = self._tg_strings("trafficglobal/user_parking")
        if back and (back[0] == want or back[0].strip() == want.strip()):
            self.log(f"ACARS reserved {want} in Traffic Global")
            return s["name"], f"reserved in Traffic Global ({where}, class {s['size']} for {need})"
        return None, "Traffic Global did not confirm the reservation"

    # loop
    def _run(self):
        last_slow = 0
        while True:
            time.sleep(1)
            try:
                self._rx_tick()
            except Exception as e:
                self.log(f"ACARS inbound error: {type(e).__name__}: {e}")
            try:
                self._tick(last_slow)
                if time.time() - last_slow >= 5:
                    last_slow = time.time()
            except Exception as e:
                self.log(f"ACARS tick error: {type(e).__name__}: {e}")

    def _tick(self, last_slow):
        f = self.flight
        snap = self.follow.snapshot()
        if not f or snap["armed"] != f["id"]:
            return
        times, live = snap["times"], snap["live"]
        connected = snap["xp"]["state"] == "connected"
        now_wall = time.time()
        # STD, ETD and telex time stamps run on real UTC, like the release request itself.
        now = now_wall
        if connected and now_wall - last_slow >= 5:
            cs = self._read_callsign()
            if cs is not None and cs != self.callsign:
                self.callsign, self.online, self.next_ping = cs, None, 0
            for k, n in (("lat", "sim/flightmodel/position/latitude"), ("lon", "sim/flightmodel/position/longitude"),
                         ("alt", "sim/flightmodel/position/elevation"), ("vs", "sim/flightmodel/position/vh_ind_fpm")):
                v = self.xp.read_named(n)
                if isinstance(v, (int, float)):
                    self.pos[k] = float(v)
            self._atc_tick(times)
            if "alt" in self.pos and times.get("off") and not times.get("on"):
                ft = self.pos["alt"] * 3.28084
                self.max_alt = max(self.max_alt, ft)
                desc = ft > 10000 and self.pos.get("vs", 0) < -1000 and self.max_alt - ft > 1500
                self.descent = self.descent + 1 if desc else 0
        feats, desk = self.features(), bool(self.desk_why())
        if not self.sim_up or (desk and not feats["desk"]):   # paused: nothing goes to Hoppie, nothing is shown
            return
        # en-route weather / diversion: background check at most every 10 min while airborne
        airborne = times.get("off") and not times.get("on")
        if airborne and (feats["wx"] or feats["divert"]) and not self.wx_busy and now_wall >= self.next_wx:
            self.wx_busy, self.next_wx = True, now_wall + WX_EVERY_S
            threading.Thread(target=self._wx_check, args=(now,), daemon=True).start()
        if not self.callsign and not desk:
            return
        # what is due?
        due = []
        if not self._done("RLS") and f.get("filed") and not times.get("off"):
            due.append("RLS")
        std = f.get("schedOut")
        if std and not times.get("out") and not self._done("DLA") and not f.get("_pilotDelay") \
                and now > std + DEP_DELAY_S:
            due.append("DLA")
        if self.wx_out:
            due.append("WXOUT")
        if feats["next"] and self._done("GATE") and airborne and not f.get("_nextWant"):
            f["_nextWant"] = f.get("_eta") or now        # ask the page to build the next leg
        n = f.get("_next")
        if feats["next"] and n and not n.get("none") and not self._done("NEXT"):
            due.append("NEXT")
        gate_due = False
        if times.get("off") and not times.get("on") and not self._done("GATE"):
            idx = self.stands.get(f["dest"]) or {}
            la, lo = idx.get("lat") or f.get("destLat"), idx.get("lon") or f.get("destLon")
            gs = live.get("gsKt") or 0
            if la is not None and "lat" in self.pos and gs > 80:
                ttg = nm_between(self.pos["lat"], self.pos["lon"], la, lo) / gs * 60
                f["_eta"] = now + ttg * 60
                # "In cruise": level above FL100. A short sector can reach 35 min to go in the
                # climb; then the message waits for level-off (or top of descent, if sooner).
                ft = self.pos.get("alt", 0) * 3.28084
                cruise = ft > 10000 and abs(self.pos.get("vs", 0)) < 500
                # Fallback: a sector that never levels off above FL100 (or whose top of descent
                # was missed) still gets its GATE at GATE_LATE_MIN to go.
                if (ttg <= GATE_AT_MIN and cruise) or self.descent >= 3 or ttg <= GATE_LATE_MIN:
                    gate_due = True
        if gate_due:
            retry_at = f.get("_gateRetryAt")
            # reserve now (once), even if the aircraft is offline; when Traffic Global could not be
            # read, hold the GATE telex and choose once more GATE_RETRY_S later (that answer is final)
            if "_gate" not in f or (retry_at and now_wall >= retry_at):
                gate, note = self._choose_gate(f)
                f["_gate"], self.gate_note = gate, note
                if retry_at:
                    f["_gateRetryAt"] = 0
                    self.log(f"ACARS gate choice retried: {note}")
                elif gate is None and note.startswith("Traffic Global") and "not readable" in note:
                    f["_gateRetryAt"] = now_wall + GATE_RETRY_S
            if not f.get("_gateRetryAt"):
                due.append("GATE")
        # after landing, once per flight: X-Plane ATC's gate differs from the company stand
        stnd = None
        if feats["atcgate"] and times.get("on") and not times.get("in") and not self._done("STND"):
            stnd = self._stand_check(f)
            if stnd:
                due.append("STND")
        if not due:
            return
        if not desk:
            if now_wall >= self.next_ping:
                self._ping(self.callsign)
            if not self.online:
                return
        for typ in due:
            if typ == "RLS":
                self._send_due("RLS", lambda: telex_release(f, now))
            elif typ == "DLA":
                etd = math.ceil((now + 15 * 60) / 300) * 300
                self._queue("DLA", telex_delay(f, std, etd, now))
            elif typ == "GATE":
                gate = f.get("_gate")
                fa = self.arrival_leg(f)
                cnx = connections(fa) if feats["cnx"] else None
                self._send_due("GATE", lambda: telex_gate(fa, clean(gate) if gate else None, f.get("_eta") or now, now, cnx),
                               self.gate_note)
            elif typ == "NEXT":
                self._queue("NEXT", telex_next(f, f["_next"], now))
            elif typ == "STND":
                atc, mine, occ = stnd
                state = {True: "occupied", False: "free", None: "not in stand index"}[occ]
                self._queue("STND", telex_stand(f, atc, mine, occ, now),
                            note=f"X-Plane ATC gate {atc} ({state}), company stand {mine}")
            elif typ == "WXOUT":
                with self.lock:
                    items, self.wx_out = self.wx_out, []
                for it in items:
                    if it[0] == "WX":
                        _, icao, s, old, reasons = it
                        role = "DEST" if icao == f.get("dest") else "ALTN"
                        self._queue("WX", telex_wx(f, icao, role, s, old, reasons, now), note=" / ".join(reasons),
                                    key=f"WX-{icao}-{int(now)}")
                    else:
                        _, icao, s, why, asum = it
                        self._queue("DIV", telex_divert(f, why, s, f.get("altn"), asum, now), note=why)
