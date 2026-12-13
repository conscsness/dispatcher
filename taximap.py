"""Live taxi map for Dispatcher, server side: read-only parsers for X-Plane's apt.dat and
Log_ATC.txt. Nothing here writes inside the X-Plane folder; the airport cache lives in
%LOCALAPPDATA%\\Dispatcher\\airports (passed in by Dispatcher.pyw).

apt.dat rows used, from "Airport Data (apt.dat) 12.00 File Format Specification"
(developer.x-plane.com, "1200 Version, 1-May-2022", page updated 22 Dec 2023), read 3 Dec 2026:
  1/16/17 airport header (ICAO in field 5), 1302 datum_lat / datum_lon,
  100 land runway: width m (field 2), surface code (3); per end: number, lat, lon (fields 9-11, 18-20)
  110 pavement: surface code (2), then node rows; "Boundaries must be terminated with a node with
      a row code '113' or '114'", further 111-114 rings after the first are holes
  120 linear feature, 130 airport boundary (read past, not returned)
  111 "Node", 112 "Node with Bezier control point", 113 "Node with implicit close of loop"
      ("Implied join to first node in chain"), 114 = 112 + 113, 115 "Node terminating a string
      (no close loop)", 116 = 112 + 115. Fields: lat, lon, [112/114/116: "Latitude/Longitude of
      Bezier control point"], then "[Not for 115 or 116] Code for painted line type on line segment
      starting at this node" and the lighting code.
  Line type codes kept: 1/51 "Taxiway centre lines", 7/57 "Taxiway centerlines in runway safety
      zones", 4/54 "Runway hold positions", 5/55 other hold, 6/56 "ILS hold", 3/53 "Taxiway edge lines".
  20 sign: lat, lon, orientation, reserved, size, text
  1201 taxi node: lat, lon, usage, id, name; 1202 edge: start, end, "twoway"/"oneway",
      "runway" or "taxiway_<size letter>", then the "Taxiway identifier" (the NAME); 1204 active zone
      on the edge above: "arrival"/"departure"/"ils", runway list
  1300 stand: lat, lon, heading, type, aircraft types, name

Bezier control points: the spec says only "Bezier control points define smooth curves"; it does not
say which way a control point acts. Checked on the CYUL apt.dat (CA-A-CYUL pack, 3 Dec 2026): every
one of the 516 testable 112/114/116 control points lies toward the NEXT node and away from the
previous one. So a node's control point C shapes the segment leaving it, and its mirror image
(2 * node - C) shapes the segment arriving at it; a plain node uses itself. Each segment is then a
cubic bezier (node, out-control, in-control, next node); two plain nodes give a straight line.
Curves are flattened by subdivision until the control points are within 0.5 m of the chord (the
curve lies inside their hull, so the chord error is below 0.5 m).
"""
import json, math, mmap, os, re, threading, time

import acars                                   # active_aptdats(): the scenery order X-Plane uses

MAX_CHORD_M = 0.5
LINE_KIND = {1: "centre", 51: "centre", 7: "centre", 57: "centre",
             4: "hold", 54: "hold", 5: "hold", 55: "hold", 6: "hold", 56: "hold",
             3: "edge", 53: "edge"}
NODE = {"111", "112", "113", "114", "115", "116"}
CTRL = {"112", "114", "116"}
CLOSE = {"113", "114"}
END = {"115", "116"}
R_EARTH = 6371008.8


def clean_name(s):
    """Taxiway name for display: no 'taxiway_' prefix, no spaces."""
    s = (s or "").strip()
    if s.lower().startswith("taxiway_"):
        s = s[8:]
    return s.replace(" ", "")


# ── curves ─────────────────────────────────────────────────────────────────────
class _Proj:
    """Local metres around the airport (equirectangular; error far below 0.5 m within an airport)."""
    def __init__(self, lat, lon):
        self.lat0, self.lon0 = lat, lon
        self.kx = math.radians(1) * R_EARTH * math.cos(math.radians(lat))
        self.ky = math.radians(1) * R_EARTH

    def m(self, p):
        return ((p[1] - self.lon0) * self.kx, (p[0] - self.lat0) * self.ky)


