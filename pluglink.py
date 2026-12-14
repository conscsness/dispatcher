"""The link to the Dispatcher plugin inside X-Plane (10 Dec 2026).

The plugin (plugin/src/dispatcher.cpp) opens ONE local connection to this program:
    GET /plugin/link   with the header  Upgrade: dispatcher-plugin/1
answered with 101; from then on both sides send lines of UTF-8 text.

plugin -> program, one JSON object per line
    {"hello":{"ver":"1.0.2","xp":12404,"sdk":440,"os":"win"}}
    {"t":<ms>,"flight":1,"v":{"<dataref>":<value>, ...},"miss":["<dataref>", ...]}     ten times a second;
        "v" holds only what changed. Byte datarefs are base64, arrays are lists: as X-Plane's web API gives them.
    {"ask":"WX"}                     a button in the plugin's window
    {"plan":1}                       the plugin wants this leg's .fms plan
    {"inbox":"..."}                  another plugin wrote a message into dispatcher/inbox
    {"done":{"id":7,"ok":1}}         answer to a write
    {"note":"..."}                   one line for the log
program -> plugin, tab-separated
    W <dataref> ...                  the datarefs wanted (replaces the list before)
    U <field> <text>                 a field of the plugin's window; \\n and \\t are written as two characters
    S <id> <dataref> <base64>        write a byte dataref (the plugin accepts only its own short list)
    F <name> <base64>                an .fms plan for the FMS

Everything is asked for by name the first time it is needed, and dropped when nobody has asked for
WANT_KEEP_S. While nothing is connected, or nothing arrived for FRESH_S (X-Plane is loading), every
read answers "unknown" and the caller uses the web API as before.
"""
import json, re, threading, time

PROTO = "dispatcher-plugin/1"
NAME = re.compile(r"^[A-Za-z0-9_./\-]{3,200}$")
FRESH_S = 3.0
WANT_KEEP_S = 90.0
WANT_MAX = 400
WAIT_S = 0.6                 # a name asked for the first time: how long its first value may take
LINE_MAX = 4_000_000
UNKNOWN = object()           # no answer from the plugin: ask the web API


def esc(s):
    return str(s).replace("\\", "\\\\").replace("\n", "\\n").replace("\t", "\\t").replace("\r", "")


