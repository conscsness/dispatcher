"""The open channel: how other programs and plugins work with Dispatcher (API v1, 12 Dec 2026).

Everything is on this computer only, on the same local server as the window (127.0.0.1, port in
integration.json). Requests addressed to any other host name are refused (DNS rebinding), as for the page.

Read, no key needed:
    GET  /api/v1                      what this API offers (this list, machine-readable)
    GET  /api/v1/status               app, version, X-Plane and plugin connection
    GET  /api/v1/flight               the open release: flight, callsign, route, aircraft, phase, times, stand
    GET  /api/v1/messages?since=<id>  company messages, newest last
    GET  /api/v1/events?since=<n>&wait=<s>
                                      changes since event n; waits up to 25 s for the next one (long poll)
    GET  /api/v1/integrations         the state of the built-in adapters (SayIntentions.AI, VATSIM)
Write, with the key from the file named in integration.json ("Authorization: Bearer <key>"):
    POST /api/v1/message  {"from": "MYTOOL", "text": "..."}
                                      a message for the pilot: shown on the page, in the plugin's window in
                                      X-Plane and in the event stream. 400 characters, 6 a minute.
Inside X-Plane (the Dispatcher plugin): read-only datarefs dispatcher/flight/number, .../callsign, .../origin,
.../destination, .../alternate, .../aircraft, .../stand, .../phase, dispatcher/message/text, .../header,
dispatcher/connected; and dispatcher/inbox, a byte dataref another plugin writes a message into.

Discovery: <data folder>/integration.json is written at every start: {"app", "version", "apiVersion", "port",
"api" (the address), "tokenFile", "pid", "started"}. The key itself is in integration.token, readable by this user only.

Adapters (off until switched on in Settings; nothing goes out to the internet while they are off):
    SayIntentions.AI  reads its local flight.json (callsign, assigned gate); with the pilot's own developer key
                      (X-Developer-Key, from the SayIntentions pilot portal) sends the company stand with
                      SAPI assignGate, once per flight and stand.
    VATSIM            reads the public data feed (status.json -> v3): is the release's callsign connected,
                      which controllers are on at the origin and destination. Read only.
"""
import hmac, json, os, re, secrets, threading, time, urllib.error, urllib.parse, urllib.request
from collections import deque

API = 1
EVENTS_MAX = 500
WAIT_MAX_S = 25.0
MSG_TEXT_MAX = 400
MSG_PER_MIN = 6
FROM_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _.\-]{0,23}")
SI_BASE = "https://apipri.sayintentions.ai/sapi/"
SI_FLIGHT_URL = "http://localhost:43117/flightJSON"
VATSIM_STATUS = "https://status.vatsim.net/status.json"
VATSIM_TTL_S = 60.0
UA = "Dispatcher/3.1 (+X-Plane 12 dispatch; local)"


def _text(s, n):
    s = "".join(c if c.isprintable() or c == "\n" else " " for c in str(s or ""))
    return "\n".join(" ".join(l.split()) for l in s.split("\n")).strip()[:n]


def _get_json(url, headers=None, timeout=10, max_bytes=8_000_000):
    req = urllib.request.Request(url, headers=dict({"User-Agent": UA, "Accept": "application/json"}, **(headers or {})))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read(max_bytes).decode("utf-8", "replace"))