def _dist_to_chord(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = math.hypot(dx, dy)
    if L < 1e-9:
        return math.hypot(p[0] - a[0], p[1] - a[1])
    return abs((p[0] - a[0]) * dy - (p[1] - a[1]) * dx) / L


def _cubic(p0, p1, p2, p3, proj, out, depth=0):
    """Append the points after p0 of the cubic p0..p3 (lat/lon tuples) to out, chord error <= 0.5 m."""
    m0, m1, m2, m3 = (proj.m(p) for p in (p0, p1, p2, p3))
    if depth >= 18 or max(_dist_to_chord(m1, m0, m3), _dist_to_chord(m2, m0, m3)) <= MAX_CHORD_M:
        out.append(p3)
        return
    mid = lambda a, b: ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
    a, b, c = mid(p0, p1), mid(p1, p2), mid(p2, p3)
    d, e = mid(a, b), mid(b, c)
    f = mid(d, e)
    _cubic(p0, a, d, f, proj, out, depth + 1)
    _cubic(f, e, c, p3, proj, out, depth + 1)


def _segment(n0, n1, proj, out):
    """Points after n0 up to n1; a node is (point, control or None)."""
    p0, c0 = n0
    p3, c3 = n1
    if c0 is None and c3 is None:
        out.append(p3)
        return
    p1 = c0 if c0 is not None else p0
    p2 = (2 * p3[0] - c3[0], 2 * p3[1] - c3[1]) if c3 is not None else p3
    _cubic(p0, p1, p2, p3, proj, out)


def flatten(nodes, closed, proj):
    """A chain of nodes -> polyline [lat, lon] (closed: first point repeated at the end)."""
    if not nodes:
        return []
    pts = [nodes[0][0]]
    for i in range(len(nodes) - 1):
        _segment(nodes[i], nodes[i + 1], proj, pts)
    if closed and len(nodes) > 1:
        _segment(nodes[-1], nodes[0], proj, pts)
        pts[-1] = pts[0]
    return pts


def _r(p):
    return [round(p[0], 7), round(p[1], 7)]


# ── apt.dat ────────────────────────────────────────────────────────────────────
_HDR = re.compile(rb"^[ \t]*(1|16|17)[ \t]+\S+[ \t]+\S+[ \t]+\S+[ \t]+(\S+)", re.M)


def _airport_lines(path, icao):
    """The rows of `icao` in this apt.dat (header first), or None. Found with one regex pass over a
    memory map, so a 383 MB Global Airports file is not split into Python lines."""
    want = icao.encode()
    with open(path, "rb") as fh:
        try:
            mm = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
        except ValueError:                     # empty file
            return None
        try:
            start = None
            pat = re.compile(rb"^[ \t]*(?:1|16|17)[ \t]+\S+[ \t]+\S+[ \t]+\S+[ \t]+" + re.escape(want) + rb"(?=[ \t\r\n])", re.M)
            m = pat.search(mm)
            if not m:
                return None
            start = m.start()
            nxt = _HDR.search(mm, m.end())
            stop = mm.find(b"\n99", start)
            end = min(x for x in (nxt.start() if nxt else len(mm), stop if stop >= 0 else len(mm), len(mm)))
            return mm[start:end].decode("latin-1").splitlines()
        finally:
            mm.close()


def find_airport(xplane_dir, icao):
    """(path, rows) from the first active apt.dat that has the airport, or (None, None)."""
    for path in acars.active_aptdats(xplane_dir):
        rows = _airport_lines(path, icao)
        if rows:
            return path, rows
    return None, None


def _disp(s):
    """Displaced threshold length in metres (row 100 fields 12 and 21); 0 when absent or unreadable."""
    try:
        v = float(s)
    except (TypeError, ValueError):
        return 0.0
    return v if math.isfinite(v) and v > 0 else 0.0


# ── Touchdown on the runway (landing report, 8 Dec 2026) ─────────────────────────
# Where the aircraft's position at first wheel contact (ACD_touchdown.lua: latitude, longitude,
# true heading) lies on the runway it landed on. Local flat projection around the runway end
# with the WGS84 length of one degree at that latitude; over a runway's length the error is
# well under a metre. The landing runway is the end whose direction (end -> opposite end) is
# within ALIGN_MAX_DEG of the heading and whose centreline is nearest, with the point no more
# than CROSS_SLACK_M outside the runway edge and from ALONG_SLACK_M before the end to the
# same distance past the far end.
ALIGN_MAX_DEG = 30.0
CROSS_SLACK_M = 30.0
ALONG_SLACK_M = 300.0


def _m_per_deg(lat):
    p = math.radians(lat)
    return (111132.954 - 559.822 * math.cos(2 * p) + 1.175 * math.cos(4 * p),     # north
            111412.84 * math.cos(p) - 93.5 * math.cos(3 * p))                     # east


def touchdown_geometry(runways, lat, lon, hdg):
    """{"rwy", "pastM" (from the landing threshold: runway end plus its displaced threshold;
    negative = short of it), "offM" (from the centreline, + right of it looking along the
    landing direction), "alignDeg" (heading minus runway direction), "lenM", "dispM"} or None."""
    try:
        lat, lon, hdg = float(lat), float(lon), float(hdg)
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in (lat, lon, hdg)):
        return None
    best = None
    for r in runways or []:
        ends = r.get("ends") or []
        if len(ends) != 2:
            continue
        half = float(r.get("width_m") or 0) / 2
        for e, o in ((ends[0], ends[1]), (ends[1], ends[0])):
            mn, me = _m_per_deg(e["lat"])
            ux, uy = (o["lon"] - e["lon"]) * me, (o["lat"] - e["lat"]) * mn
            length = math.hypot(ux, uy)
            if length < 1:
                continue
            ux, uy = ux / length, uy / length
            brg = math.degrees(math.atan2(ux, uy)) % 360
            align = (hdg - brg + 540) % 360 - 180
            if abs(align) > ALIGN_MAX_DEG:
                continue
            px, py = (lon - e["lon"]) * me, (lat - e["lat"]) * mn
            along = px * ux + py * uy
            cross = px * uy - py * ux
            if abs(cross) > half + CROSS_SLACK_M or not (-ALONG_SLACK_M <= along <= length + ALONG_SLACK_M):
                continue
            if best is None or abs(cross) < abs(best["offM"]):
                disp = float(e.get("disp") or 0)
                best = {"rwy": str(e["id"]), "pastM": round(along - disp), "offM": round(cross, 1),
                        "alignDeg": round(align, 1), "lenM": round(length), "dispM": round(disp)}
    return best


