"""The hardening of 1.0.2: reply headers, the SimBrief pass-through, other users on Linux, the log and the storage
history never piling up. Temp folders and a server on a free port only.  Run:  python tests/t_harden.py"""
import http.client, http.server, importlib.machinery, importlib.util, os, sys, tempfile, threading, time
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__)); APP = os.path.dirname(HERE); sys.path.insert(0, APP)
loader = importlib.machinery.SourceFileLoader("dispatcher", os.path.join(APP, "Dispatcher.pyw"))
spec = importlib.util.spec_from_loader("dispatcher", loader)
app = importlib.util.module_from_spec(spec); loader.exec_module(app)
import plat  # noqa: E402
fails, passes = [], []
def check(name, got, want=True):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + name + f": {got!r}"[:220] + ("" if ok else f"  (want {want!r})"))
    (passes if ok else fails).append(name)
TMP = tempfile.mkdtemp(prefix="dsp_hard_")

# ── 1. another user of the same computer (Linux) ──
proc = os.path.join(TMP, "tcp")
open(proc, "w").write("  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
                      "   0: 0100007F:9C40 0100007F:225D 01 00000000:00000000 00:00000000 00000000  1000        0 1 1 x\n"
                      "   1: 0100007F:9C41 0100007F:225D 01 00000000:00000000 00:00000000 00000000  1001        0 2 1 x\n")
check("1 my own program: taken", plat.linux_peer_is_me(0x9C40, proc, 1000), True)
check("1 another user's program: refused", plat.linux_peer_is_me(0x9C41, proc, 1000), False)
check("1 not in the list, or no /proc: not refused", (plat.linux_peer_is_me(1, proc, 1000), plat.linux_peer_is_me(1, os.path.join(TMP, "none"), 1000)), (True, True))

# ── 2. the server's replies ──
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler); port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
def get(path, headers=None, method="GET", body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10); c.request(method, path, body, headers or {})
    r = c.getresponse(); b = r.read(); c.close(); return r, b
r, b = get("/health")
check("2 no page can frame it, no type guessing, no Python version", (r.getheader("X-Frame-Options"), r.getheader("X-Content-Type-Options"), r.getheader("Content-Security-Policy"), "Python" in (r.getheader("Server") or "")),
      ("DENY", "nosniff", "frame-ancestors 'none'", False))
r, b = get("/")
check("2 the page itself carries them too", (r.status, r.getheader("X-Frame-Options")), (200, "DENY"))
if not plat.WIN:
    real = plat.linux_peer_is_me; plat.linux_peer_is_me = lambda p: False
    check("2 another user: nothing is read, nothing is changed", (get("/acars")[0].status, get("/update/start", {"Content-Type": "application/json"}, "POST", "{}")[0].status), (403, 403))
    plat.linux_peer_is_me = real
check("2 my own user: answered as before", get("/health")[0].status, 200)

# ── 3. SimBrief pass-through: data types only ──
class H(dict):
    def get_filename(self): return None
served = {}
app.sb_fetch = lambda url: (200, b"<script>alert(1)</script>", H({"Content-Type": served["t"]}))
out = []
for t in ("text/html; charset=utf-8", "application/json", "text/xml", "image/svg+xml", "application/xhtml+xml"):
    served["t"] = t; out.append(get("/?url=https://www.simbrief.com/x")[0].getheader("Content-Type").split(";")[0])
check("3 a page or picture from elsewhere comes back as plain text; data stays data", out, ["text/plain", "application/json", "text/xml", "text/plain", "text/plain"])

# ── 4. the storage history: real backups, never a pile ──
D = os.path.join(TMP, "data"); os.makedirs(D)
st = {"version": 0, "lists": {}, "items": {}}
t0 = time.mktime((2026, 11, 1, 12, 0, 0, 0, 0, -1))
for day in range(40):
    for k in range(30):
        st["version"] += 1
        app._write_state(D, st, t0 + day * 86400 + k * 60)
h = sorted(os.listdir(os.path.join(D, app.STORAGE_HISTORY)))
days = sorted({n[13:21] for n in h})
check("4 1200 saves over 40 days: at most 20 + 14 files stay", len(h) <= app.STORAGE_KEEP + app.STORAGE_DAYS, True)
check("4 one copy of each of the last 14 days is there", len(days), 14)
check("4 the newest save is always kept", h[-1].startswith("page_storage-20261210-1229"), True)

# ── 5. the log ──
app.LOG_FILE = os.path.join(TMP, "dispatcher.log")
with open(app.LOG_FILE, "w") as f:
    for i in range(60000):
        f.write(f"2026-12-14 00:00:00 line {i:06d} xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\n")
big = os.path.getsize(app.LOG_FILE); app.log_trim(); small = os.path.getsize(app.LOG_FILE)
lines = open(app.LOG_FILE).read().splitlines()
check("5 over 2 MB: the newest half stays, whole lines, the last line too", (big > app.LOG_MAX, small <= app.LOG_MAX // 2, lines[0].startswith("2026-12-14 00:00:00 line "), lines[-1].split()[3]), (True, True, True, "059999"))
app.log_trim(); check("5 a small log is left alone", os.path.getsize(app.LOG_FILE), small)
check("5 no copy left beside it", sorted(os.listdir(TMP)), ["data", "dispatcher.log", "tcp"])

print(f"{len(passes)} passed, {len(fails)} failed"); print("ALL PASS" if not fails else "FAILURES")
srv.shutdown(); sys.exit(1 if fails else 0)