class Hub:
    """The API's state: key, events, adapter settings. The app gives it functions to read its own state."""

    def __init__(self, data_dir, port, version, log, flight, messages, connection, post, secret, write_private):
        self.dir, self.port, self.version, self.log = data_dir, port, version, log
        self.flight_fn, self.messages_fn, self.conn_fn, self.post_fn = flight, messages, connection, post
        self.secret, self.write_private = secret, write_private          # (data, protect) -> bytes; (path, text)
        self.cv = threading.Condition()
        self.events, self.seq = deque(maxlen=EVENTS_MAX), 0
        self.last, self.sent = {}, deque(maxlen=MSG_PER_MIN)
        self.cfg_path = os.path.join(data_dir, "integrations.json")
        self.cfg = self._load()
        self.token = self._token()
        self.si, self.vatsim = SayIntentions(self), Vatsim(self)

    # ── files ──
    def _load(self):
        import selfcheck
        return selfcheck.load_json(self.cfg_path, {}, valid=lambda v: isinstance(v, dict), log=self.log)

    def save(self):
        tmp = self.cfg_path + ".tmp"
        self.write_private(tmp, json.dumps(self.cfg, indent=1))
        os.replace(tmp, self.cfg_path)

    def _token(self):
        p = os.path.join(self.dir, "integration.token")
        try:
            with open(p, encoding="utf-8") as f:
                t = f.read().strip()
            if re.fullmatch(r"[A-Za-z0-9_\-]{32,64}", t):
                return t
        except OSError:
            pass
        t = secrets.token_urlsafe(32)
        self.write_private(p, t)
        return t

    def publish(self):
        """integration.json: how another program finds this API. Written at every start."""
        info = {"app": "Dispatcher", "version": self.version, "apiVersion": API, "port": self.port,
                "api": f"http://127.0.0.1:{self.port}/api/v{API}", "tokenFile": os.path.join(self.dir, "integration.token"),
                "pid": os.getpid(), "started": int(time.time())}
        tmp = os.path.join(self.dir, "integration.json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(info, f, indent=1)
        os.replace(tmp, os.path.join(self.dir, "integration.json"))
        return info

    def authorized(self, header):
        h = str(header or "")
        return h.startswith("Bearer ") and hmac.compare_digest(h[7:].strip().encode(), self.token.encode())

    # ── events ──
    def emit(self, typ, data):
        with self.cv:
            self.seq += 1
            self.events.append({"n": self.seq, "t": round(time.time(), 3), "type": typ, "data": data})
            self.cv.notify_all()

    def wait(self, since, wait_s):
        end = time.time() + max(0.0, min(WAIT_MAX_S, wait_s))
        with self.cv:
            while True:
                out = [e for e in self.events if e["n"] > since]
                left = end - time.time()
                if out or left <= 0:
                    lost = bool(self.events) and 0 < since < self.events[0]["n"] - 1
                    return {"next": self.seq, "lost": lost, "events": out}
                self.cv.wait(left)

    def flight(self):
        return self.flight_fn()

    def status(self):
        c = self.conn_fn() or {}
        return {"app": "Dispatcher", "version": self.version, "apiVersion": API, "time": int(time.time()),
                "xplane": c.get("xplane"), "plugin": c.get("plugin"), "flightOpen": bool(self.flight())}

    def messages(self, since=""):
        ms = self.messages_fn() or []
        out, take = [], not since
        for m in ms:
            if take:
                out.append({k: m.get(k) for k in ("id", "type", "from", "to", "text", "created", "status")})
            elif m.get("id") == since:
                take = True
        return out[-100:]

    def tick(self):
        """Once a second: what changed becomes events; the adapters act on it."""
        f = self.flight() or {}
        now = {"flight": f.get("id"), "phase": f.get("phase"), "stand": f.get("stand"),
               "times": json.dumps(f.get("times") or {}, sort_keys=True)}
        ms = self.messages_fn() or []
        if not self.last:                                     # the first look: the state as it is, no events
            self.last = dict(now, msg=(ms[-1].get("id") if ms else None) or "")
            return
        if now["flight"] != self.last.get("flight"):
            self.emit("flight", f or None)
        else:
            if now["phase"] != self.last.get("phase"):
                self.emit("phase", {"flight": f.get("id"), "phase": f.get("phase")})
            if now["times"] != self.last.get("times"):
                self.emit("times", {"flight": f.get("id"), "times": f.get("times")})
            if now["stand"] != self.last.get("stand"):
                self.emit("stand", {"flight": f.get("id"), "stand": f.get("stand"), "airport": f.get("destination")})
        last_id = ms[-1].get("id") if ms else None
        if self.last.get("msg") is not None and last_id != self.last.get("msg"):
            seen = self.last["msg"]
            new = ms[[m.get("id") for m in ms].index(seen) + 1:] if seen in [m.get("id") for m in ms] else ms[-1:]
            for m in new:
                self.emit("message", {k: m.get(k) for k in ("id", "type", "from", "to", "text", "created", "status")})
        now["msg"] = last_id or ""
        self.last = now
        try:
            self.si.tick(f)
        except Exception as e:                                # an adapter never stops the API
            self.log(f"SayIntentions adapter: {type(e).__name__}: {e}")

    def run(self):
        while True:
            time.sleep(1.0)
            try:
                self.tick()
            except Exception as e:
                self.log(f"integrations: {type(e).__name__}: {e}")

    # ── writes ──
    def post_message(self, data):
        if not isinstance(data, dict):
            return 400, "a JSON object is expected"
        frm, text = str(data.get("from") or "").strip(), _text(data.get("text"), MSG_TEXT_MAX)
        if not FROM_RE.fullmatch(frm):
            return 400, "'from': 1 to 24 letters, digits, space, _ . -"
        if not text:
            return 400, "'text' is empty"
        now = time.time()
        if len(self.sent) == MSG_PER_MIN and now - self.sent[0] < 60:
            return 429, f"at most {MSG_PER_MIN} messages a minute"
        why = self.post_fn(frm.upper(), text)
        if why:
            return 409, why
        self.sent.append(now)
        return 200, ""

    # ── settings for the page ──
    def view(self):
        return {"api": f"http://127.0.0.1:{self.port}/api/v{API}", "tokenFile": os.path.join(self.dir, "integration.token"),
                "sayintentions": self.si.view(), "vatsim": self.vatsim.view()}

    def set(self, data):
        if not isinstance(data, dict):
            return "a JSON object is expected"
        if "sayintentions" in data:
            why = self.si.set(data["sayintentions"])
            if why:
                return why
        if "vatsim" in data and isinstance(data["vatsim"], dict) and "enabled" in data["vatsim"]:
            self.cfg.setdefault("vatsim", {})["enabled"] = bool(data["vatsim"]["enabled"])
        self.save()
        return ""


class SayIntentions:
    def __init__(self, hub):
        self.hub, self.done, self.note, self.fj_at, self.fj = hub, set(), "", 0.0, None

    def cfg(self):
        return self.hub.cfg.setdefault("sayintentions", {"enabled": False, "sendStand": True})

    def devkey(self):
        b = self.cfg().get("devkey")
        if not b:
            return ""
        try:
            import base64
            return self.hub.secret(base64.b64decode(b), False).decode()
        except Exception:
            return ""

    def flight_json(self):
        """SayIntentions' own flight.json (it exists only while a flight is running), read at most every 5 s."""
        if time.time() - self.fj_at < 5:
            return self.fj
        self.fj_at, self.fj = time.time(), None
        base = os.environ.get("LOCALAPPDATA")
        p = os.path.join(base, "SayIntentionsAI", "flight.json") if base else ""
        try:
            if p and os.path.isfile(p):
                with open(p, encoding="utf-8-sig") as f:
                    self.fj = json.load(f)
            elif self.cfg().get("enabled"):
                self.fj = _get_json(SI_FLIGHT_URL, timeout=2, max_bytes=2_000_000)
        except (OSError, ValueError):
            self.fj = None
        return self.fj

    def details(self):
        fj = self.flight_json()
        d = fj.get("flight_details") if isinstance(fj, dict) else None
        return d if isinstance(d, dict) else {}

    def view(self):
        c, d = self.cfg(), self.details()
        cur = d.get("current_flight") if isinstance(d.get("current_flight"), dict) else {}
        return {"enabled": bool(c.get("enabled")), "sendStand": bool(c.get("sendStand", True)), "devkey": bool(self.devkey()),
                "running": bool(d), "callsign": str(d.get("callsign") or ""), "assignedGate": str(cur.get("assigned_gate") or ""),
                "note": self.note}

    def set(self, v):
        if not isinstance(v, dict):
            return "sayintentions: a JSON object is expected"
        c = self.cfg()
        for k in ("enabled", "sendStand"):
            if k in v:
                c[k] = bool(v[k])
        if "devkey" in v:
            k = str(v["devkey"] or "").strip()
            if k and not re.fullmatch(r"[A-Za-z0-9_\-.]{8,200}", k):
                return "That does not look like a SayIntentions developer key."
            import base64
            if k:
                c["devkey"] = base64.b64encode(self.hub.secret(k.encode(), True)).decode()
            else:
                c.pop("devkey", None)
        return ""

    def assign_gate(self, airport, gate):
        api_key, dev = str(self.details().get("api_key") or ""), self.devkey()
        if not api_key or not dev:
            return "SayIntentions is not running a flight" if not api_key else "no developer key"
        q = urllib.parse.urlencode({"api_key": api_key, "gate": gate, "airport": airport})
        req = urllib.request.Request(SI_BASE + "assignGate?" + q, headers={"User-Agent": UA, "X-Developer-Key": dev})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                r.read(65536)
        except urllib.error.HTTPError as e:
            return f"SayIntentions answered HTTP {e.code}"
        except OSError as e:
            return f"SayIntentions not reachable: {getattr(e, 'reason', e)}"
        return ""

    def tick(self, f):
        c = self.cfg()
        if not (c.get("enabled") and c.get("sendStand", True) and f.get("stand") and f.get("destination")):
            return
        stand = re.sub(r"^(STAND|GATE)\s+", "", str(f["stand"]).upper()).strip()
        key = (f.get("id"), f["destination"], stand)
        if not stand or key in self.done:
            return
        self.done.add(key)                                    # once per flight and stand, also when it failed
        why = self.assign_gate(f["destination"], stand)
        self.note = (f"stand {stand} at {f['destination']} sent" if not why else why) + time.strftime(" (%H:%MZ)", time.gmtime())
        self.hub.log("SayIntentions: " + self.note)


class Vatsim:
    def __init__(self, hub):
        self.hub, self.at, self.feed, self.note, self.lock = hub, 0.0, None, "", threading.Lock()

    def view(self):
        on = bool(self.hub.cfg.get("vatsim", {}).get("enabled"))
        out = {"enabled": on, "note": self.note}
        if on:
            f = self.hub.flight() or {}
            out.update(self.lookup(f.get("callsign"), f.get("origin"), f.get("destination")))
        return out

    def _feed(self):
        with self.lock:
            if self.feed is not None and time.time() - self.at < VATSIM_TTL_S:
                return self.feed
            try:
                st = _get_json(VATSIM_STATUS)
                urls = (st.get("data") or {}).get("v3") or []
                if not urls:
                    raise ValueError("no v3 address in VATSIM's status file")
                self.feed, self.note = _get_json(urls[0], timeout=20), ""
            except (OSError, ValueError) as e:
                self.note = f"VATSIM data not reachable: {e}"
            self.at = time.time()
            return self.feed

    def lookup(self, callsign, origin, dest):
        feed = self._feed() or {}
        pilots, ctl = feed.get("pilots") or [], (feed.get("controllers") or []) + (feed.get("atis") or [])
        cs = str(callsign or "").upper()
        at = lambda icao: sorted(c.get("callsign", "") for c in ctl if icao and str(c.get("callsign", "")).upper().startswith(icao.upper() + "_"))
        return {"connected": bool(cs) and any(str(p.get("callsign", "")).upper() == cs for p in pilots),
                "atcOrigin": at(origin), "atcDestination": at(dest), "feedTime": (feed.get("general") or {}).get("update_timestamp")}