def build_airport(xplane_dir, icao):
    """The airport as X-Plane loads it, as a compact dict; None when no active apt.dat has it."""
    src, rows = find_airport(xplane_dir, icao)
    if not rows:
        return None
    hdr = rows[0].split()
    out = {"icao": icao, "name": " ".join(hdr[5:]), "src": src, "ref": None, "runways": [], "pavement": [],
           "lines": [], "taxi": {"nodes": {}, "edges": []}, "zones": [], "stands": [], "signs": []}
    datum = {}
    # pass 1: what needs no projection, and the reference point
    for line in rows[1:]:
        sp = line.split()
        if not sp:
            continue
        c = sp[0]
        if c == "1302" and len(sp) >= 3 and sp[1] in ("datum_lat", "datum_lon"):
            try: datum[sp[1]] = float(sp[2])
            except ValueError: pass
        elif c == "100" and len(sp) >= 20:
            out["runways"].append({"width_m": float(sp[1]), "surface": int(float(sp[2])),
                                   "ends": [{"id": sp[8], "lat": float(sp[9]), "lon": float(sp[10]), "disp": _disp(sp[11])},
                                            {"id": sp[17], "lat": float(sp[18]), "lon": float(sp[19]), "disp": _disp(sp[20])}]})
    if "datum_lat" in datum and "datum_lon" in datum:
        ref = (datum["datum_lat"], datum["datum_lon"])
    elif out["runways"]:
        ends = [e for r in out["runways"] for e in r["ends"]]
        ref = (sum(e["lat"] for e in ends) / len(ends), sum(e["lon"] for e in ends) / len(ends))
    else:
        ref = None
    proj = None
    chain, owner, rings = [], None, []          # owner: ("110", surface) / ("120",) / ("130",)

    def end_chain(closed):
        nonlocal chain
        if not chain or proj is None:
            chain = []
            return
        if owner[0] == "110":
            rings.append([_r(p) for p in flatten([(n[0], n[1]) for n in chain], True, proj)])
        elif owner[0] == "120":
            # painted line runs: consecutive segments with the same kept line type
            nodes = chain + ([chain[0]] if closed else [])
            run, code = [], None
            for i in range(len(nodes) - 1):
                t = nodes[i][2]
                k = t if t in LINE_KIND else None
                if k != code and run:
                    out["lines"].append({"kind": LINE_KIND[code], "code": code, "pts": [_r(p) for p in run]})
                    run = []
                code = k
                if k is None:
                    continue
                seg = [nodes[i][0]]
                _segment(nodes[i][:2], nodes[i + 1][:2], proj, seg)
                run = run + (seg[1:] if run else seg)
            if run and code is not None:
                out["lines"].append({"kind": LINE_KIND[code], "code": code, "pts": [_r(p) for p in run]})
        chain = []

    def end_owner():
        nonlocal owner, rings
        end_chain(False)
        if owner and owner[0] == "110" and rings:
            out["pavement"].append({"surface": owner[1], "rings": rings})
        owner, rings = None, []

    last_edge = None
    for line in rows[1:]:
        sp = line.split()
        if not sp:
            continue
        c = sp[0]
        if ref is None and c in ("1300", "1201", "20") and len(sp) > 2:
            ref = (float(sp[1]), float(sp[2]))
        if proj is None and ref is not None:
            proj = _Proj(*ref)
        if c in NODE:
            if owner is None:
                continue
            p = (float(sp[1]), float(sp[2]))
            i = 3
            ctl = None
            if c in CTRL and len(sp) >= 5:
                ctl, i = (float(sp[3]), float(sp[4])), 5
            code = int(sp[i]) if c not in END and len(sp) > i and sp[i].lstrip("-").isdigit() else 0
            chain.append((p, ctl, code))
            if c in CLOSE:
                end_chain(True)
            elif c in END:
                end_chain(False)
            continue
        end_owner()
        if c == "110" and len(sp) >= 2:
            owner = ("110", int(float(sp[1])))
        elif c in ("120", "130"):
            owner = (c,)
        elif c == "1201" and len(sp) >= 5:
            out["taxi"]["nodes"][sp[4]] = [float(sp[1]), float(sp[2])]
        elif c == "1202" and len(sp) >= 4:
            kind = sp[4] if len(sp) >= 5 else ""
            size = kind[8:] if kind.lower().startswith("taxiway_") else ""
            out["taxi"]["edges"].append({"a": sp[1], "b": sp[2], "name": clean_name(" ".join(sp[5:])),
                                         "size": size, "runway": kind == "runway", "oneway": sp[3] == "oneway"})
            last_edge = len(out["taxi"]["edges"]) - 1
            continue
        elif c == "1204" and len(sp) >= 3 and last_edge is not None:
            out["zones"].append({"edge": last_edge, "kind": sp[1], "rwys": [x for x in sp[2].split(",") if x]})
            continue
        elif c == "1300" and len(sp) >= 6:
            out["stands"].append({"name": " ".join(sp[6:]).strip(), "lat": float(sp[1]), "lon": float(sp[2]),
                                  "hdg": float(sp[3]), "type": sp[4]})
        elif c == "20" and len(sp) >= 7:
            out["signs"].append({"lat": float(sp[1]), "lon": float(sp[2]), "hdg": float(sp[3]),
                                 "size": int(float(sp[5])), "text": " ".join(sp[6:])})
        last_edge = None                       # a 1204 belongs only to the 1202 right above it
    end_owner()
    out["ref"] = [round(ref[0], 9), round(ref[1], 9)] if ref else None
    return out


