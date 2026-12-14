"""Putting the new program in place (updater.py), on Linux: the folder is only ever whole, old or new; nothing is
left behind; the old one comes back on any failure; a running Dispatcher is never touched.
Run:  python tests/t_updater.py"""
import hashlib, json, os, shutil, subprocess, sys, tempfile, time
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE); sys.path.insert(0, ROOT)
import updater  # noqa: E402
passes, fails = [], []
def check(name, got, want=True):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + name + f": {got!r}"[:200] + ("" if ok else f"  (want {want!r})"))
    (passes if ok else fails).append(name)


def program(d, version, extra=None, user=None):
    """A Dispatcher folder with its manifest; the files say which version they are."""
    files = {"Dispatcher.pyw": f"VERSION = '{version}'\n".encode(), "index.html": version.encode(), os.path.join("globe", "a.jpg"): b"j" * 100}
    files.update(extra or {})
    for n, b in files.items():
        os.makedirs(os.path.dirname(os.path.join(d, n)), exist_ok=True)
        with open(os.path.join(d, n), "wb") as f:
            f.write(b)
    m = {"app": "Dispatcher", "version": version, "files": {n.replace(os.sep, "/"): hashlib.sha256(b).hexdigest() for n, b in files.items()}}
    with open(os.path.join(d, "manifest.json"), "w") as f:
        json.dump(m, f)
    for n, b in (user or {}).items():                 # what the user put there himself: on no list
        os.makedirs(os.path.dirname(os.path.join(d, n)), exist_ok=True)
        with open(os.path.join(d, n), "wb") as f:
            f.write(b)
    for n in ("selfcheck.py", "updater.py"):          # the stage runs its own copies
        shutil.copyfile(os.path.join(ROOT, n), os.path.join(d, n))
    return d


def ver(d):
    return open(os.path.join(d, "index.html")).read()


def dead_pid():
    p = subprocess.Popen([sys.executable, "-c", "pass"]); p.wait()
    return p.pid


def run_apply(stage, target, data, pid, launch=False):
    """updater.py from the stage, as Dispatcher starts it (a new process); launch is checked separately."""
    code = ("import sys; sys.argv=['updater.py']; sys.path.insert(0, %r); import updater; "
            "sys.exit(updater.apply(%r, %r, %d, '1.0.0', '1.1.0', launch=%r))") % (stage, target, data, pid, launch)
    return subprocess.run([sys.executable, "-B", "-c", code], cwd=stage, timeout=120).returncode


def result(data):
    with open(os.path.join(data, "update-result.json")) as f:
        return json.load(f)


TMP = tempfile.mkdtemp(prefix="dsp_updr_")
target = program(os.path.join(TMP, "apps", "Dispatcher"), "1.0.0", {"old_only.py": b"gone", "old_asset.dat": b"old program file"},
                 {"pilot.local.json": b'{"first":"me"}', "my notes.txt": b"mine", os.path.join("my liveries", "a.png"): b"png", "my_script.py": b"# mine"})
stage = program(os.path.join(TMP, "data", "update", "stage"), "1.1.0")
data = os.path.join(TMP, "data")

# ── 1. the normal case ──
rc = run_apply(stage, target, data, dead_pid())
check("1 done: the folder holds the new version", (rc, ver(target)), (0, "1.1.0"))
check("1 files only the old version had are gone, a module and a data file (no mix of versions)", (os.path.exists(os.path.join(target, "old_only.py")), os.path.exists(os.path.join(target, "old_asset.dat"))), (False, False))
check("1 the user's own file in the folder went along", open(os.path.join(target, "pilot.local.json")).read(), '{"first":"me"}')
check("1 a script of the user's own in the program folder is kept too", os.path.exists(os.path.join(target, "my_script.py")), True)
check("1 files and folders the user put into the program folder are still there", (open(os.path.join(target, "my notes.txt")).read(), os.path.isfile(os.path.join(target, "my liveries", "a.png"))), ("mine", True))
check("1 nothing left beside it (no .update-old, no .update-new)", sorted(os.listdir(os.path.dirname(target))), ["Dispatcher"])
check("1 the result for the next start", (result(data)["ok"], result(data)["to"]), (True, "1.1.0"))
log = open(os.path.join(data, "dispatcher.log")).read()
check("1 the log says what happened", "version 1.1.0 is in place" in log, True)

