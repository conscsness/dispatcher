"""Installs and removes Dispatcher for this Windows user. No administrator rights, nothing is downloaded.

  Install.cmd            installs, or updates an installed copy
  Settings > Apps        removes it (or: setup.py remove)

From the package (folder "runtime" with its own Python next to this file) the program is copied to
%LOCALAPPDATA%\\Programs\\Dispatcher. Without that folder (a working copy) it stays where it is and only the
shortcuts and the Settings > Apps entry are made. The logbook and settings (%LOCALAPPDATA%\\Dispatcher) are
never removed. Everything is written with the Unicode functions of Windows, so any user name works.
"""
import ctypes, os, shutil, subprocess, sys, time, uuid
import ctypes.wintypes as wt

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import plat, xplink  # noqa: E402

NAME, VERSION = "Dispatcher", "1.0.2"
KEY = os.environ.get("ACD_SETUP_KEY") or r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Dispatcher"   # tests use another
MARK = "installed-by-setup.txt"                        # only a folder with this file is ever removed
MODULES = ["Dispatcher.pyw", "acars.py", "crash_watch.py", "doctor.py", "ed25519.py", "integrations.py", "oans.py", "pilot.py", "plat.py", "pluglink.py",
           "selfcheck.py", "setup.py", "taximap.py", "update.py", "updater.py", "wx.py", "xplink.py"]
NEEDED = MODULES + ["index.html", "oans_route.lua", "Dispatcher.ico", "Dispatcher.png", "gates.json", os.path.join("globe", "labels.json"),
                    os.path.join("globe", "day_4k.jpg"), os.path.join("globe", "night_4k.jpg"),
                    os.path.join("plugin", "Dispatcher", "win_x64", "Dispatcher.xpl"),
                    os.path.join("plugin", "Dispatcher", "lin_x64", "Dispatcher.xpl")] + \
    [os.path.join("globe", f"day_{r}_{c}.jpg") for r in range(8) for c in range(16)]
RUNTIME = ["python.exe", "pythonw.exe", "python313.dll", "python313.zip", "python313._pth"]   # the package's own Python
FOLDERS = {"Desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641", "Programs": "A77F5D77-2E2B-44C3-A6A2-ABA601054A51"}


class Stop(Exception):
    """A reason the user can act on."""


def folder(name):
    if os.environ.get("ACD_SETUP_" + name.upper()):    # tests
        return os.environ["ACD_SETUP_" + name.upper()]
    guid = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(FOLDERS[name]).bytes_le)
    p = ctypes.c_wchar_p()
    if ctypes.windll.shell32.SHGetKnownFolderPath(guid, 0, None, ctypes.byref(p)) != 0 or not p.value:
        raise Stop(f"Windows does not say where the {name} folder is.")
    out = p.value
    ctypes.windll.ole32.CoTaskMemFree(p)
    return out


PLACES = ("Desktop", "Programs")                       # Programs: the Start menu


def links(places=PLACES):
    return [os.path.join(folder(n), NAME + ".lnk") for n in places]


# ── shortcuts (IShellLinkW / IPersistFile) ───────────────────────────────────
def _guid(s):
    return (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(s).bytes_le)


def _call(obj, slot, types, *args):
    table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    hr = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *types)(table[slot])(obj, *args)
    if hr < 0:
        raise OSError(f"0x{hr & 0xFFFFFFFF:08X}")


def make_link(path, target, args, workdir, icon, about):
    ole = ctypes.windll.ole32
    ole.CoInitialize(None)
    link, pf = ctypes.c_void_p(), ctypes.c_void_p()
    ole.CoCreateInstance.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p, ctypes.c_void_p]
    hr = ole.CoCreateInstance(_guid("00021401-0000-0000-C000-000000000046"), None, 1,
                              _guid("000214F9-0000-0000-C000-000000000046"), ctypes.byref(link))
    if hr < 0:
        raise OSError(f"0x{hr & 0xFFFFFFFF:08X}")
    try:
        s = [wt.LPCWSTR]
        _call(link, 20, s, target); _call(link, 11, s, args); _call(link, 9, s, workdir); _call(link, 7, s, about)
        _call(link, 17, [wt.LPCWSTR, ctypes.c_int], icon, 0)
        _call(link, 0, [ctypes.c_void_p, ctypes.c_void_p], _guid("0000010B-0000-0000-C000-000000000046"), ctypes.byref(pf))
        try:
            _call(pf, 6, [wt.LPCWSTR, wt.BOOL], path, True)
        finally:
            _call(pf, 2, [])
    finally:
        _call(link, 2, [])


# ── steps ────────────────────────────────────────────────────────────────────
def missing(d):
    return [n for n in NEEDED if not os.path.isfile(os.path.join(d, n))]