class PluginLink:
    def __init__(self, log=lambda m: None, on_ask=None, on_plan=None):
        self.log, self.on_ask, self.on_plan = log, on_ask, on_plan
        self.on_inbox = None          # text -> None: a message another plugin wrote into dispatcher/inbox
        self.enabled = lambda: True
        self.cv = threading.Condition()
        self.out = None               # write function of the current connection
        self.gen = 0                  # connection number: an old one ending never clears a new one
        self.hello = {}
        self.vals, self.miss, self.want = {}, set(), {}
        self.sent_want = None
        self.at, self.flight = 0.0, False
        self.ui = {}
        self.acks, self.next_id = {}, 1

    # state
    def fresh(self):
        return self.out is not None and time.time() - self.at < FRESH_S and self.enabled()

    def status(self):
        with self.cv:
            return {"connected": self.out is not None, "fresh": self.fresh(), "on": bool(self.enabled()), "ver": self.hello.get("ver"),
                    "xp": self.hello.get("xp"), "os": self.hello.get("os"), "refs": len(self.vals)}

    # reading
    def _ask(self, names, now):
        new = [n for n in names if n not in self.want]
        for n in names:
            self.want[n] = now
        if new or self.sent_want is None:
            self._send_want(now)
        return new

    def _send_want(self, now):
        keep = {n: t for n, t in self.want.items() if now - t < WANT_KEEP_S}
        if len(keep) > WANT_MAX:
            keep = dict(sorted(keep.items(), key=lambda q: -q[1])[:WANT_MAX])
        for n in set(self.want) - set(keep):
            self.vals.pop(n, None); self.miss.discard(n)
        self.want = keep
        key = tuple(sorted(keep))
        if key != self.sent_want:
            self.sent_want = key
            self._put("W\t" + "\t".join(key))

    def read_many(self, names, wait=WAIT_S):
        """{name: value or None (X-Plane has no such dataref)}, or UNKNOWN when the plugin cannot answer."""
        names = list(names)
        if any(not NAME.match(n) for n in names):
            return UNKNOWN
        with self.cv:
            if not self.fresh():
                return UNKNOWN
            self._ask(names, time.time())
            end = time.time() + wait
            while any(n not in self.vals and n not in self.miss for n in names):
                left = end - time.time()
                if left <= 0 or self.out is None:
                    return UNKNOWN
                self.cv.wait(left)
            return {n: self.vals.get(n) for n in names} if self.fresh() else UNKNOWN

    def read(self, name):
        r = self.read_many([name])
        return r if r is UNKNOWN else r[name]

    # writing
    def write(self, name, b64, wait=2.0):
        """True / False from the plugin, UNKNOWN when it is not there."""
        if not NAME.match(name) or not re.fullmatch(r"[A-Za-z0-9+/=]{0,4000}", str(b64)):
            return False
        with self.cv:
            if not self.fresh():
                return UNKNOWN
            i, self.next_id = self.next_id, self.next_id + 1
            self._put(f"S\t{i}\t{name}\t{b64}")
            end = time.time() + wait
            while i not in self.acks:
                left = end - time.time()
                if left <= 0 or self.out is None:
                    return False
                self.cv.wait(left)
            return self.acks.pop(i)

    # the plugin's window
    def show(self, fields):
        """Send the fields that changed."""
        with self.cv:
            for k, v in fields.items():
                v = esc(v)
                if self.ui.get(k) != v:
                    self.ui[k] = v
                    self._put(f"U\t{k}\t{v}")

    def send_plan(self, name, b64):
        with self.cv:
            self._put(f"F\t{esc(name)}\t{b64}")

    # connection
    def _put(self, line):
        out = self.out
        if out is None:
            return
        try:
            out((line + "\n").encode("utf-8"))
        except OSError:
            self.out = None
            self.cv.notify_all()

    def attach(self, write):
        with self.cv:
            self.gen += 1
            self.out, self.hello = write, {}
            self.vals, self.miss, self.sent_want, self.at, self.flight = {}, set(), None, 0.0, False
            self.acks = {}
            ui, self.ui = self.ui, {}
            self._put("W" + "".join("\t" + n for n in sorted(self.want)))
            self.sent_want = tuple(sorted(self.want))
            for k, v in ui.items():                    # the window is filled at once again
                self.ui[k] = v
                self._put(f"U\t{k}\t{v}")
            self.cv.notify_all()
            return self.gen

    def detach(self, gen):
        with self.cv:
            if gen == self.gen:
                self.out = None
                self.vals, self.miss, self.at = {}, set(), 0.0
                self.cv.notify_all()

    def take(self, line):
        """One line from the plugin."""
        try:
            m = json.loads(line)
        except ValueError:
            return
        if not isinstance(m, dict):
            return
        if "v" in m or "t" in m:
            with self.cv:
                v = m.get("v")
                if isinstance(v, dict):
                    for k, x in v.items():
                        self.vals[k] = x; self.miss.discard(k)
                for k in m.get("miss") or []:
                    self.miss.add(k); self.vals.pop(k, None)
                self.flight = bool(m.get("flight"))
                self.at = time.time()
                if self.at - min(self.want.values(), default=self.at) > WANT_KEEP_S:
                    self._send_want(self.at)
                self.cv.notify_all()
        if isinstance(m.get("hello"), dict):
            self.hello = {k: m["hello"].get(k) for k in ("ver", "xp", "sdk", "os")}
            self.log(f"X-Plane plugin connected: {self.hello}")
        if isinstance(m.get("done"), dict) and isinstance(m["done"].get("id"), int):
            with self.cv:
                self.acks[m["done"]["id"]] = bool(m["done"].get("ok"))
                self.cv.notify_all()
        if isinstance(m.get("note"), str):
            self.log("X-Plane plugin: " + re.sub(r"[^\x20-\x7e]", " ", m["note"])[:200])
        if isinstance(m.get("ask"), str) and self.on_ask:
            threading.Thread(target=self.on_ask, args=(m["ask"][:8],), daemon=True).start()
        if m.get("plan") and self.on_plan:
            threading.Thread(target=self.on_plan, daemon=True).start()
        if isinstance(m.get("inbox"), str) and m["inbox"].strip() and self.on_inbox:
            text = " ".join(m["inbox"].split())[:400]
            threading.Thread(target=self.on_inbox, args=(text,), daemon=True).start()

    def serve(self, rfile, write):
        """Runs in the connection's own thread until the plugin goes away."""
        gen = self.attach(write)
        try:
            while True:
                line = rfile.readline(LINE_MAX)
                if not line or not line.endswith(b"\n") or gen != self.gen:
                    break
                self.take(line.decode("utf-8", "replace"))
        except OSError:
            pass
        finally:
            self.detach(gen)
            self.log("X-Plane plugin disconnected")
