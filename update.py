"""Updates: once a day Dispatcher reads one small file from its own GitHub repository and says when a newer version
is there. Nothing changes without a click. The click downloads this system's package from that repository's
releases, checks its SHA-256 against the file read before, unpacks it beside the data, checks every file against the
package's own manifest, and hands over to updater.py from the new package. That one waits until this Dispatcher
has closed, puts the new program in place of the old one in one step (the old one comes back if anything fails),
leaves no older copy behind and starts Dispatcher again.

update.json (in the repository, branch main; build_release.py writes it with every release):
  {"version": "1.1.0", "notes": "one line", "page": "https://github.com/<owner>/<repo>/releases/tag/v1.1.0",
   "windows": {"url": ".../releases/download/v1.1.0/Dispatcher-1.1.0-Setup.exe", "sha256": "..."},   (for 1.0.0)
   "packages": {"windows": {"url": ".../releases/download/v1.1.0/Dispatcher-1.1.0-Windows.zip", "sha256": "...", "size": n},
                "linux":   {"url": ".../releases/download/v1.1.0/Dispatcher-1.1.0-Linux.zip",   "sha256": "...", "size": n}}}

The hand-over is a contract every later version keeps:
  <python of the new package> <stage>/updater.py apply <program folder> <data folder> <process id> <old version> <new version>
"""
import hashlib, json, os, re, shutil, stat, sys, threading, time, urllib.request, zipfile
import ed25519

REPO = "conscsness/dispatcher"
INFO_URL = f"https://raw.githubusercontent.com/{REPO}/main/update.json"
RELEASES = f"https://github.com/{REPO}/releases/"
BASE = r"^https://github\.com/" + re.escape(REPO) + r"/releases/download/v(?P<v>[0-9.]+)/Dispatcher-(?P=v)-"
DOWNLOAD = re.compile(BASE + r"Setup\.exe$")
PACKAGE = {"windows": re.compile(BASE + r"Windows\.zip$"), "linux": re.compile(BASE + r"Linux\.zip$")}
PAGE = re.compile(r"^https://github\.com/" + re.escape(REPO) + r"/releases(/tag/v[0-9.]+)?/?$")
EVERY_S, RETRY_S, MAX_INFO, MAX_SETUP = 24 * 3600, 3600, 20000, 200 * 1024 * 1024
# update.json is signed (Ed25519). This is the public half; the private key is on the publisher's computer only, never
# in the repository. Without a valid signature a newer version is still announced, but only with a link to the release
# page: nothing is downloaded or installed by a click.
PUBLIC_KEY = bytes.fromhex("01cb186248b6594fa1dea504183a852cc8cda27d9a7b9ed21726ccbf0d710410")


