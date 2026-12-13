"""/xp/live feed (8 Dec 2026): X-Plane WebSocket path, REST fallback, LIVE_WS switch.
A fake X-Plane (REST + WebSocket on one port, like the real one) runs on 127.0.0.1:18086 in this
process; the real X-Plane (8086) and Dispatcher (8797) are never contacted. No network, no files.
Run:  python tests/t_livews.py
"""
import base64, hashlib, importlib.machinery, importlib.util, json, os, socket, socketserver, sys, threading, time
import urllib.parse
sys.dont_write_bytecode = True
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
PORT = 18086

fails, passes = [], []
def check(name, got, want):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + name + f": {got!r}" + ("" if ok else f"  (want {want!r})"))
    (passes if ok else fails).append(name)

def busy(port):
    s = socket.socket()
    s.settimeout(0.5)
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    finally:
        s.close()

if busy(PORT):
    print(f"ABORT: something already listens on 127.0.0.1:{PORT}; not binding a fake beside it")
    sys.exit(2)

loader = importlib.machinery.SourceFileLoader("dispatcher", os.path.join(APP, "Dispatcher.pyw"))
spec = importlib.util.spec_from_loader("dispatcher", loader)
app = importlib.util.module_from_spec(spec); loader.exec_module(app)   # main() is not run
check("import: no ACARS engine", app.ACARS, None)
app.XP_PORT = PORT                          # every X-Plane request of this module goes to the fake
app.LIVE_XP.TIMEOUT = 1.0

NAMES = dict(app.LIVE_REFS)


class Sim:
    """The fake simulator: position k moves lat up and lon down together, so a lat/lon pair from
    two different moments is visible (lat - 45 must equal -(lon + 73))."""
    def __init__(self):
        self.lock = threading.Lock()
        self.k = 0
        self.base_id = 100
        self.requests = []                 # (time, path) of every HTTP request
        self.reads = []                    # (time, name) of every REST value read
        self.ws_conns = []
        self.all_socks = []                # every connection, to drop them all on a "restart"
        self.subs = []                     # subscribe messages received
        self.push_hz = 50
        self.paused = False
        self.advance_on_read = False       # REST path: the sim moves between two reads
    def ids(self):
        return {n: self.base_id + i for i, n in enumerate(NAMES.values())}
    def value(self, name):
        k = self.k
        return {NAMES["lat"]: 45 + k * 1e-6, NAMES["lon"]: -73 - k * 1e-6, NAMES["hdg"]: 90.0,
                NAMES["gs"]: 5.0, NAMES["gnd"]: 1, NAMES["alt"]: 100.0, NAMES["zsec"]: 3600.0 + k / 10, NAMES["doy"]: 341}[name]
SIM = Sim()


def ws_frame(text, op=0x1):
    d = text.encode() if isinstance(text, str) else text
    n = len(d)
    head = bytes([0x80 | op]) + (bytes([n]) if n < 126 else bytes([126]) + n.to_bytes(2, "big"))
    return head + d


