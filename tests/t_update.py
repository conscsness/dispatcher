"""The update check and download (update.py): what it trusts, what it refuses, what it leaves behind. No network.
Run:  python tests/t_update.py"""
import hashlib, io, json, os, shutil, stat, sys, tempfile, zipfile
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.dirname(HERE))
import update, selfcheck, ed25519  # noqa: E402


def keypair(seed):
    """A signing key for the tests (RFC 8032 signing; the program itself can only verify)."""
    h = hashlib.sha512(seed).digest()
    a = int.from_bytes(h[:32], "little") & ((1 << 254) - 8) | (1 << 254)
    def enc(p):
        zi = pow(p[2], ed25519.P - 2, ed25519.P); x, y = p[0] * zi % ed25519.P, p[1] * zi % ed25519.P
        return (y | ((x & 1) << 255)).to_bytes(32, "little")
    A = enc(ed25519._mul(a, ed25519.BASE))
    def sign(msg):
        r = int.from_bytes(hashlib.sha512(h[32:] + msg).digest(), "little") % ed25519.L
        R = enc(ed25519._mul(r, ed25519.BASE))
        k = int.from_bytes(hashlib.sha512(R + A + msg).digest(), "little") % ed25519.L
        return R + ((r + k * a) % ed25519.L).to_bytes(32, "little")
    return A, sign


KEY, SIGN = keypair(b"t" * 32)
def signed(d):
    d = {k: v for k, v in d.items() if k != "sig"}
    return dict(d, sig=SIGN(update.signed_bytes(d)).hex())
passes, fails = [], []
def check(name, got, want=True):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + name + f": {got!r}"[:200] + ("" if ok else f"  (want {want!r})"))
    (passes if ok else fails).append(name)
R = "https://github.com/" + update.REPO
D = R + "/releases/download/v1.1.0/Dispatcher-1.1.0-"


def package(version="1.1.0", extra=None, bad_manifest=False, updater=True):
    """A small package zip as build_release.py makes it: Dispatcher/<files> with manifest.json."""
    files = {"Dispatcher.pyw": b"print('new')\n", "index.html": b"<title>Dispatcher</title>", "install.sh": b"#!/bin/sh\n"}
    if updater:
        files["updater.py"] = b"# updater\n"
    m = {"app": "Dispatcher", "version": version, "files": {n: hashlib.sha256(b).hexdigest() for n, b in files.items()}}
    if bad_manifest:
        m["files"]["index.html"] = "0" * 64
    files["manifest.json"] = json.dumps(m).encode()
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w") as z:
        for n, b in files.items():
            i = zipfile.ZipInfo("Dispatcher/" + n)
            i.external_attr = (0o100755 if n in ("install.sh", "Dispatcher.pyw") else 0o100644) << 16
            z.writestr(i, b)
        for n, b in (extra or {}).items():
            if isinstance(b, tuple):
                i = zipfile.ZipInfo(n); i.external_attr = b[1] << 16; z.writestr(i, b[0])
            else:
                z.writestr(n, b)
    return bio.getvalue()


ZIP = package()
SUM = hashlib.sha256(ZIP).hexdigest()
good = {"version": "1.1.0", "notes": "Fixes", "page": R + "/releases/tag/v1.1.0",
        "windows": {"url": D + "Setup.exe", "sha256": "a" * 64},
        "packages": {"windows": {"url": D + "Windows.zip", "sha256": SUM, "size": len(ZIP)},
                     "linux": {"url": D + "Linux.zip", "sha256": SUM, "size": len(ZIP)}}}