class AirportCache:
    """Airports built in the background, cached as <cache_dir>/<ICAO>.json with the key
    {src, size, mtime, above}: the source apt.dat and the active apt.dats above it (a pack
    added above the source could now define the airport). A failed build is logged, never
    cached, and answered as an error for FAIL_HOLD_S before it is tried again."""
    FAIL_HOLD_S = 60

    def __init__(self, xplane_dir, cache_dir, log, spawn=None):
        self.xdir, self.cdir, self.log = xplane_dir, cache_dir, log
        self.spawn = spawn or (lambda fn: threading.Thread(target=fn, daemon=True).start())
        self.lock = threading.Lock()
        self.mem = {}                # icao -> (key, airport dict, JSON bytes or None)
        self.building = set()
        self.failed = {}             # icao -> (time, message)

    def _key(self, src):
        """Key for an airport read from `src`, as the scenery stands now; None if src is gone."""
        try:
            above = []
            for p in acars.active_aptdats(self.xdir()):
                st = os.stat(p)
                if p == src:   # "v": cache format (2 = runway ends carry "disp", 8 Dec 2026)
                    return {"v": 2, "src": src, "size": st.st_size, "mtime": st.st_mtime, "above": above}
                above.append([p, st.st_size, st.st_mtime])
        except OSError:
            return None
        return None

    def _path(self, icao):
        return os.path.join(self.cdir(), icao + ".json")

    def get(self, icao, raw=False):
        """("ready", airport) / ("building", None) / ("error", message). raw=True: the airport as
        JSON bytes, encoded once. The key is checked on every call (a few stat calls)."""
        now = time.time()
        with self.lock:
            hit = self.mem.get(icao)
        if hit is None:
            try:
                with open(self._path(icao), encoding="utf-8") as fh:
                    disk = json.load(fh)
                hit = (disk["key"], disk["airport"], None)
            except (OSError, ValueError, KeyError, TypeError):
                hit = None
        if hit and isinstance(hit[0], dict) and self._key(hit[0].get("src")) == hit[0]:
            body = hit[2]
            if raw and body is None:
                body = json.dumps(hit[1], separators=(",", ":")).encode()
            with self.lock:
                self.mem[icao] = (hit[0], hit[1], body)
            return "ready", (body if raw else hit[1])
        with self.lock:
            self.mem.pop(icao, None)
            f = self.failed.get(icao)
            if f and now - f[0] < self.FAIL_HOLD_S and icao not in self.building:
                return "error", f[1]
            if icao in self.building:
                return "building", None
            self.building.add(icao)
            self.failed.pop(icao, None)
        self.spawn(lambda: self._build(icao))
        return "building", None

    def _build(self, icao):
        t0 = time.time()
        try:
            ap = build_airport(self.xdir(), icao)
            if ap is None:
                raise LookupError(f"{icao} is not in any active apt.dat")
            key = self._key(ap["src"])
            if key is None:
                raise OSError(f"{ap['src']} changed while it was read")
            os.makedirs(self.cdir(), exist_ok=True)
            tmp = self._path(icao) + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"key": key, "airport": ap}, fh, separators=(",", ":"))
            os.replace(tmp, self._path(icao))
            with self.lock:
                self.mem[icao] = (key, ap, None)
            self.log(f"taxi map: {icao} built from {ap['src']} in {time.time() - t0:.1f} s")
        except Exception as e:
            msg = f"{type(e).__name__}: {e}"
            with self.lock:
                self.failed[icao] = (time.time(), msg)
            self.log(f"taxi map: {icao} build failed ({msg})")
        finally:
            with self.lock:
                self.building.discard(icao)


