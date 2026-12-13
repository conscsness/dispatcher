"""The open channel (integrations.py, /api/v1): the real server code on a test port, a temporary data folder,
fake SayIntentions and VATSIM servers on 127.0.0.1. Never contacts the internet, X-Plane or the real Dispatcher.
Run:  python tests/t_api.py
"""
import http.client, http.server, importlib.machinery, importlib.util, json, os, shutil, sys, tempfile, threading, time
import urllib.parse
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__)); APP = os.path.dirname(HERE); sys.path.insert(0, APP)
TMP = tempfile.mkdtemp(prefix="dsp_api_")
os.environ["LOCALAPPDATA"] = TMP; os.environ["XDG_DATA_HOME"] = TMP; os.environ["HOME"] = TMP
passes, fails = [], []
def check(name, got, want=True):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + name + f": {got!r}"[:400] + ("" if ok else f"  (want {want!r})"))
    (passes if ok else fails).append(name)

import integrations, acars, plat  # noqa: E402
loader = importlib.machinery.SourceFileLoader("dispatcher", os.path.join(APP, "Dispatcher.pyw"))
spec = importlib.util.spec_from_loader("dispatcher", loader); app = importlib.util.module_from_spec(spec); loader.exec_module(app)
check("0 data folder in TEMP", app.DATA_DIR.startswith(TMP))
os.makedirs(app.DATA_DIR, exist_ok=True)
app.ACARS = acars.Acars(app.XP, app.FOLLOW, app.DATA_DIR, os.path.join(TMP, "xp"), lambda m: None)
check("0 own Hoppie stations, made once", bool(acars.STATION_RE.fullmatch(acars.RX_STATION)) and acars.STATION == "DSP" + acars.RX_STATION)
app.start_api(); API = app.API
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler); PORT = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()

def req(method, path, body=None, headers=None, host=None):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=40)
    h = {"Host": host or f"127.0.0.1:{PORT}"}
    h.update(headers or {})
    data = json.dumps(body).encode() if body is not None else None
    if data is not None:
        h["Content-Type"] = "application/json"
    c.request(method, path, body=data, headers=h)
    r = c.getresponse(); raw = r.read(); c.close()
    try:
        return r.status, json.loads(raw)
    except ValueError:
        return r.status, raw

# ── 1. discovery ──
info = json.load(open(os.path.join(app.DATA_DIR, "integration.json")))
check("1 integration.json names the API and the key file", (info["api"], os.path.isfile(info["tokenFile"])), (f"http://127.0.0.1:{app.PORT}/api/v1", True))
tok = open(info["tokenFile"]).read().strip()
check("1 key: long and random", len(tok) >= 40)
if not plat.WIN:
    check("1 key file readable by this user only", oct(os.stat(info["tokenFile"]).st_mode & 0o777), "0o600")
check("1 the same key after a restart", integrations.Hub(app.DATA_DIR, 1, "x", print, lambda: None, list, dict, None, None, plat.private_write).token, tok)
s, v = req("GET", "/api/v1"); check("1 index", (s, v["api"], "status" in v["read"]), (200, 1, True))
s, v = req("GET", "/api/v1", host="evil.example:%d" % PORT); check("1 another host name is refused (DNS rebinding)", s, 403)
s, v = req("GET", "/api/v1/nothing"); check("1 unknown endpoint", s, 404)

# ── 2. reading ──
s, v = req("GET", "/api/v1/status"); check("2 status", (s, v["app"], v["version"], v["flightOpen"]), (200, "Dispatcher", app.VERSION, False))
s, v = req("GET", "/api/v1/flight"); check("2 no flight", v, {"flight": None})
API.tick(); n0 = API.seq
app.ACARS.set_flight({"id": "R1", "flt": "870", "cs": "ACA870", "dep": "CYUL", "dest": "LFPG", "altn": "LFPO", "ac": "A333",
                      "acName": "Airbus A330-300", "pax": 280, "filed": True, "schedOut": 1797000000})
s, v = req("GET", "/api/v1/flight"); f = v["flight"]
check("2 the open release", (f["number"], f["callsign"], f["origin"], f["destination"], f["alternate"], f["aircraft"], f["phase"], f["stand"]),
      ("AC870", "ACA870", "CYUL", "LFPG", "LFPO", "A333", "gate", None))
API.tick()
s, v = req("GET", f"/api/v1/events?since={n0}&wait=0")
check("2 event: flight opened", [(e["type"], (e["data"] or {}).get("id")) for e in v["events"]], [("flight", "R1")])
got = {}
def waiter():
    got["v"] = req("GET", f"/api/v1/events?since={v['next']}&wait=10")[1]
t = threading.Thread(target=waiter); t.start(); time.sleep(0.5)
app.ACARS.flight["_gate"] = "GATE 52"; API.tick(); t.join(12)
check("2 long poll wakes on the next change: stand", [(e["type"], e["data"]["stand"], e["data"]["airport"]) for e in got["v"]["events"]], [("stand", "GATE 52", "LFPG")])
a = time.time(); s, v2 = req("GET", f"/api/v1/events?since={got['v']['next']}&wait=1"); check("2 nothing new: waits, then empty", (v2["events"], 0.9 < time.time() - a < 3), ([], True))
s, v = req("GET", "/api/v1/events?since=x"); check("2 bad numbers", s, 400)