# ── 1. what is trusted ──
c = update.clean(signed(good), "1.0.0", KEY)
check("1 newer: offered, with both packages and the installer for 1.0.0", (c["version"], sorted(c["packages"]), c["windows"]["url"]), ("1.1.0", ["linux", "windows"], D + "Setup.exe"))
check("1 3.10 is newer than 3.9", update.clean(signed(dict(good, version="1.10.0")), "1.9.0", KEY) is not None)
check("1 same or older: nothing", (update.clean(signed(good), "1.1.0", KEY), update.clean(signed(good), "4.0.0", KEY)), (None, None))
check("1 not a version, not a dict: nothing", (update.clean(signed(dict(good, version="latest")), "1.0.0", KEY), update.clean([1], "1.0.0")), (None, None))
bad = dict(good, packages={"linux": {"url": "https://evil.example/Dispatcher-1.1.0-Linux.zip", "sha256": SUM}}, page="https://evil.example/")
c = update.clean(signed(bad), "1.0.0", KEY)
check("1 a package or page anywhere else is dropped", (c["packages"], c["page"]), ({}, update.RELEASES))
other = {"linux": {"url": "https://github.com/other/dispatcher/releases/download/v1.1.0/Dispatcher-1.1.0-Linux.zip", "sha256": SUM}}
check("1 another repository on github is dropped too", update.clean(signed(dict(good, packages=other)), "1.0.0", KEY)["packages"], {})
older = {"linux": {"url": R + "/releases/download/v1.0.0/Dispatcher-1.0.0-Linux.zip", "sha256": SUM}}
check("1 a package of another version than offered is dropped", update.clean(signed(dict(good, packages=older)), "1.0.0", KEY)["packages"], {})
check("1 a checksum that is not 64 hex digits is dropped", update.clean(signed(dict(good, packages={"linux": dict(good["packages"]["linux"], sha256="ABC")})), "1.0.0", KEY)["packages"], {})
check("1 a Linux zip is never taken for Windows", update.clean(signed(dict(good, packages={"windows": good["packages"]["linux"]})), "1.0.0", KEY)["packages"], {})

# ── 1b. the signature ──
check("1b signed by the publisher: one click is offered", sorted(update.clean(signed(good), "1.0.0", KEY)["packages"]), ["linux", "windows"])
c = update.clean(good, "1.0.0", KEY)
check("1b not signed: still announced, but the release page only", (c["version"], c["packages"], c["signed"]), ("1.1.0", {}, False))
t = json.loads(json.dumps(signed(good))); t["packages"]["linux"]["sha256"] = "b" * 64
check("1b changed after signing (another checksum): no click", update.clean(t, "1.0.0", KEY)["packages"], {})
t = signed(good); t["version"] = "1.2.0"
check("1b a signed file replayed under another version: no click", update.clean(t, "1.0.0", KEY)["packages"], {})
KEY2, SIGN2 = keypair(b"x" * 32)
t = dict(good); t["sig"] = SIGN2(update.signed_bytes(good)).hex()
check("1b signed with someone else's key: no click", update.clean(t, "1.0.0", KEY)["packages"], {})
check("1b the real public key does not accept the test key", update.clean(signed(good), "1.0.0")["packages"], {})
check("1b a signature that is not 128 hex digits", update.clean(dict(good, sig="zz"), "1.0.0", KEY)["packages"], {})

# ── 2. the check ──
calls, on = [], [True]
info = [json.dumps(signed(good)).encode()]
def opener(url, limit):
    calls.append(url)
    return info[0]
served = {"zip": ZIP}
def fetcher(url, path, limit, progress):
    calls.append(url)
    with open(path, "wb") as f:
        f.write(served["zip"])
    progress(len(served["zip"]), len(served["zip"]))
    return hashlib.sha256(served["zip"]).hexdigest()
ck = update.Checker("1.0.0", lambda: on[0], lambda m: None, opener, fetcher, KEY)
on[0] = False; check("2 switched off: the network is not asked", (ck.look(1e9), calls), (None, []))
on[0] = True; check("2 found", ck.look(1e9)["version"], "1.1.0")
check("2 asked once a day at most", (ck.look(1e9 + 3600)["version"], len(calls)), ("1.1.0", 1))
v = ck.view()
check("2 the page learns: one click possible, nothing running", (v["oneClick"], v["job"]["state"]), (True, "idle"))
info[0] = b"<html>404"
n0 = len(calls)
check("2 an unreadable answer keeps what was known", ck.look(1e9 + 2 * 86400)["version"], "1.1.0")
ck.look(1e9 + 2 * 86400 + 600); a = len(calls) - n0
ck.look(1e9 + 2 * 86400 + 3700); b = len(calls) - n0
check("2 after a failed look: not again within the hour, again after it (not a day later)", (a, b), (1, 2))

