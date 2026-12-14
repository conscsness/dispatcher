"""What differs between Windows and Linux, in one place (10 Dec 2026).

Windows: exactly what Dispatcher did before (DPAPI, Toolhelp process list, %LOCALAPPDATA%).
Linux:   ~/.local/share/Dispatcher for the data, /proc for the process list, the desktop's keyring
         (secret-tool) for the Hoppie code, else a file only this user can read.
Python standard library only. Nothing here runs on import except choosing the platform.
"""
import base64, os, shutil, subprocess, sys

WIN = sys.platform == "win32"
XP_EXE = "X-Plane.exe" if WIN else "X-Plane-x86_64"


def data_dir(here, win=WIN, env=os.environ):
    """Where Dispatcher keeps its data. The plugin looks in the same place (plugin.ini)."""
    if win:
        return os.path.join(env.get("LOCALAPPDATA", here), "Dispatcher")
    base = env.get("XDG_DATA_HOME") or ""
    if not base.startswith("/"):                       # the XDG rule: a relative path is ignored
        base = os.path.join(env.get("HOME") or here, ".local", "share")
    return os.path.join(base, "Dispatcher")


def install_list(win=WIN, env=os.environ):
    """X-Plane's own list of its folders (developer.x-plane.com: %LOCALAPPDATA% / ~/.x-plane)."""
    return os.path.join(env.get("LOCALAPPDATA") or "", "x-plane_install_12.txt") if win \
        else os.path.join(env.get("HOME") or "", ".x-plane", "x-plane_install_12.txt")


def documents(win=WIN, env=os.environ):
    """The user's Documents folder (Windows: also when it was moved, for example into OneDrive)."""
    home = env.get("USERPROFILE" if win else "HOME") or os.path.expanduser("~")
    if win and WIN:
        try:
            import ctypes, uuid
            guid = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID("FDD39AD0-238F-46AF-ADB4-6C85480369C7").bytes_le)
            p = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(guid, 0, None, ctypes.byref(p)) == 0 and p.value:
                out = p.value
                ctypes.windll.ole32.CoTaskMemFree(p)
                return out
        except (OSError, AttributeError, ValueError):
            pass
    d = os.path.join(home, "Documents")
    return d if win or os.path.isdir(d) else home


def alert(title, text):
    """Tell the user something when there is no window yet. Started without a console, print() would be lost."""
    if WIN:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x30 | 0x10000)      # warning sign, in front
        return
    for cmd in (["zenity", "--warning", "--title", title, "--text", text], ["kdialog", "--title", title, "--sorry", text],
                ["notify-send", title, text]):
        if shutil.which(cmd[0]):
            try:
                subprocess.run(cmd, timeout=600)
                return
            except (OSError, subprocess.SubprocessError):
                pass
    print(title + ": " + text, file=sys.stderr)


def port_owner(port):
    """Name of the program that listens on 127.0.0.1:port, or "" (Windows only)."""
    if not WIN:
        return ""
    try:
        import ctypes, ctypes.wintypes as wt
        out = subprocess.run(["netstat", "-ano", "-p", "tcp"], capture_output=True, text=True, errors="replace",
                             timeout=15, creationflags=0x08000000).stdout
        pid = next((int(w[4]) for w in (x.split() for x in out.splitlines())
                    if len(w) == 5 and w[1].endswith(":%d" % port) and w[2].endswith(":0") and w[4].isdigit()), 0)
        if not pid:
            return ""
        k = ctypes.WinDLL("kernel32")
        k.OpenProcess.restype = wt.HANDLE
        k.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
        k.CloseHandle.argtypes = [wt.HANDLE]
        h = k.OpenProcess(0x1000, False, pid)                       # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ""
        buf, n = ctypes.create_unicode_buffer(1024), wt.DWORD(1024)
        ok = k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n))
        k.CloseHandle(h)
        return os.path.basename(buf.value) if ok else ""
    except (OSError, ValueError, subprocess.SubprocessError):
        return ""