# ── 3. writing ──
s, v = req("POST", "/api/v1/message", {"from": "RAMP", "text": "Stand 52 ready"}); check("3 no key: refused", (s, v["ok"]), (401, False))
H = {"Authorization": "Bearer " + tok}
s, v = req("POST", "/api/v1/message", {"from": "RAMP", "text": "Stand 52 ready"}, {"Authorization": "Bearer wrong"}); check("3 wrong key: refused", s, 401)
s, v = req("POST", "/api/v1/message", {"from": "RAMP", "text": "Stand 52 ready"}, dict(H, Origin="http://evil.example")); check("3 from a web page: refused", s, 403)
s, v = req("POST", "/api/v1/message", {"from": "", "text": "x"}, H); check("3 'from' needed", s, 400)
s, v = req("POST", "/api/v1/message", {"from": "RAMP", "text": "  "}, H); check("3 empty text", s, 400)
s, v = req("POST", "/api/v1/message", {"from": "RAMP", "text": "Stand 52 ready\x07 " + "x" * 600}, H); check("3 accepted", (s, v["ok"]), (200, True))
m = [x for x in app.ACARS.state()["messages"] if x["type"] == "EXT"]
check("3 kept with the telexes, cleaned and cut to 400", (len(m), m[-1]["from"], m[-1]["rel"], len(m[-1]["text"]), "\x07" in m[-1]["text"]), (1, "RAMP", "R1", 400, False))
check("3 shown in the plugin's window", app.plugin_view()["msg"].startswith("Stand 52 ready"))
API.tick(); s, v = req("GET", f"/api/v1/messages"); check("3 /messages lists it", v["messages"][-1]["type"], "EXT")
for i in range(5): req("POST", "/api/v1/message", {"from": "RAMP", "text": f"m{i}"}, H)
s, v = req("POST", "/api/v1/message", {"from": "RAMP", "text": "too many"}, H); check("3 six a minute, then refused", s, 429)

# ── 4. SayIntentions ──
calls = []
class FakeSI(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        calls.append((self.path, self.headers.get("X-Developer-Key")))
        self.send_response(200); self.send_header("Content-Length", "2"); self.end_headers(); self.wfile.write(b"{}")
    def log_message(self, *a): pass
fs = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeSI); threading.Thread(target=fs.serve_forever, daemon=True).start()
integrations.SI_BASE = f"http://127.0.0.1:{fs.server_address[1]}/sapi/"
os.makedirs(os.path.join(TMP, "SayIntentionsAI"))
json.dump({"flight_details": {"api_key": "pilotkey123", "callsign": "ACA870", "current_flight": {"assigned_gate": "B12"}}},
          open(os.path.join(TMP, "SayIntentionsAI", "flight.json"), "w"))
API.si.fj_at = 0
s, v = req("GET", "/api/v1/integrations"); si = v["sayintentions"]
check("4 off by default; its flight.json is seen", (si["enabled"], si["running"], si["callsign"], si["assignedGate"], si["devkey"]), (False, True, "ACA870", "B12", False))
API.si.done.clear(); API.tick(); check("4 off: nothing sent", calls, [])
s, v = req("POST", "/api/v1/integrations", {"sayintentions": {"enabled": True, "devkey": "bad key!"}}); check("4 a wrong-looking key is refused", s, 400)
s, v = req("POST", "/api/v1/integrations", {"sayintentions": {"enabled": True, "devkey": "dev-KEY_12345"}})
check("4 switched on with a key", (s, v["sayintentions"]["enabled"], v["sayintentions"]["devkey"]), (200, True, True))
check("4 the key is not kept as text", "dev-KEY_12345" not in open(os.path.join(app.DATA_DIR, "integrations.json")).read())
API.tick(); time.sleep(0.3)
q = urllib.parse.urlparse(calls[0][0]) if calls else None
check("4 the company stand goes to SAPI assignGate", (q.path, dict(urllib.parse.parse_qsl(q.query)), calls[0][1]) if q else None,
      ("/sapi/assignGate", {"api_key": "pilotkey123", "gate": "52", "airport": "LFPG"}, "dev-KEY_12345"))
API.tick(); check("4 once per flight and stand", len(calls), 1)
app.ACARS.flight["_gate"] = "GATE 54"; API.tick(); check("4 a new stand is sent again", (len(calls), "gate=54" in calls[-1][0]), (2, True))

# ── 5. VATSIM ──
feeds = {"status": {"data": {"v3": ["http://feed/v3"]}},
         "feed": {"general": {"update_timestamp": "2026-12-12T00:00:00Z"}, "pilots": [{"callsign": "ACA870"}],
                  "controllers": [{"callsign": "CYUL_TWR"}, {"callsign": "LFPG_APP"}, {"callsign": "LFPGX_OBS"}], "atis": [{"callsign": "LFPG_ATIS"}]}}
seen = []
integrations._get_json = lambda url, **k: (seen.append(url), feeds["status"] if "status" in url else feeds["feed"])[1]
s, v = req("GET", "/api/v1/integrations"); check("5 off: nothing fetched", (v["vatsim"]["enabled"], seen), (False, []))
s, v = req("POST", "/api/v1/integrations", {"vatsim": {"enabled": True}}); va = v["vatsim"]
check("5 on: connected, controllers at origin and destination", (va["connected"], va["atcOrigin"], va["atcDestination"]),
      (True, ["CYUL_TWR"], ["LFPG_APP", "LFPG_ATIS"]))
req("GET", "/api/v1/integrations"); check("5 the feed is read at most once a minute", len(seen), 2)

srv.shutdown(); fs.shutdown()
print(f"{len(passes)} passed, {len(fails)} failed" + (f": {fails}" if fails else "")); print("ALL PASS" if not fails else "FAILURES")
sys.stdout.flush(); shutil.rmtree(TMP, ignore_errors=True); os._exit(1 if fails else 0)