def running():
    """Is Dispatcher open? Its one-instance mutex exists then."""
    k = ctypes.WinDLL("kernel32")
    k.OpenMutexW.restype, k.CloseHandle.argtypes = wt.HANDLE, [wt.HANDLE]
    h = k.OpenMutexW(0x00100000, False, os.environ.get("ACD_SETUP_MUTEX") or "Local\\Dispatcher.SingleInstance")
    if h:
        k.CloseHandle(h)
    return bool(h)


def copy_tree(src, dst):
    """Plain copies: the "downloaded from the internet" mark of the files stays behind, .NET would refuse to load them."""
    n = 0
    for root, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        to = os.path.join(dst, os.path.relpath(root, src))
        os.makedirs(to, exist_ok=True)
        for f in files:
            shutil.copyfile(os.path.join(root, f), os.path.join(to, f))
            n += os.path.getsize(os.path.join(to, f))
    return n


def rename(a, b, tries=10):
    """os.rename, tried again for a few seconds: a virus scanner or Explorer may hold a file of a new folder briefly."""
    for i in range(tries):
        try:
            return os.rename(a, b)
        except OSError:
            if i == tries - 1:
                raise
            time.sleep(0.5)


def target():
    return os.path.join(os.environ["LOCALAPPDATA"], "Programs", NAME)