# ── Log_ATC.txt: the user's (p=0) current taxi route ────────────────────────────
_WPT = re.compile(r"Wpt \d+: \('(.*?)'\) lon=(-?[\d.]+), lat=(-?[\d.]+)(?:, gate = (.*?) \(\d+\))?\s*$")
_SEG = re.compile(r"Seg '(.*?)': (.*?)\s*$")
_TSEG = re.compile(r"Taxi seg: (.*?), \d+(?:\s+rwy (\S+))?\s*$")
_RWYHOLD = re.compile(r"D/ATC:\s+(\d{1,2}[LRCW]?) -> \d+\s*$")      # runways a hold short belongs to
# Zero-length segments ATC puts at a runway holding position: the taxi route goes on after them.
_PASS = ("Ground hold - Hold Short", "Cleared to enter")
_CLR = re.compile(r"I/ATC: Tx CC p=0 [\d.]+: (.*)$")


def _clearance(msg):
    parts = [p.strip() for p in msg.strip().rstrip(".").split(", ")]
    for i, p in enumerate(parts):
        if re.search(r"(?i)\b(taxi|runway)\b", p):
            return ", ".join(parts[i:])
    return msg.strip().rstrip(".")


def _route(block):
    """Waypoints of one 'Routing is currently' block: taxi segments, leading runway segments
    (an arrival's rollout), and the first runway segment after taxiing (a departure's runway);
    stops before the first segment that is neither. A runway holding position (_PASS) is passed
    through: its point is the same as the next waypoint's, which gets "hold" (the runways, e.g.
    "07L/25R") while ATC has not cleared the aircraft past it. "Ground hold - Gate" does stop the
    route: that is the plan before any taxi clearance."""
    wpts, runway, gate, hold = [], None, None, None
    cur = None

    def close(w):
        """Decide on a finished waypoint; False = stop the route here."""
        nonlocal runway, hold
        kind, tseg, rwy, at = w.pop("_kind"), w.pop("_tseg"), w.pop("_rwy"), w.pop("_at")
        if kind in _PASS:
            hold = "/".join(at) or None if kind == _PASS[0] else None
            return True
        if hold:
            w["hold"], hold = hold, None
        if kind is None:                        # last waypoint (no segment leaves it)
            wpts.append(w)
            return False
        if rwy:
            w["seg"], w["runway_seg"] = tseg if tseg else rwy, True
            runway = runway or rwy
            leading = all(x["runway_seg"] for x in wpts)
            wpts.append(w)
            return leading
        if kind != "Taxi":
            return False
        w["seg"] = tseg if tseg is not None else w["seg"]
        wpts.append(w)
        return True

    for line in block:
        m = _WPT.search(line)
        if m:
            if cur is not None and not close(cur):
                cur = None
                break
            cur = {"lat": float(m.group(3)), "lon": float(m.group(2)), "name": m.group(1), "seg": "",
                   "runway_seg": False, "_kind": None, "_tseg": None, "_rwy": None, "_at": []}
            if m.group(4):
                gate = m.group(4).strip()
            continue
        if cur is None:
            continue
        s = _SEG.search(line)
        if s and cur["_kind"] is None and "Taxi seg:" not in line:
            cur["seg"] = s.group(1)
            cur["_kind"] = "Taxi" if s.group(2).strip() == "Taxi" else s.group(2).strip()
            continue
        t = _TSEG.search(line)
        if t and cur["_tseg"] is None:
            cur["_tseg"], cur["_rwy"] = t.group(1).strip(), t.group(2)
            continue
        h = _RWYHOLD.search(line)
        if h:
            cur["_at"].append(h.group(1))
    if cur is not None:
        close(cur)
    return wpts, runway, gate


