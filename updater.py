"""Puts a new Dispatcher in place of the running one. Started by the old Dispatcher (update.py) from the unpacked
new package, with the new package's own Python on Windows:

  updater.py apply <program folder> <data folder> <process id> <old version> <new version>

1. waits until the old Dispatcher has closed (at most 90 s; it never touches a running program)
2. Windows, installed with the installer: setup.py install from the new package (it copies to a new folder,
   swaps the two folders in one step, brings the old one back on any failure, removes it after, keeps the
   shortcuts the user had and updates the Settings > Apps entry)
   otherwise (Linux, or an unpacked Windows copy): the same swap here: copy beside the program, check every
   file, rename, rename, remove the old copy. The program folder is only ever whole: old or new.
3. starts Dispatcher again (the old one when anything failed) and leaves the result in update-result.json
   beside the data, which Dispatcher reads and shows once.

Python standard library only; runs with Python 3.9 or later.
"""
import json, os, shutil, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
WIN = sys.platform == "win32"
KEEP = ("pilot.local.json",)                           # the user's own files in the program folder go along
WAIT_S = 90


class Stop(Exception):
    pass


def log(data, text):
    try:
        os.makedirs(data, exist_ok=True)
        with open(os.path.join(data, "dispatcher.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + "update: " + text + "\n")
    except OSError:
        pass


def alive(pid):
    if pid <= 0:
        return False
    if WIN:
        import ctypes, ctypes.wintypes as wt
        k = ctypes.WinDLL("kernel32")
        k.OpenProcess.restype, k.OpenProcess.argtypes = wt.HANDLE, [wt.DWORD, wt.BOOL, wt.DWORD]
        k.WaitForSingleObject.restype, k.WaitForSingleObject.argtypes = wt.DWORD, [wt.HANDLE, wt.DWORD]
        k.CloseHandle.argtypes = [wt.HANDLE]
        h = k.OpenProcess(0x00100000, False, pid)      # SYNCHRONIZE
        if not h:
            return False
        try:
            return k.WaitForSingleObject(h, 0) == 0x102   # WAIT_TIMEOUT: still running
        finally:
            k.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:                                               # a zombie has finished
        with open(f"/proc/{pid}/stat", encoding="utf-8") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return True


def instance_open(data):
    """Another Dispatcher holds the one-instance lock (it was started meanwhile)."""
    if WIN:
        import setup
        return setup.running()
    import fcntl
    p = os.path.join(data, "dispatcher.lock")
    if not os.path.exists(p):
        return False
    with open(p, "a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(f, fcntl.LOCK_UN)
    return False


def wait_closed(pid, data, wait_s=None):
    end = time.time() + (WAIT_S if wait_s is None else wait_s)
    while time.time() < end:
        if not alive(pid) and not instance_open(data):
            time.sleep(0.5)                            # its files are closed by now
            return
        time.sleep(0.25)
    raise Stop("Dispatcher did not close. Nothing was changed.")


def ours(d):
    return os.path.isfile(os.path.join(d, "Dispatcher.pyw"))


def remove_tree(d, tries=20):
    for _ in range(tries):
        if not os.path.exists(d):
            return True
        shutil.rmtree(d, ignore_errors=True)
        if not os.path.exists(d):
            return True
        time.sleep(0.5)
    return not os.path.exists(d)


def copy_tree(src, dst):
    for root, dirs, files in os.walk(src):
        dirs[:] = [x for x in dirs if x != "__pycache__"]
        to = os.path.join(dst, os.path.relpath(root, src))
        os.makedirs(to, exist_ok=True)
        for f in files:
            shutil.copyfile(os.path.join(root, f), os.path.join(to, f))
            if not WIN:
                shutil.copymode(os.path.join(root, f), os.path.join(to, f))


def rename(a, b, tries=10):
    """os.rename, tried again for a few seconds: a virus scanner may hold a new file briefly."""
    for i in range(tries):
        try:
            return os.rename(a, b)
        except OSError:
            if i == tries - 1:
                raise
            time.sleep(0.5)


def swap(stage, target):
    """target becomes a copy of stage; on any failure target is the old program again."""
    import selfcheck
    target = os.path.abspath(target)
    if not ours(target) or os.path.dirname(target) == target:
        raise Stop(f"{target} is not a Dispatcher folder. Nothing was changed.")
    new, old = target + ".update-new", target + ".update-old"
    for d in (new, old):                               # left over from an interrupted update
        if os.path.exists(d) and (ours(d) or not os.listdir(d)):
            remove_tree(d)
        if os.path.exists(d):
            raise Stop(f"{d} is in the way. Move it, then update again.")
    try:
        copy_tree(stage, new)
        try:                                           # what the old version itself brought: never carried into the new one
            with open(os.path.join(target, "manifest.json"), encoding="utf-8") as f:
                was = {str(x).split("/")[0] for x in json.load(f).get("files", {})}
        except (OSError, ValueError, AttributeError):
            was = set()
        for n in os.listdir(target):                   # the user's own files in the program folder go along, whatever they are
            a, b = os.path.join(target, n), os.path.join(new, n)
            if os.path.lexists(b) or n in was or n == "__pycache__" or n.lower().endswith(".pyc"):
                continue                               # the program's own (old modules included): only the new ones stay
            if os.path.isdir(a) and not os.path.islink(a):
                shutil.copytree(a, b, symlinks=True)
            else:
                shutil.copy2(a, b, follow_symlinks=False)
        v = selfcheck.verify(new) or {}
        bad = (v.get("missing") or []) + (v.get("changed") or []) if v else ["manifest.json"]
        if bad:
            raise Stop(f"The copy is not whole ({bad[0]}). Nothing was changed.")
    except Stop:
        remove_tree(new)
        raise
    except OSError as e:
        remove_tree(new)
        raise Stop(f"The new version could not be copied ({e.strerror or e}). Nothing was changed.")
    try:
        rename(target, old)
    except OSError as e:
        remove_tree(new)
        raise Stop(f"The program folder is in use ({e.strerror or e}). Nothing was changed.")
    try:
        rename(new, target)
    except OSError as e:
        if not os.path.exists(target):
            rename(old, target)                        # never left without a program
        remove_tree(new)
        raise Stop(f"The new version could not be put in place ({e.strerror or e}). The old one was kept.")
    if not remove_tree(old):
        log_note.append(f"the old copy could not be removed yet: {old}")


log_note = []


def windows_installed(target):
    if not WIN:
        return False
    import setup
    return os.path.isfile(os.path.join(target, setup.MARK)) and \
        os.path.normcase(os.path.abspath(target)) == os.path.normcase(setup.target())


def put_in_place(target):
    if windows_installed(target):
        import setup                                   # the new package's setup.py: HERE is this stage
        places = tuple(n for n in setup.PLACES if os.path.isfile(setup.links((n,))[0]))
        try:
            setup.install(places)
        except setup.Stop as e:
            raise Stop(str(e))
    else:
        swap(HERE, target)


def start(target):
    """Dispatcher from target, detached; "--updated" lets it reuse a browser window that is still open."""
    script = os.path.join(target, "Dispatcher.pyw")
    if WIN:
        exe = os.path.join(target, "Dispatcher.exe")
        if not os.path.isfile(exe):
            exe = os.path.join(target, "runtime", "pythonw.exe")
        subprocess.Popen([exe, script, "--updated"], cwd=target, close_fds=True,
                         creationflags=0x00000008 | 0x00000200)   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        env = {k: v for k, v in os.environ.items() if k not in ("LD_PRELOAD", "LD_LIBRARY_PATH")}
        subprocess.Popen([sys.executable, script, "--updated"], cwd=target, env=env, start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def write_result(data, ok, old, new, why=""):
    p = os.path.join(data, "update-result.json")
    try:
        with open(p + ".tmp", "w", encoding="utf-8") as f:
            json.dump({"ok": ok, "from": old, "to": new, "why": why, "at": time.time()}, f)
        os.replace(p + ".tmp", p)
    except OSError:
        pass


def apply(target, data, pid, old, new, launch=True):
    log(data, f"{old} -> {new}: waiting for Dispatcher to close")
    try:
        wait_closed(pid, data)
    except Stop as e:                                  # it is still open: it keeps running as it was
        log(data, str(e))
        write_result(data, False, old, new, str(e))
        return 1
    ok, why = True, ""
    try:
        put_in_place(target)
        log(data, f"version {new} is in place" + ("; " + "; ".join(log_note) if log_note else ""))
    except Exception as e:                             # every failure ends in one sentence; the old program stays
        ok, why = False, str(e) if isinstance(e, Stop) else f"{type(e).__name__}: {e}"
        log(data, "not updated: " + why)
    write_result(data, ok, old, new, why)
    if launch:
        try:
            start(target)
        except OSError as e:
            log(data, f"Dispatcher not started again: {e}")
    return 0 if ok else 1


def main(argv):
    if len(argv) != 6 or argv[0] != "apply":
        print(__doc__)
        return 2
    return apply(os.path.abspath(argv[1]), os.path.abspath(argv[2]), int(argv[3]), argv[4], argv[5])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
