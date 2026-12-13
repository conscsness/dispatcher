"""The update check (update.py): what it trusts, what it refuses. No network. Run:  python tests/t_update.py"""
import hashlib, json, os, shutil, sys, tempfile
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.dirname(HERE))
import update  # noqa: E402
passes, fails = [], []
def check(name, got, want=True):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + name + f": {got!r}"[:200] + ("" if ok else f"  (want {want!r})"))
    (passes if ok else fails).append(name)
R = "https://github.com/" + update.REPO
setup = b"MZ" + b"x" * 5000
good = {"version": "3.2.0", "notes": "Fixes", "page": R + "/releases/tag/v3.2.0",
        "windows": {"url": R + "/releases/download/v3.2.0/Dispatcher-3.2.0-Setup.exe", "sha256": hashlib.sha256(setup).hexdigest()}}
check("newer: offered", update.clean(good, "3.1.0")["version"], "3.2.0")
check("3.10 is newer than 3.9", update.clean(dict(good, version="3.10.0"), "3.9.0") is not None)
check("same or older: nothing", (update.clean(good, "3.2.0"), update.clean(good, "4.0.0")), (None, None))
check("not a version, not a dict: nothing", (update.clean(dict(good, version="latest"), "3.1.0"), update.clean([1], "3.1.0")), (None, None))
bad = dict(good, windows={"url": "https://evil.example/Dispatcher-3.2.0-Setup.exe", "sha256": good["windows"]["sha256"]}, page="https://evil.example/")
c = update.clean(bad, "3.1.0")
check("an installer or page anywhere else is dropped", (c["windows"], c["page"]), (None, update.RELEASES))
check("another repository on github is dropped too", update.clean(dict(good, windows=dict(good["windows"], url="https://github.com/other/dispatcher/releases/download/v3.2.0/Dispatcher-3.2.0-Setup.exe")), "3.1.0")["windows"], None)
calls, served, on = [], {"info": json.dumps(good).encode(), "setup": setup}, [True]
def opener(url, limit):
    calls.append(url)
    return served["info"] if url == update.INFO_URL else served["setup"]
ck = update.Checker("3.1.0", lambda: on[0], lambda m: None, opener)
on[0] = False; check("switched off: the network is not asked", (ck.look(1e9), calls), (None, []))
on[0] = True; check("found", ck.look(1e9)["version"], "3.2.0")
check("asked once a day at most", (ck.look(1e9 + 3600)["version"], len(calls)), ("3.2.0", 1))
TMP = tempfile.mkdtemp(prefix="dsp_upd_")
p, why = ck.fetch_setup(TMP)
check("the installer is downloaded and checked", (os.path.basename(p or ""), why, open(p, "rb").read() == setup), ("Dispatcher-3.2.0-Setup.exe", "", True))
served["setup"] = setup + b"!"; os.remove(p)
p, why = ck.fetch_setup(TMP)
check("a changed file is refused and not kept", (p, "checksum" in why, os.listdir(TMP)), (None, True, []))
served["info"] = b"<html>404"
check("an unreadable answer keeps what was known", ck.look(1e9 + 2 * 86400)["version"], "3.2.0")
print(f"{len(passes)} passed, {len(fails)} failed"); print("ALL PASS" if not fails else "FAILURES")
shutil.rmtree(TMP, ignore_errors=True); sys.exit(1 if fails else 0)