def parse_atc_taxi(path, max_bytes=2_000_000):
    """The newest complete p=0 route block in the last max_bytes of Log_ATC.txt, as
    {seq, clearance, runway, gate, wpts, mtime}, or {"none": True}. Read only."""
    try:
        st = os.stat(path)
        start = max(0, st.st_size - max_bytes)
        with open(path, "rb") as fh:
            fh.seek(start)
            data = fh.read()
    except OSError:
        return {"none": True}
    text = data.decode("latin-1")               # one char per byte: offsets stay byte offsets
    best, clearance, pos = None, None, 0
    lines = text.splitlines(keepends=True)
    i = 0
    while i < len(lines):
        line = lines[i]
        m = _CLR.search(line)
        if m and " taxi " in f" {m.group(1)} ":
            clearance = _clearance(m.group(1))
        if "D/ATC: Route change for p=0 " in line:
            at = pos
            j, seen_routing, body = i + 1, False, []
            off = pos + len(line)
            complete = False
            while j < len(lines):
                l2 = lines[j]
                if "Routing is currently" in l2:
                    seen_routing = True
                elif seen_routing and "=====" in l2:
                    complete = True
                    break
                elif "Route change for p=" in l2:
                    break
                elif seen_routing:
                    body.append(l2)
                off += len(l2)
                j += 1
            if complete:
                wpts, runway, gate = _route(body)
                if wpts:
                    best = {"seq": start + at, "runway": runway, "gate": gate, "wpts": wpts}
                pos = off + len(lines[j])
                i = j + 1
                continue
        pos += len(line)
        i += 1
    if best is None:
        return {"none": True}
    best["clearance"] = clearance
    best["mtime"] = st.st_mtime
    return best


class TaxiRouteCache:
    """parse_atc_taxi, cached by the file's size and mtime (a smaller file than before means
    X-Plane restarted: the key changes and the new file is read)."""

    def __init__(self, path):
        self.path, self.lock, self.key, self.val = path, threading.Lock(), None, None

    def get(self):
        p = self.path()
        try:
            st = os.stat(p)
            key = (p, st.st_size, st.st_mtime)
        except OSError:
            key = (p, None, None)
        with self.lock:
            if key != self.key:
                self.val, self.key = parse_atc_taxi(p), key
            return self.val