# ── 3. download, check, unpack ──
TMP = tempfile.mkdtemp(prefix="dsp_upd_")
F = os.path.join(TMP, "update")
stage = ck.prepare(F, selfcheck.verify, "linux")
check("3 unpacked and checked: the stage holds the new program", (os.path.basename(stage), sorted(os.listdir(stage))),
      ("stage", ["Dispatcher.pyw", "index.html", "install.sh", "manifest.json", "updater.py"]))
check("3 the downloaded zip is gone once unpacked (no pile of downloads)", sorted(os.listdir(F)), ["stage"])
check("3 install.sh and Dispatcher.pyw stay runnable", bool(os.stat(os.path.join(stage, "install.sh")).st_mode & stat.S_IXUSR), True)
check("3 the job says: handed over", ck.view()["job"]["state"], "handover")

def refused(name, zipbytes, words, sha=None):
    served["zip"] = zipbytes
    g = dict(good, packages={"linux": {"url": D + "Linux.zip", "sha256": sha or hashlib.sha256(zipbytes).hexdigest(), "size": len(zipbytes)}})
    k = update.Checker("1.0.0", lambda: True, lambda m: None, lambda u, l: json.dumps(signed(g)).encode(), fetcher, KEY)
    k.look(1e9)
    try:
        k.prepare(F, selfcheck.verify, "linux")
        check(name, "accepted", words)
    except update.Stop as e:
        k.failed(str(e))
        check(name, words in str(e), True)
    return k

refused("3 a changed download is refused before anything is unpacked", ZIP + b"!", "checksum", sha=SUM)
refused("3 a file outside the folder (..) is refused", package(extra={"Dispatcher/../../evil.sh": b"x"}), "outside")
refused("3 a file at the top, not in Dispatcher/, is refused", package(extra={"evil.sh": b"x"}), "not a Dispatcher package")
refused("3 a link is refused", package(extra={"Dispatcher/link": (b"/etc/passwd", 0o120777)}), "outside")
refused("3 a file that differs from the manifest is refused", package(bad_manifest=True), "damaged")
refused("3 a package of another version is refused", package(version="1.0.9"), "version")
refused("3 a package that cannot install itself is refused", package(updater=False), "updater")
served["zip"] = b"not a zip"
k = refused("3 not a zip at all", b"not a zip", "zip file")
check("3 nothing escaped the update folder", sorted(os.listdir(TMP)), ["update"])
check("3 a failed run says why and can be started again", (k.view()["job"]["state"], bool(k.view()["job"]["error"])), ("failed", True))
k2 = update.Checker("1.0.0", lambda: True, lambda m: None, lambda u, l: json.dumps(signed(good)).encode(), fetcher, KEY); k2.look(1e9)
served["zip"] = ZIP; k2._state(state="download")
try:
    k2.prepare(F, selfcheck.verify, "linux"); check("3 a second click while it runs starts nothing", "started", "refused")
except update.Stop as e:
    check("3 a second click while it runs starts nothing", "already running" in str(e), True)

# ── 4. Windows has its own package ──
served["zip"] = ZIP
g = dict(good, packages={"linux": good["packages"]["linux"]})
k = update.Checker("1.0.0", lambda: True, lambda m: None, lambda u, l: json.dumps(signed(g)).encode(), fetcher, KEY); k.look(1e9)
try:
    k.prepare(F, selfcheck.verify, "windows"); check("4 no Windows package: no one-click update", "accepted", "no")
except update.Stop as e:
    check("4 no Windows package: no one-click update, the release page instead", "release page" in str(e), True)

print(f"{len(passes)} passed, {len(fails)} failed"); print("ALL PASS" if not fails else "FAILURES")
shutil.rmtree(TMP, ignore_errors=True); sys.exit(1 if fails else 0)
