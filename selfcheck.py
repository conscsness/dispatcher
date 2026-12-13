"""Self-check and self-repair, without anyone's help (12 Dec 2026).

1. Damaged data files: a file that is not valid JSON any more (a crash while writing, a full disk, an editor) is
   never overwritten. It is kept as <name>.broken-<time>, and the newest good copy is used instead: for the logbook
   and the page data the newest of the timestamped copies in page_storage_history, else the defaults.
2. The program's own files: manifest.json (written when the package is built) holds the SHA-256 of every file the
   program needs. A file that is missing or changed is reported by the troubleshooter with its name.
3. Repairs that cannot do harm run by themselves (repair_loop in Dispatcher.pyw, switch "autoRepair"): the X-Plane
   folder when exactly one X-Plane 12 is found; the plugin when X-Plane is closed and the installed one is damaged or
   from another version, and on the first start. Every repair is logged and listed in the troubleshooter.
"""
import hashlib, json, os, threading, time

REPAIRS = []                       # what was repaired in this session: {"t", "what", "say"}
_LOCK = threading.Lock()


def note(what, say, log=None):
    with _LOCK:
        REPAIRS.append({"t": int(time.time()), "what": what, "say": say})
        del REPAIRS[:-50]
    if log:
        log(f"self-repair: {what}: {say}")


def _read(path):
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def keep_broken(path, log=None):
    """The broken file is moved aside, never deleted. Returns the new name or ""."""
    dst = path + ".broken-" + time.strftime("%Y%m%d-%H%M%S")
    try:
        os.replace(path, dst)
        return dst
    except OSError:
        return ""


def load_json(path, default, history=None, valid=lambda v: True, log=None):
    """The JSON in path. Missing: default. Damaged (or not valid(v)): the file is kept aside and the newest good copy
    from the folder history (names sorted, newest last) is used, else default. Never raises for a bad file."""
    try:
        v = _read(path)
        if valid(v):
            return v
        raise ValueError("not the expected content")
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as e:
        if isinstance(e, OSError) and (not os.path.exists(path) or os.path.isdir(path)):
            return default
        if isinstance(e, PermissionError):
            return default                              # unreadable is not damaged: nothing is moved
        aside = keep_broken(path, log)
        name = os.path.basename(path)
        if history and os.path.isdir(history):
            for n in sorted(os.listdir(history), reverse=True):
                try:
                    v = _read(os.path.join(history, n))
                except (OSError, ValueError):
                    continue
                if valid(v):
                    note(name, f"was damaged; restored from the copy {n}" + (f" (the damaged file is {os.path.basename(aside)})" if aside else ""), log)
                    return v
        note(name, "was damaged; started again from the defaults" + (f" (the damaged file is {os.path.basename(aside)})" if aside else ""), log)
        return default


# ── the program's own files ──────────────────────────────────────────────────
GENERIC_PRIVATE = r"[A-Za-z]:[\\\\/]+Users[\\\\/]+(?!Public)\w|/home/(?!user/)\w+/|Steam(?:)Library"


def private_pattern(root):
    """What must never ship: a user's own folders, plus the words in private_words.txt (one per line; that file
    stays on the builder's computer, see .gitignore). Returns a compiled bytes pattern."""
    import re
    words = []
    try:
        with open(os.path.join(root, "private_words.txt"), encoding="utf-8") as f:
            words = [re.escape(w.strip()) for w in f if w.strip() and not w.startswith("#")]
    except OSError:
        pass
    return re.compile("|".join([GENERIC_PRIVATE] + words).encode(), re.I)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def write_manifest(root, names, version):
    m = {"app": "Dispatcher", "version": version, "files": {n.replace(os.sep, "/"): sha256(os.path.join(root, n)) for n in sorted(names)}}
    with open(os.path.join(root, "manifest.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(m, f, indent=1)
    return m


def verify(root):
    """None without manifest.json (a working copy), else {"version", "missing": [...], "changed": [...]}."""
    try:
        m = _read(os.path.join(root, "manifest.json"))
        files = m["files"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    missing, changed = [], []
    for n, want in sorted(files.items()):
        p = os.path.join(root, *n.split("/"))
        if not os.path.isfile(p):
            missing.append(n)
        elif sha256(p) != want:
            changed.append(n)
    return {"version": m.get("version"), "missing": missing, "changed": changed}