def signed_bytes(raw):
    """What the signature covers: everything but "sig", in one fixed spelling."""
    return json.dumps({k: v for k, v in raw.items() if k != "sig"}, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def signature_ok(raw, key=None):
    sig = raw.get("sig")
    if not isinstance(sig, str) or not re.fullmatch(r"[0-9a-f]{128}", sig):
        return False
    return ed25519.verify(key or PUBLIC_KEY, signed_bytes(raw), bytes.fromhex(sig))
MAX_PACKAGE, MAX_UNPACKED, MAX_FILES = 200 * 1024 * 1024, 600 * 1024 * 1024, 5000
TOP = "Dispatcher/"                                    # every package holds one folder of that name
UA = {"User-Agent": "Dispatcher-update"}
SYSTEM = "windows" if sys.platform == "win32" else "linux"


def number(v):
    """"3.10.1" -> (3, 10, 1); None when it is not a version."""
    if not isinstance(v, str) or not re.fullmatch(r"\d+(\.\d+){1,3}", v):
        return None
    return tuple(int(x) for x in v.split("."))


def _file(d, rx, version):
    """{"url", "sha256", "size"} when d names this version's file in this repository, else None."""
    if not isinstance(d, dict) or not isinstance(d.get("url"), str) or not isinstance(d.get("sha256"), str):
        return None
    m = rx.match(d["url"])
    if not m or m.group("v") != version or not re.fullmatch(r"[0-9a-f]{64}", d["sha256"]):
        return None
    size = d.get("size")
    return {"url": d["url"], "sha256": d["sha256"], "size": size if isinstance(size, int) and 0 < size <= MAX_PACKAGE else None}


def clean(raw, mine, key=None):
    """The update file as this program trusts it, or None: a newer version, addresses only in this repository."""
    if not isinstance(raw, dict) or number(raw.get("version")) is None or number(mine) is None:
        return None
    if number(raw["version"]) <= number(mine):
        return None
    v = raw["version"]
    out = {"version": v, "notes": str(raw.get("notes") or "")[:200],
           "page": raw["page"] if isinstance(raw.get("page"), str) and PAGE.match(raw["page"]) else RELEASES,
           "windows": None, "packages": {}, "signed": signature_ok(raw, key)}
    w = _file(raw.get("windows"), DOWNLOAD, v)
    if w:
        out["windows"] = {"url": w["url"], "sha256": w["sha256"]}
    p = raw.get("packages") if out["signed"] else None      # a click installs only what the publisher signed
    for k, rx in PACKAGE.items():
        f = _file(p.get(k) if isinstance(p, dict) else None, rx, v)
        if f:
            out["packages"][k] = f
    return out


class Stop(Exception):
    """A reason the user can act on, in one sentence."""


def safe_extract(zpath, dest, limit=MAX_UNPACKED):
    """Unpacks the package's Dispatcher/ folder into dest (which must not exist). Refuses anything outside that
    folder, links, absolute or ".." paths, and archives that unpack larger than limit. Returns the file count."""
    with zipfile.ZipFile(zpath) as z:
        infos = z.infolist()
        if len(infos) > MAX_FILES:
            raise Stop("The package holds too many files.")
        total, plan = 0, []
        for i in infos:
            n = i.filename.replace("\\", "/")
            if not n.startswith(TOP) or n.startswith("/") or re.match(r"^[A-Za-z]:", n):
                raise Stop("The package is not a Dispatcher package.")
            rel = n[len(TOP):]
            parts = [x for x in rel.split("/") if x]
            if any(x in (".", "..") for x in parts) or (i.external_attr >> 16) & 0o170000 == stat.S_IFLNK:
                raise Stop("The package holds a file outside its folder.")
            if n.endswith("/") or not parts:
                continue
            total += i.file_size
            if total > limit:
                raise Stop("The package unpacks larger than any Dispatcher.")
            plan.append((i, parts))
        os.makedirs(dest)
        for i, parts in plan:
            to = os.path.join(dest, *parts)
            os.makedirs(os.path.dirname(to), exist_ok=True)
            with z.open(i) as src, open(to, "wb") as out:
                shutil.copyfileobj(src, out, 1 << 20)
            if (i.external_attr >> 16) & 0o111:        # install.sh and Dispatcher.pyw stay runnable on Linux
                os.chmod(to, 0o755)
        return len(plan)


def check_stage(stage, version, verify):
    """The unpacked package is whole and is the offered version. verify: selfcheck.verify."""
    v = verify(stage)
    if not v:
        raise Stop("The package has no list of its files.")
    bad = (v.get("missing") or []) + (v.get("changed") or [])
    if bad:
        raise Stop(f"The package is damaged ({bad[0]}" + (f" and {len(bad) - 1} more" if len(bad) > 1 else "") + ").")
    if v.get("version") != version:
        raise Stop(f"The package is version {v.get('version')}, not {version}.")
    if not os.path.isfile(os.path.join(stage, "updater.py")):
        raise Stop("The package cannot install itself (updater.py is missing).")


class Checker:
    def __init__(self, version, on_fn, log, opener=None, fetcher=None, key=None):
        self.version, self.on_fn, self.log, self.key = version, on_fn, log, key
        self.open = opener or (lambda url, limit: self._get(url, limit))
        self.fetch = fetcher or self._download
        self.found, self.next, self.lock = None, 0.0, threading.Lock()
        self.job = {"state": "idle", "done": 0, "size": 0, "error": ""}    # what the page shows while it runs

    @staticmethod
    def _get(url, limit):
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
            b = r.read(limit + 1)
        if len(b) > limit:
            raise ValueError("too large")
        return b

    def _download(self, url, path, limit, progress):
        """Streams url into path; returns its SHA-256. Never more than limit bytes."""
        h, n = hashlib.sha256(), 0
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r, open(path, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            if total > limit:
                raise ValueError("too large")
            while True:
                b = r.read(1 << 20)
                if not b:
                    break
                n += len(b)
                if n > limit:
                    raise ValueError("too large")
                h.update(b)
                f.write(b)
                progress(n, total)
        return h.hexdigest()

    def look(self, now=None, force=False):
        """At most once a day, and only when the switch is on. A failed look changes nothing and is not an error."""
        now = time.time() if now is None else now
        with self.lock:
            if not self.on_fn() or (now < self.next and not force):
                return self.found
            self.next = now + EVERY_S
        try:
            found = clean(json.loads(self.open(INFO_URL, MAX_INFO).decode("utf-8")), self.version, self.key)
        except Exception as e:                        # offline, no file yet, not JSON
            self.log(f"update check: nothing read ({type(e).__name__})")
            with self.lock:
                self.next = now + RETRY_S                 # offline or a hiccup: again in an hour, not tomorrow
            return self.found
        with self.lock:
            self.found = found
        if found:
            self.log(f"update check: version {found['version']} is available" + ("" if found["signed"] else " (not signed: release page only)"))
        return found

    def view(self):
        with self.lock:
            if not self.found:
                return None
            out = dict(self.found)
            out["oneClick"] = SYSTEM in out["packages"]
            out["job"] = dict(self.job)
            return out

    def _state(self, **kw):
        with self.lock:
            self.job.update(kw)

    def prepare(self, folder, verify, system=SYSTEM):
        """Downloads and checks this system's package and unpacks it into folder/stage.
        Returns the stage folder; raises Stop with the reason. Nothing outside folder is touched."""
        f = self.view()
        if not f:
            raise Stop("No newer version is known.")
        pkg = f["packages"].get(system)
        if not pkg:
            raise Stop("This version has no one-click update. Download it from the release page.")
        with self.lock:
            if self.job["state"] in ("download", "check", "unpack", "handover"):
                raise Stop("The update is already running.")
            self.job = {"state": "download", "done": 0, "size": pkg["size"] or 0, "error": ""}
        shutil.rmtree(folder, ignore_errors=True)       # nothing from an earlier try is reused
        os.makedirs(folder, exist_ok=True)
        need = 3 * (pkg["size"] or 60 * 1024 * 1024) + 50 * 1024 * 1024
        if shutil.disk_usage(folder).free < need:
            raise Stop(f"Not enough free disk space for the update ({need // (1024 * 1024)} MB needed).")
        zpath = os.path.join(folder, "package.zip")
        try:
            got = self.fetch(pkg["url"], zpath, MAX_PACKAGE, lambda n, t: self._state(done=n, size=t or pkg["size"] or 0))
        except Exception as e:
            raise Stop(f"The download did not work ({type(e).__name__}). Try again later.")
        self._state(state="check")
        if got != pkg["sha256"]:
            raise Stop("The downloaded file is not the released one (checksum differs). Nothing was changed.")
        self._state(state="unpack")
        stage = os.path.join(folder, "stage")
        try:
            safe_extract(zpath, stage)
        except zipfile.BadZipFile:
            raise Stop("The downloaded file is not a whole zip file.")
        os.remove(zpath)                                # only the unpacked copy stays until the hand-over
        check_stage(stage, f["version"], verify)
        self._state(state="handover")
        return stage

    def failed(self, why):
        self._state(state="failed", error=why)
