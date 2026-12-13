"""Requests must be addressed to this machine (127.0.0.1 or localhost on the server's port).
A page whose domain is re-pointed at 127.0.0.1 (DNS rebinding) is refused. TEMP data folder only."""
import http.client, http.server, importlib.machinery, importlib.util, json, os, sys, tempfile, threading

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
loader = importlib.machinery.SourceFileLoader("dispatcher", os.path.join(APP, "Dispatcher.pyw"))
spec = importlib.util.spec_from_loader("dispatcher", loader)
app = importlib.util.module_from_spec(spec); loader.exec_module(app)   # main() is not run
app.DATA_DIR = tempfile.mkdtemp(prefix="acd_host_")

srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()

passed, failed = 0, []
def check(name, got, want):
    global passed
    if got == want: passed += 1; print("PASS", name, got)
    else: failed.append(name); print("FAIL", name, "got", got, "want", want)

def req(method, path, host=None, origin=None, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    c.putrequest(method, path, skip_host=host is not None)
    if host is not None: c.putheader("Host", host)
    if origin: c.putheader("Origin", origin)
    data = json.dumps(body).encode() if body is not None else b""
    if method == "POST":
        c.putheader("Content-Type", "application/json"); c.putheader("Content-Length", str(len(data)))
    c.endheaders(data if method == "POST" else None)
    r = c.getresponse(); r.read(); c.close()
    return r.status

check("GET / with the normal Host", req("GET", "/"), 200)
check("GET / addressed to localhost", req("GET", "/", host=f"localhost:{port}"), 200)
check("GET /storage/state with a foreign Host refused", req("GET", "/storage/state", host=f"evil.example:{port}"), 403)
check("GET / with a foreign Host refused", req("GET", "/", host="evil.example"), 403)
check("GET /xp/api/v2/datarefs with a foreign Host refused", req("GET", "/xp/api/v2/datarefs", host=f"evil.example:{port}"), 403)
check("POST /storage/sync from the app origin", req("POST", "/storage/sync", origin=f"http://127.0.0.1:{port}", body={"changes": []}), 200)
check("POST /storage/sync from the localhost origin", req("POST", "/storage/sync", host=f"localhost:{port}",
      origin=f"http://localhost:{port}", body={"changes": []}), 200)
check("POST /storage/sync with a foreign Host refused", req("POST", "/storage/sync", host=f"evil.example:{port}",
      origin=f"http://evil.example:{port}", body={"changes": []}), 403)
check("POST /storage/sync from another origin refused", req("POST", "/storage/sync", origin="http://evil.example",
      body={"changes": []}), 403)
check("POST /storage/sync with no Origin (local tool)", req("POST", "/storage/sync", body={"changes": []}), 200)

srv.shutdown()
print(f"{passed} passed, {len(failed)} failed" + (f": {failed}" if failed else ""))
print("ALL PASS" if not failed else "FAILURES")
sys.exit(1 if failed else 0)