def register(where, pyw, size, icon):
    import winreg
    cmd = f'"{pyw}" "{os.path.join(where, "setup.py")}" remove'
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, KEY) as k:
        for n, v in (("DisplayName", NAME), ("DisplayIcon", icon), ("DisplayVersion", VERSION),
                     ("Publisher", NAME), ("InstallLocation", where), ("UninstallString", cmd), ("QuietUninstallString", cmd + " quiet"),
                     ("Comments", "The logbook and settings stay when it is removed."), ("InstallDate", time.strftime("%Y%m%d"))):
            winreg.SetValueEx(k, n, 0, winreg.REG_SZ, v)
        for n, v in (("NoModify", 1), ("NoRepair", 1), ("EstimatedSize", size // 1024)):
            winreg.SetValueEx(k, n, 0, winreg.REG_DWORD, v)


def install(places=PLACES):
    gone = missing(HERE)
    package = os.path.isdir(os.path.join(HERE, "runtime"))
    if package:
        gone += [os.path.join("runtime", x) for x in RUNTIME if not os.path.isfile(os.path.join(HERE, "runtime", x))]
        gone += [] if os.path.isfile(os.path.join(HERE, "Dispatcher.exe")) else ["Dispatcher.exe"]
    if gone:
        raise Stop("This copy is not complete: " + ", ".join(gone[:4]) + (f" and {len(gone) - 4} more files" if len(gone) > 4 else "") +
                   " missing.\nExtract the whole zip file again, then start Install.")
    if os.path.isfile(os.path.join(HERE, "manifest.json")):     # a damaged download or a changed file is not installed
        import selfcheck
        v = selfcheck.verify(HERE) or {}
        bad = (v.get("missing") or []) + (v.get("changed") or [])
        if bad:
            raise Stop("This copy is damaged: " + ", ".join(bad[:4]) + (f" and {len(bad) - 4} more files" if len(bad) > 4 else "") +
                       ".\nDownload Dispatcher again, then install it.")
    if running():
        raise Stop("Dispatcher is open. Close its window, then start Install again.")
    where, size = HERE, 0
    if package and os.path.normcase(HERE) != os.path.normcase(target()):
        where, new, old = target(), target() + ".new", target() + ".old"
        for d in (new, old):
            if os.path.isdir(d):
                shutil.rmtree(d)
        if os.path.isdir(where) and not os.path.isfile(os.path.join(where, MARK)):
            raise Stop(f"The folder {where} exists already and was not made by this installer.\nMove it away, then start Install again.")
        print("Copying the program ...")
        try:
            size = copy_tree(HERE, new)
        except OSError as e:                           # disk full, a file blocked: nothing half-copied stays behind
            shutil.rmtree(new, ignore_errors=True)
            raise Stop(f"The program could not be copied ({e.strerror or e}). Check the free disk space, then start Install again.")
        with open(os.path.join(new, MARK), "w", encoding="utf-8") as f:
            f.write(f"{NAME} {VERSION}\nThis folder is replaced by updates and removed in Settings > Apps.\n")
        if os.path.isdir(where):                       # an update: the old one goes only when the new one is complete
            try:
                rename(where, old)
            except OSError:
                raise Stop("The installed Dispatcher is in use. Close it (and X-Plane), then start Install again.")
        try:
            rename(new, where)
        except OSError as e:                           # the installed one comes back: never left without a program
            if os.path.isdir(old) and not os.path.isdir(where):
                rename(old, where)
            raise Stop(f"The new version could not be put in place ({e.strerror or e}). The installed one was kept.")
        shutil.rmtree(old, ignore_errors=True)
    else:
        size = sum(os.path.getsize(os.path.join(HERE, n)) for n in NEEDED)
    pyw = os.path.join(where, "runtime", "pythonw.exe") if package else os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if not os.path.isfile(pyw):
        raise Stop("pythonw.exe was not found next to " + sys.executable)
    exe = os.path.join(where, "Dispatcher.exe")
    start, args = (exe, "") if package else (pyw, f'"{os.path.join(where, "Dispatcher.pyw")}"')
    for p in links(places):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        make_link(p, start, args, where, exe if package else os.path.join(where, "Dispatcher.ico"),
                  "Dispatch, flight following and company messages for X-Plane 12")
        if not os.path.isfile(p):
            raise Stop("The shortcut could not be made: " + p)
    for p in links([n for n in PLACES if n not in places]):      # not wanted this time: one from an earlier install goes
        if os.path.isfile(p):
            os.remove(p)
    register(where, pyw, size, exe if package else os.path.join(where, "Dispatcher.ico"))
    return ("Done. Start Dispatcher from " + " or ".join({"Desktop": "your Desktop", "Programs": "the Start menu"}[n] for n in places) + "."
            if places else f"Done. Dispatcher is in {where}") + \
        ("\nYou can delete the folder you extracted." if where != HERE else "")


def remove(quiet=False):
    import winreg
    if running():
        raise Stop("Dispatcher is open. Close its window, then remove it again.")
    say = []
    s = xplink.Settings(lambda: os.path.join(plat.data_dir(HERE), "xplane.json"), "")
    s.load()
    xdir = s.xplane_dir()[0]
    plug = os.path.join(xdir, "Resources", "plugins", xplink.PLUGIN_NAME) if xplink.is_xplane(xdir) else ""
    if plug and os.path.isdir(plug):
        why = "X-Plane is open" if xp_open() else xplink.plugin_remove(xdir, plat.data_dir(HERE))
        say.append(f"The plugin is still in X-Plane ({why}). To remove it, close X-Plane and delete this folder:\n{plug}" if why
                   else "The plugin was taken out of X-Plane.")
    if xplink.is_xplane(xdir) and not xp_open():           # the airport-map plugin gets its own file back
        import oans
        for d in oans.folders(xdir):
            if oans.state(d) == "ready" and os.path.isfile(os.path.join(d, oans.KEEP)) and not oans.remove(d):
                say.append("The airport-map plugin has its original file back:\n" + d)
    for p in links():
        if os.path.isfile(p):
            os.remove(p)
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, KEY)
    except FileNotFoundError:
        pass
    own = os.path.isfile(os.path.join(HERE, MARK)) and os.path.normcase(HERE) == os.path.normcase(target())
    say.insert(0, "Dispatcher was removed." if own else f"The shortcuts were removed. The program folder stays:\n{HERE}")
    say.append("Your logbook and settings stay here:\n" + plat.data_dir(HERE))
    if not quiet:
        tell("\n\n".join(say), 0x40)
    if own:                                            # this Python runs from that folder: cmd removes it after we are gone
        env = dict(os.environ, ACD_GONE=HERE)
        subprocess.Popen('cmd.exe /d /c "for /l %i in (1,1,20) do @if exist "%ACD_GONE%" (ping -n 2 127.0.0.1 >nul & rmdir /s /q "%ACD_GONE%" 2>nul)"',
                         env=env, cwd=os.environ.get("SystemRoot") or "C:\\", creationflags=0x08000000)
    return say


def xp_open():
    out = subprocess.run(["tasklist", "/fi", "imagename eq " + plat.XP_EXE, "/fo", "csv", "/nh"], capture_output=True,
                         text=True, errors="replace", creationflags=0x08000000).stdout
    return plat.XP_EXE.lower() in out.lower()


def tell(text, icon):
    ctypes.windll.user32.MessageBoxW(None, text, NAME, icon | 0x10000)


def main(argv):
    if sys.platform != "win32":
        print("On Linux use install.sh"); return 1
    cmd, quiet = (argv + ["install"])[0], "quiet" in argv
    try:
        if cmd == "remove":
            remove(quiet)
        else:                                          # "desktop=0" / "start=0": without that shortcut (the installer's choices)
            print(install(tuple(n for n, k in (("Desktop", "desktop=0"), ("Programs", "start=0")) if k not in argv)))
        return 0
    except Exception as e:                             # every failure ends in one plain sentence, never a traceback
        text = str(e) if isinstance(e, Stop) else f"It did not work: {type(e).__name__}: {e}"
        if cmd == "remove" and not quiet:
            tell(text, 0x30)
        elif sys.stdout:
            print(text)
        return 1


if __name__ == "__main__":
    if sys.stdout and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    sys.exit(main(sys.argv[1:]))
