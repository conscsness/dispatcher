"""Updates: once a day Dispatcher reads one small file from its own GitHub repository and says when a newer version
is there. Nothing is installed without a click. On Windows the click downloads the installer from that repository's
releases, checks its SHA-256 against the file read before, and starts it; on Linux it opens the release page.

update.json (in the repository, branch main):
  {"version": "1.1.0", "notes": "one line", "page": "https://github.com/<owner>/<repo>/releases/tag/v1.1.0",
   "windows": {"url": "https://github.com/<owner>/<repo>/releases/download/v1.1.0/Dispatcher-1.1.0-Setup.exe", "sha256": "..."}}
"""
import hashlib, json, os, re, threading, time, urllib.request

REPO = "conscsness/dispatcher"
INFO_URL = f"https://raw.githubusercontent.com/{REPO}/main/update.json"
RELEASES = f"https://github.com/{REPO}/releases/"
DOWNLOAD = re.compile(r"^https://github\.com/" + re.escape(REPO) + r"/releases/download/v[0-9.]+/Dispatcher-[0-9.]+-Setup\.exe$")
PAGE = re.compile(r"^https://github\.com/" + re.escape(REPO) + r"/releases(/tag/v[0-9.]+)?/?$")
EVERY_S, MAX_INFO, MAX_SETUP = 24 * 3600, 20000, 200 * 1024 * 1024
UA = {"User-Agent": "Dispatcher-update"}


def number(v):
    """"3.10.1" -> (3, 10, 1); None when it is not a version."""
    if not isinstance(v, str) or not re.fullmatch(r"\d+(\.\d+){1,3}", v):
        return None
    return tuple(int(x) for x in v.split("."))


def clean(raw, mine):
    """The update file as this program trusts it, or None: a newer version, addresses only in this repository."""
    if not isinstance(raw, dict) or number(raw.get("version")) is None or number(mine) is None:
        return None
    if number(raw["version"]) <= number(mine):
        return None
    out = {"version": raw["version"], "notes": str(raw.get("notes") or "")[:200],
           "page": raw["page"] if isinstance(raw.get("page"), str) and PAGE.match(raw["page"]) else RELEASES, "windows": None}
    w = raw.get("windows")
    if isinstance(w, dict) and isinstance(w.get("url"), str) and DOWNLOAD.match(w["url"]) and \
            isinstance(w.get("sha256"), str) and re.fullmatch(r"[0-9a-f]{64}", w["sha256"]):
        out["windows"] = {"url": w["url"], "sha256": w["sha256"]}
    return out


class Checker:
    def __init__(self, version, on_fn, log, opener=None):
        self.version, self.on_fn, self.log = version, on_fn, log
        self.open = opener or (lambda url, limit: self._get(url, limit))
        self.found, self.at, self.lock = None, 0.0, threading.Lock()

    @staticmethod
    def _get(url, limit):
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
            b = r.read(limit + 1)
        if len(b) > limit:
            raise ValueError("too large")
        return b

    def look(self, now=None):
        """At most once a day, and only when the switch is on. A failed look changes nothing and is not an error."""
        now = time.time() if now is None else now
        with self.lock:
            if not self.on_fn() or now - self.at < EVERY_S:
                return self.found
            self.at = now
        try:
            found = clean(json.loads(self.open(INFO_URL, MAX_INFO).decode("utf-8")), self.version)
        except Exception as e:                        # offline, no file yet, not JSON
            self.log(f"update check: nothing read ({type(e).__name__})")
            return self.found
        with self.lock:
            self.found = found
        if found:
            self.log(f"update check: version {found['version']} is available")
        return found

    def view(self):
        with self.lock:
            return dict(self.found) if self.found else None

    def fetch_setup(self, folder):
        """Downloads the installer into folder and checks it. Returns (path, "") or (None, why)."""
        f = self.view()
        if not f or not f.get("windows"):
            return None, "No installer is offered for this version."
        try:
            b = self.open(f["windows"]["url"], MAX_SETUP)
        except Exception as e:
            return None, f"The download did not work ({type(e).__name__}). Try again later, or download it from the release page."
        if hashlib.sha256(b).hexdigest() != f["windows"]["sha256"]:
            return None, "The downloaded file is not the released one (checksum differs). Nothing was started."
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"Dispatcher-{f['version']}-Setup.exe")
        with open(path + ".tmp", "wb") as fh:
            fh.write(b)
        os.replace(path + ".tmp", path)
        return path, ""