# ── processes ────────────────────────────────────────────────────────────────
def proc_running_linux(name, proc="/proc"):
    """comm holds at most 15 characters, so compare that many."""
    want = name[:15]
    try:
        pids = [p for p in os.listdir(proc) if p.isdigit()]
    except OSError:
        return False
    for p in pids:
        try:
            with open(os.path.join(proc, p, "comm"), encoding="utf-8", errors="replace") as f:
                if f.read().rstrip("\n") == want:
                    return True
        except OSError:
            continue                                   # it ended meanwhile
    return False


# ── the Hoppie logon code ────────────────────────────────────────────────────
# Every stored value says how it was kept, so a data folder copied between systems fails cleanly.
KEYRING = ["service", "Dispatcher", "account", "hoppie-logon"]


def _ring(account):
    return KEYRING[:3] + [account or KEYRING[3]]


def linux_protect(data, run=subprocess.run, which=shutil.which, account=""):
    """Into the keyring when there is one; else the text itself, for a file readable by this user only."""
    if which("secret-tool"):
        try:
            r = run(["secret-tool", "store", "--label=Dispatcher " + (account or "Hoppie logon")] + _ring(account), input=data,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
            if r.returncode == 0:
                return b"keyring:"
        except (OSError, subprocess.SubprocessError):
            pass
    return b"file:" + data


def linux_unprotect(blob, run=subprocess.run, account=""):
    if blob.startswith(b"file:"):
        return blob[5:]
    if blob == b"keyring:":
        r = run(["secret-tool", "lookup"] + _ring(account), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30)
        if r.returncode == 0 and r.stdout:
            return r.stdout.rstrip(b"\n")
    raise OSError("the stored code is not readable on this system")


def linux_forget(run=subprocess.run, which=shutil.which):
    if which("secret-tool"):
        try:
            run(["secret-tool", "clear"] + KEYRING, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        except (OSError, subprocess.SubprocessError):
            pass


def private_write(path, text, win=WIN):
    """Write a file that holds (or may hold) the code: on Linux it is never readable by others, not even briefly."""
    if win:
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        os.chmod(path, 0o600)
        f.write(text)


def linux_peer_is_me(port, proc="/proc/net/tcp", uid=None):
    """Linux: does the local connection from 127.0.0.1:<port> belong to this user? Another user of the same computer
    can reach 127.0.0.1 too, and Dispatcher takes changes only from its own user. True when it cannot be told
    (no /proc), so a system without it works as before."""
    uid = os.getuid() if uid is None else uid
    want = "0100007F:%04X" % port
    try:
        with open(proc, encoding="ascii", errors="replace") as f:
            for line in f.readlines()[1:]:
                c = line.split()
                if len(c) > 7 and c[1].upper() == want:
                    return int(c[7]) == uid
    except (OSError, ValueError):
        return True
    return True                                        # already closed, or IPv6-mapped: not refused


def private_dir(path, win=WIN):
    """Linux: the data folder (logbook, pilot name) is for this user only."""
    if not win:
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass


# ── one instance ─────────────────────────────────────────────────────────────
def linux_lock(path):
    """An open, locked file (keep it), or None when another Dispatcher holds it."""
    import fcntl
    f = open(path, "a")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except OSError:
        f.close()
        return None


def linux_browser(which=shutil.which):
    for n in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge", "microsoft-edge-stable"):
        p = which(n)
        if p:
            return p
    return None


# ── what the plugin needs to start the program ───────────────────────────────
def write_launch(data, exe, script, port):
    """plugin.ini beside the data: how the X-Plane plugin reaches and starts Dispatcher. "" or why not."""
    text = f"exe={exe}\nscript={script}\nport={port}\n"
    p = os.path.join(data, "plugin.ini")
    try:
        with open(p, encoding="utf-8") as f:
            if f.read() == text:
                return ""
    except OSError:
        pass
    try:
        os.makedirs(data, exist_ok=True)
        with open(p + ".tmp", "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(p + ".tmp", p)
        return ""
    except OSError as e:
        return e.strerror or str(e)