# ── 2. a running Dispatcher is never touched ──
os.remove(os.path.join(data, "update-result.json"))
target2 = program(os.path.join(TMP, "apps2", "Dispatcher"), "1.0.0")
busy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
updater.WAIT_S = 2
code = ("import sys; sys.path.insert(0, %r); import updater; updater.WAIT_S = 2; "
        "sys.exit(updater.apply(%r, %r, %d, '1.0.0', '1.1.0', launch=False))") % (stage, target2, data, busy.pid)
rc = subprocess.run([sys.executable, "-B", "-c", code], cwd=stage, timeout=60).returncode
busy.kill(); busy.wait()
check("2 still open after the wait: nothing changed, it says so", (rc, ver(target2), result(data)["ok"], "did not close" in result(data)["why"]), (1, "1.0.0", False, True))

# ── 3. failures bring the old one back ──
os.remove(os.path.join(data, "update-result.json"))
broken = program(os.path.join(TMP, "broken", "stage"), "1.1.0")
with open(os.path.join(broken, "index.html"), "w") as f:
    f.write("changed after the manifest")
target3 = program(os.path.join(TMP, "apps3", "Dispatcher"), "1.0.0")
rc = run_apply(broken, target3, data, dead_pid())
check("3 a damaged copy: the old program stays, whole", (rc, ver(target3), sorted(os.listdir(os.path.dirname(target3)))), (1, "1.0.0", ["Dispatcher"]))
check("3 and it says why", "not whole" in result(data)["why"], True)
notours = os.path.join(TMP, "home")
os.makedirs(notours)
open(os.path.join(notours, "letter.txt"), "w").write("mine")
rc = run_apply(stage, notours, data, dead_pid())
check("3 a folder that is not Dispatcher is never replaced", (rc, os.listdir(notours)), (1, ["letter.txt"]))
target4 = program(os.path.join(TMP, "apps4", "Dispatcher"), "1.0.0")
os.makedirs(target4 + ".update-old"); program(target4 + ".update-old", "0.9.0")
rc = run_apply(stage, target4, data, dead_pid())
check("3 left over from an interrupted update: cleared, then updated", (rc, ver(target4), sorted(os.listdir(os.path.dirname(target4)))), (0, "1.1.0", ["Dispatcher"]))
target5 = program(os.path.join(TMP, "apps5", "Dispatcher"), "1.0.0")
os.makedirs(target5 + ".update-new"); open(os.path.join(target5 + ".update-new", "x.txt"), "w").write("someone's")
rc = run_apply(stage, target5, data, dead_pid())
check("3 a foreign folder in the way: not deleted, nothing changed", (rc, ver(target5), os.listdir(target5 + ".update-new")), (1, "1.0.0", ["x.txt"]))

# ── 4. the rename itself fails: the old one is put back ──
target6 = program(os.path.join(TMP, "apps6", "Dispatcher"), "1.0.0")
real = os.rename
calls = []
def flaky(a, b):
    calls.append(b)
    if b == target6 and a.endswith(".update-new"):   # only the step that puts the new one in place
        raise OSError(16, "Device or resource busy")
    return real(a, b)
os.rename = flaky
sys.path.insert(0, stage)
try:
    updater.swap(stage, target6)
    check("4 rename fails: Stop", "no error", "Stop")
except updater.Stop as e:
    check("4 rename fails: the old program is back, whole", (ver(target6), "kept" in str(e), sorted(os.listdir(os.path.dirname(target6)))), ("1.0.0", True, ["Dispatcher"]))
finally:
    os.rename = real

# ── 5. it starts Dispatcher again from the new folder ──
target7 = program(os.path.join(TMP, "apps7", "Dispatcher"), "1.0.0")
mark = os.path.join(TMP, "started.txt")
stage7 = program(os.path.join(TMP, "stage7"), "1.1.0", {"Dispatcher.pyw": f"import sys; open({mark!r}, 'w').write(' '.join(sys.argv[1:]))\n".encode()})
rc = run_apply(stage7, target7, data, dead_pid(), launch=True)
end = time.time() + 10
while not os.path.exists(mark) and time.time() < end:
    time.sleep(0.1)
check("5 the new Dispatcher was started, told it was updated", (rc, open(mark).read() if os.path.exists(mark) else None), (0, "--updated"))

print(f"{len(passes)} passed, {len(fails)} failed"); print("ALL PASS" if not fails else "FAILURES")
shutil.rmtree(TMP, ignore_errors=True); sys.exit(1 if fails else 0)