class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        sock = self.request
        sock.settimeout(5)
        with SIM.lock:
            SIM.all_socks.append(sock)
        buf = b""
        while True:
            while b"\r\n\r\n" not in buf:
                try:
                    c = sock.recv(4096)
                except OSError:
                    return
                if not c:
                    return
                buf += c
            head, buf = buf.split(b"\r\n\r\n", 1)
            lines = head.decode("latin-1").split("\r\n")
            path = lines[0].split(" ")[1]
            hdr = {l.split(":", 1)[0].strip().lower(): l.split(":", 1)[1].strip() for l in lines[1:] if ":" in l}
            with SIM.lock:
                SIM.requests.append((time.time(), path))
            if hdr.get("upgrade", "").lower() == "websocket":
                return self.websocket(sock, path, hdr, buf)
            u = urllib.parse.urlsplit(path)
            code, body = 404, {"error_code": "not_found"}
            if u.path == "/api/capabilities":
                code, body = 200, {"api": {"versions": ["v1", "v2", "v3"]}, "x-plane": {"version": "12.4.4"}}
            elif u.path == "/api/v2/datarefs":
                want = [v for k, v in urllib.parse.parse_qsl(u.query) if k == "filter[name]"]
                ids = SIM.ids()
                code, body = 200, {"data": [{"id": ids[n], "name": n, "value_type": "double"} for n in want if n in ids]}
            elif u.path.startswith("/api/v2/datarefs/") and u.path.endswith("/value"):
                i = int(u.path.split("/")[4])
                name = {v: k for k, v in SIM.ids().items()}.get(i)
                if name:
                    with SIM.lock:
                        SIM.reads.append((time.time(), name))
                        val = SIM.value(name)
                        if SIM.advance_on_read:
                            SIM.k += 1
                    code, body = 200, {"data": val}
            data = json.dumps(body).encode()
            try:
                sock.sendall(f"HTTP/1.1 {code} X\r\nContent-Type: application/json\r\nContent-Length: {len(data)}\r\n\r\n".encode() + data)
            except OSError:
                return

    def websocket(self, sock, path, hdr, buf):
        key = hdr["sec-websocket-key"]
        acc = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        sock.sendall(f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {acc}\r\n\r\n".encode())
        with SIM.lock:
            SIM.ws_conns.append((path, sock))
        sock.settimeout(0.005)
        subscribed, last_sent, unmasked = [], {}, False
        while True:
            try:
                c = sock.recv(65536)
                if not c:
                    return
                buf += c
            except socket.timeout:
                pass
            except OSError:
                return
            while len(buf) >= 2:                     # client frames (must be masked)
                n, i = buf[1] & 0x7F, 2
                if n == 126: n, i = int.from_bytes(buf[2:4], "big"), 4
                if not buf[1] & 0x80: unmasked = True
                if len(buf) < i + 4 + n: break
                m = buf[i:i + 4]; p = bytes(x ^ m[j % 4] for j, x in enumerate(buf[i + 4:i + 4 + n])); op = buf[0] & 0xF
                buf = buf[i + 4 + n:]
                if op == 0x8:
                    try: sock.close()
                    except OSError: pass
                    return
                msg = json.loads(p)
                with SIM.lock:
                    SIM.subs.append(msg)
                if msg["type"] == "dataref_subscribe_values":
                    subscribed = [d["id"] for d in msg["params"]["datarefs"]]
                    last_sent = {}
                    sock.sendall(ws_frame(json.dumps({"req_id": msg["req_id"], "type": "result", "success": True})))
                elif msg["type"] == "dataref_unsubscribe_values":
                    subscribed = []
            if unmasked:
                return
            if subscribed and not SIM.paused:
                time.sleep(1 / SIM.push_hz)
                with SIM.lock:
                    SIM.k += 1
                    byid = {v: k for k, v in SIM.ids().items()}
                    vals = {str(i): SIM.value(byid[i]) for i in subscribed if i in byid}
                changed = {i: v for i, v in vals.items() if last_sent.get(i) != v}   # only what changed (X-Plane docs)
                last_sent.update(changed)
                if changed:
                    try:
                        sock.sendall(ws_frame(json.dumps({"type": "dataref_update_values", "data": changed})))
                    except OSError:
                        return
            else:
                time.sleep(0.01)


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = False
    daemon_threads = True

srv = Server(("127.0.0.1", PORT), Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()

def drop_ws(everything=False):
    with SIM.lock:
        conns, SIM.ws_conns = SIM.ws_conns, []
        if everything:
            conns = conns + [(None, s) for s in SIM.all_socks]; SIM.all_socks = []
    for _, s in conns:
        try: s.shutdown(socket.SHUT_RDWR)
        except OSError: pass
        try: s.close()
        except OSError: pass

def wait_for(fn, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.02)
    return fn()

consistent = lambda v: abs((v["lat"] - 45) + (v["lon"] + 73)) < 1e-9


# ── 1. WebSocket path ─────────────────────────────────────────────────────────
check("switch on by default, beside LIVE_TTL_S", (app.LIVE_WS, app.LIVE_TTL_S), (True, 0.2))
feed = app.LIVE_FEED
check("the feed has its own REST connection (not the handler's, not flight following)",
      (feed.rest is not app.LIVE_XP, feed.rest is not app.XP, feed.rest is not app.FOLLOW.xp), (True, True, True))
check("nothing asked of X-Plane before the first /xp/live", (len(SIM.requests), feed.thread), (0, None))
v0 = app.xp_live()
check("first /xp/live answers at once from REST while the socket connects", (v0.get("ok"), consistent(v0) if v0.get("ok") else None), (True, True))
ok = wait_for(lambda: feed.latest())
check("WebSocket connected and delivering", bool(ok), True)
check("subscribed on /api/v3 (the documented WebSocket path) with ids from REST",
      ([p for p, _ in SIM.ws_conns][:1], sorted(d["id"] for d in SIM.subs[0]["params"]["datarefs"]), SIM.subs[0]["type"]),
      (["/api/v3"], sorted(SIM.ids().values()), "dataref_subscribe_values"))
reads0 = len(SIM.reads)
answers, t_call = [], []
end = time.time() + 1.0
while time.time() < end:
    a = time.perf_counter(); v = app.xp_live(); t_call.append(time.perf_counter() - a)
    answers.append(v); time.sleep(0.005)
check("fields unchanged (names and set)", sorted(answers[-1]), ["alt_ft", "doy", "ground", "gs_kt", "hdg", "lat", "lon", "ok", "t", "zsec"])
check("values and units unchanged", (answers[-1]["hdg"], answers[-1]["gs_kt"], answers[-1]["ground"], answers[-1]["alt_ft"], answers[-1]["doy"]),
      (90.0, round(5.0 * app.MS_TO_KT, 1), True, 328, 341))
check("lat and lon always from the same update (every answer for 1 s)", all(consistent(v) for v in answers), True)
ts = sorted({v["t"] for v in answers})
check("t is stamped per update (many distinct samples a second, about the push rate)", len(ts) >= 25, True)
check("no REST value reads while the socket delivers", len(SIM.reads) - reads0, 0)
check("/xp/live never waits on X-Plane (slowest call under 20 ms)", max(t_call) < 0.02, True)
check("only changed datarefs arrive, the rest are kept (doy sent once, still there)", answers[-1]["doy"], 341)

# ── 2. reconnect after a drop (X-Plane restarted: new session, new dataref ids) ──
s0 = feed.sessions
SIM.base_id = 500
drop_ws(everything=True)                     # X-Plane quit and started again: every connection breaks
app.LIVE_XP.down_until = 0
ok = wait_for(lambda: feed.sessions > s0 and feed.latest(), 8.0)
check("reconnects by itself after the socket drops", bool(ok), True)
check("re-resolves the ids of the new X-Plane session", sorted(d["id"] for d in SIM.subs[-1]["params"]["datarefs"]), sorted(SIM.ids().values()))
v = app.xp_live()
check("after the reconnect: same fields, lat/lon consistent", (sorted(v), consistent(v)),
      (["alt_ft", "doy", "ground", "gs_kt", "hdg", "lat", "lon", "ok", "t", "zsec"], True))

# ── 3. stale socket (sim paused / silent): REST answers instead ──
feed.stale_s = 0.3
app.LIVE_XP.conn = None; app.LIVE_XP._forget_names(); app.LIVE_XP.down_until = 0   # REST side saw the restart too
SIM.paused = True
time.sleep(0.5)
app.LIVE_CACHE["at"] = 0
r0 = len(SIM.reads)
v = app.xp_live()
check("no update for longer than the stale limit: REST answers", (v.get("ok"), len(SIM.reads) > r0), (True, True))
SIM.paused = False
feed.stale_s = None
wait_for(lambda: feed.latest())

# ── 4. idle: nobody asks -> socket closed, no request at all ──
feed.idle_s = 0.5
time.sleep(1.5)
check("idle: the feed thread stopped", feed.thread.is_alive(), False)
n0 = len(SIM.requests); live = sum(1 for _, s in SIM.ws_conns if s.fileno() != -1)
time.sleep(1.0)
check("idle: no request to X-Plane while nobody asks /xp/live", len(SIM.requests) - n0, 0)
check("idle: unsubscribed before closing", any(m["type"] == "dataref_unsubscribe_values" for m in SIM.subs), True)
feed.idle_s = None
app.xp_live()
check("asked again: the feed starts again", bool(wait_for(lambda: feed.latest())), True)

# ── 5. REST fallback on its own: lat and lon back to back, t between them, slow fields 1/s ──
feed.idle_s = 0.2
time.sleep(0.8)                              # feed idle and stopped
real_touch = feed.touch
feed.touch = lambda: None                    # WebSocket not available
SIM.advance_on_read = True                   # the sim moves between two REST reads
app.LIVE_CACHE["at"] = 0; app.LIVE_SLOW["at"] = 0
r0 = len(SIM.reads)
a = time.time(); v = app.xp_live(); b = time.time()
seq = SIM.reads[r0:]
names = [n for _, n in seq]
check("fallback: lat then lon first, back to back", names[:2], [NAMES["lat"], NAMES["lon"]])
check("fallback: t stamped between the lat and the lon read", seq[0][0] <= v["t"] + 0.0005 and v["t"] <= seq[1][0] + 0.0005, True)
check("fallback: fields unchanged", sorted(v), ["alt_ft", "doy", "ground", "gs_kt", "hdg", "lat", "lon", "ok", "t", "zsec"])
check("fallback: first sample reads all 8 datarefs once", len(names), 8)
n_slow = 0; r0 = len(SIM.reads); end = time.time() + 1.0
while time.time() < end:
    app.xp_live(); time.sleep(0.01)
slow = [n for _, n in SIM.reads[r0:] if n in (NAMES["alt"], NAMES["zsec"], NAMES["doy"])]
fast = [n for _, n in SIM.reads[r0:] if n == NAMES["lat"]]
check("fallback: alt/zsec/doy at most once a second, position every 200 ms", (len(slow) <= 6, 3 <= len(fast) <= 6), (True, True))
SIM.advance_on_read = False
feed.touch = real_touch

# ── 6. LIVE_WS = False: the old path, exactly ──
app.LIVE_WS = False
feed.idle_s = 0.2
time.sleep(0.6)
th = feed.thread
app.LIVE_CACHE["at"] = 0
r0 = len(SIM.reads); q0 = len(SIM.requests)
v = app.xp_live()
check("LIVE_WS False: the 8 reads in the old order", [n for _, n in SIM.reads[r0:]], list(NAMES.values()))
check("LIVE_WS False: no WebSocket started", (feed.thread is th, th.is_alive() if th else False), (True, False))
check("LIVE_WS False: same fields", sorted(v), ["alt_ft", "doy", "ground", "gs_kt", "hdg", "lat", "lon", "ok", "t", "zsec"])
bak = os.path.join(APP, "Dispatcher.pyw.bak-2026-12-08-smooth")
if os.path.exists(bak):
    old = open(bak, encoding="utf-8").read().replace('process_running("X-Plane.exe")', 'process_running()')
    body = lambda src, head: src[src.index(head):].split("\n# Created only when", 1)[0].split("\n# ── ", 1)[0].rstrip() + "\n"
    now_src = open(os.path.join(APP, "Dispatcher.pyw"), encoding="utf-8").read()
    check("LIVE_WS False: the old function body is unchanged (compared with the .bak)",
          body(now_src, "def _xp_live_old():").split("\n", 1)[1], body(old, "def xp_live():").split("\n", 1)[1])
app.LIVE_WS = True

# ── 7. X-Plane closed: answers fast, no hang, thread backs off ──
srv.shutdown(); srv.server_close(); drop_ws(everything=True)
wait_for(lambda: not feed.connected, 3.0)
check("X-Plane gone: the feed notices the closed socket", feed.connected, False)
app.XP_PORT = 9                              # nothing listens
feed.idle_s = None
app.LIVE_CACHE["at"] = 0
a = time.time(); v = app.xp_live(); dt = time.time() - a
check("X-Plane closed: ok false in under 2 s", (v.get("ok"), v.get("state") in ("not_running", "api_off"), dt < 2.0), (False, True, True))
a = time.time(); v = app.xp_live(); dt = time.time() - a
check("X-Plane closed: the next ask answers at once (backoff)", dt < 0.1, True)
feed.idle_s = 0.1
time.sleep(0.3)

print(f"\n{len(passes)} passed, {len(fails)} failed" + (f": {fails}" if fails else ""))
print("ALL PASS" if not fails else "FAILURES")
sys.exit(1 if fails else 0)
