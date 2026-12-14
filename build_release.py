"""Builds the two release packages, on Windows or Linux:

  Dispatcher-<version>-Windows.zip   the program, Dispatcher.exe and its own Python 3.13 (python.org embeddable
                                     package) with pywebview and pythonnet; Install.cmd installs it for the user
  Dispatcher-<version>-Linux.zip     the program with pywebview (pure Python) in vendor/; install.sh adds it to
                                     the applications menu; the system's python3 runs it

Run:  python build_release.py <downloads folder> [output folder]
The downloads folder holds the files in SUMS below; each is checked against its SHA-256, nothing is fetched.
Only named files go in, never a folder as it is, so backups, tests and this computer's data stay out.
The build stops when anything personal, any airline trademark, or a missing import is found in it.
"""
import hashlib, io, json, os, re, shutil, subprocess, sys, tarfile, tempfile, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True
import selfcheck, setup, update  # noqa: E402

EMBED = "python-3.13.17-embed-amd64.zip"         # python.org, Sigstore-verified (thomas@python.org) when downloaded
SUMS = {
    EMBED: "9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38",
    "pywebview-6.2.1-py3-none-any.whl": "9d07275f53894ab4d5e2e0e996227193e7187dec276d9b624dccbce029216b46",
    "pythonnet-3.2.1-cp311.cp312.cp313.cp314.cp315-none-any.whl": "dd5668b74b0c903d9a24e1ba86f728fc490f8e919d56b3c24bf06739b9ee2b7f",
    "clr_loader-0.3.1-py3-none-any.whl": "cbad189de20d202a7d621956b0fc38049e13c9bf7ca2923441eff725cd121aa1",
    "cffi-2.1.1-cp313-cp313-win_amd64.whl": "1aa5645c30469b09530c4ebca77ebf8f17618293c58f8549cb1a543a50236e7d",
    "pycparser-3.12-py3-none-any.whl": "a076f3f489b39b43ed13563a1dafe42447445bec2e294154ec5c57fcdda4c85e",
    "bottle-0.13.4-py2.py3-none-any.whl": "045684fbd2764eac9cdeb824861d1551d113e8b683d8d26e296898d3dd99a12e",
    "typing_extensions-4.16.0-py3-none-any.whl": "481caa481374e813c1b176ada14e97f1f67a4539ce9cfeb3f350d78d6370c2e8",
    "proxy_tools-0.1.0.tar.gz": "ccb3751f529c047e2d8a58440d86b205303cf0fe8146f784d1cbcd94f0a28010",
    "QtPy-2.4.3-py3-none-any.whl": "72095afe13673e017946cc258b8d5da43314197b741ed2890e563cf384b51aa1",   # = PyPI's digest
}
WHEELS = {        # the Windows versions are the ones tested on Windows 11 with Dispatcher 2.1
    "pywebview": "pywebview-6.2.1-py3-none-any.whl",
    "pythonnet": "pythonnet-3.2.1-cp311.cp312.cp313.cp314.cp315-none-any.whl",
    "clr_loader": "clr_loader-0.3.1-py3-none-any.whl",
    "cffi": "cffi-2.1.1-cp313-cp313-win_amd64.whl",
    "pycparser": "pycparser-3.12-py3-none-any.whl",
    "bottle": "bottle-0.13.4-py2.py3-none-any.whl",
    "typing_extensions": "typing_extensions-4.16.0-py3-none-any.whl",
    "proxy_tools": "proxy_tools-0.1.0.tar.gz",
    "QtPy": "QtPy-2.4.3-py3-none-any.whl",
}
WIN_PKGS = ["pywebview", "pythonnet", "clr_loader", "cffi", "pycparser", "bottle", "typing_extensions", "proxy_tools"]
LIN_PKGS = ["pywebview", "bottle", "typing_extensions", "proxy_tools", "QtPy"]
PTH = "python313.zip\r\n.\r\nLib\\site-packages\r\n"       # beside python313.dll: only its own files, never another Python's
TRADEMARK = re.compile(rb"air ?canada|\baeroplan\b|(?<!baton )\brouge\b|\bjazz\b|signature class|star alliance|maple ?leaf", re.I)
PERSONAL = selfcheck.private_pattern(HERE)       # users' folders, and the builder's own private_words.txt
# Windows: modules built into python313.dll (PC/config.c of Python 3.13.17)
WIN_BUILTIN = set("""_abc array _ast binascii cmath errno faulthandler gc math nt _operator _signal _md5 _sha1 _sha2 _sha3
_blake2 _sysconfig time _thread _tokenize _typing _statistics msvcrt _locale _tracemalloc _winapi _codecs _weakref _random
_bisect _heapq _lsprof itertools _collections _symtable mmap _csv _sre winreg _struct _datetime _functools _json _suggestions
xxsubtype _interpreters _interpchannels _interpqueues zlib _multibytecodec _codecs_cn _codecs_hk _codecs_iso2022 _codecs_jp
_codecs_kr _codecs_tw marshal _imp builtins sys _warnings _string _io _pickle atexit _stat _opcode _contextvars""".split())


def sha(b):
    return hashlib.sha256(b).hexdigest()


def read_checked(dl, name):
    with open(os.path.join(dl, name), "rb") as f:
        b = f.read()
    assert sha(b) == SUMS[name], f"{name}: SHA-256 differs from the tested file"
    return b


def unpack(name, b):
    """{path inside site-packages: bytes} of a wheel (RECORD and installer files left out) or the proxy_tools sdist."""
    out = {}
    if name.endswith(".tar.gz"):
        with tarfile.open(fileobj=io.BytesIO(b)) as t:
            for m in t.getmembers():
                parts = m.name.split("/")
                if m.isfile() and len(parts) >= 3 and parts[1] == "proxy_tools":
                    out["/".join(parts[1:])] = t.extractfile(m).read()
                elif m.isfile() and parts[1:] in (["LICENSE"], ["LICENSE.txt"], ["PKG-INFO"]):
                    out["proxy_tools-0.1.0.dist-info/" + parts[-1].replace("PKG-INFO", "METADATA")] = t.extractfile(m).read()
        assert "proxy_tools/__init__.py" in out, "proxy_tools sdist changed"
        return out
    with zipfile.ZipFile(io.BytesIO(b)) as z:
        for n in z.namelist():
            if n.endswith("/") or re.search(r"\.dist-info/(RECORD|INSTALLER|REQUESTED|direct_url\.json)$", n) or "__pycache__" in n:
                continue
            out[n] = z.read(n)
    return out


def licences(pkgs):
    """{licences/<pkg>-<file>.txt: bytes} from each package's dist-info."""
    out = {}
    for pkg, files in pkgs.items():
        found = {n: b for n, b in files.items() if ".dist-info/" in n and re.search(r"/(licen[cs]es?/)?(LICEN[CS]E|COPYING|AUTHORS|NOTICE)[^/]*$", n, re.I)}
        found = found or {n: b for n, b in files.items() if n.endswith(".dist-info/METADATA")}
        for n, b in found.items():
            out[f"licences/{pkg}-{os.path.basename(n).split('.')[0]}.txt"] = b
    return out


def imports(src):
    import ast
    names = set()
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Import):
            names |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
    return names


def check_imports(files, have, skip):
    """Every module the program and its Windows window code import exists in the package (else the build stops)."""
    want = set()
    for n, b in files.items():
        if n.endswith((".py", ".pyw")) and not n.startswith("tests/"):
            want |= imports(b.decode("utf-8"))
    gone = sorted(want - have - skip)
    assert not gone, f"imported but not in the package: {gone}"
    return len(want)


def scan(files, label):
    bad = [(n, "personal") for n, b in files.items() if not n.startswith(("runtime/", "vendor/", "licences/")) and PERSONAL.search(b)]   # those three: unchanged upstream files, checked by SHA-256
    bad += [(n, "trademark") for n, b in files.items() if not n.startswith(("runtime/", "vendor/", "licences/")) and TRADEMARK.search(b)
            and not n.endswith((".jpg", ".png", ".ico", ".xpl", ".exe"))]
    assert not bad, f"{label}: {bad[:10]}"


def write_zip(path, top, files, exec_names=()):
    with zipfile.ZipFile(path + ".tmp", "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for n in sorted(files):
            info = zipfile.ZipInfo(f"{top}/{n}", (2026, 12, 12, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = ((0o100755 if n in exec_names else 0o100644) << 16)
            z.writestr(info, files[n])
    os.replace(path + ".tmp", path)
    with zipfile.ZipFile(path) as z:                       # read back: every file whole
        assert z.testzip() is None and len(z.namelist()) == len(files)
    return os.path.getsize(path)


def main():
    dl = os.path.abspath(sys.argv[1])
    out = os.path.abspath(sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE, "..", "release"))
    os.makedirs(out, exist_ok=True)
    gone = setup.missing(HERE) + [n for n in ("Install.cmd", "install.sh", "README.txt", "INTEGRATION.md", "Dispatcher.exe", "B612_OFL.txt",
                                              os.path.join("plugin", "SDK_license.txt")) if not os.path.isfile(os.path.join(HERE, n))]
    assert not gone, f"missing: {gone}"

    app = {n.replace(os.sep, "/"): open(os.path.join(HERE, n), "rb").read() for n in setup.NEEDED}
    m = selfcheck.write_manifest(HERE, setup.NEEDED, setup.VERSION)       # what the program checks itself against
    app["manifest.json"] = open(os.path.join(HERE, "manifest.json"), "rb").read()
    os.remove(os.path.join(HERE, "manifest.json"))                         # the working copy stays unchecked
    for n in ("README.txt", "INTEGRATION.md"):
        app[n] = open(os.path.join(HERE, n), "rb").read()
    lic = {"licences/Dispatcher.txt": open(os.path.join(HERE, "LICENSE"), "rb").read(),
           "licences/B612-font.txt": open(os.path.join(HERE, "B612_OFL.txt"), "rb").read(),
           "licences/X-Plane-SDK.txt": open(os.path.join(HERE, "plugin", "SDK_license.txt"), "rb").read()}
    pkgs = {p: unpack(WHEELS[p], read_checked(dl, WHEELS[p])) for p in WHEELS}

    # ── Windows ──
    win = dict(app, **lic)
    win["Install.cmd"] = open(os.path.join(HERE, "Install.cmd"), "rb").read()
    win["Dispatcher.exe"] = open(os.path.join(HERE, "Dispatcher.exe"), "rb").read()
    with zipfile.ZipFile(io.BytesIO(read_checked(dl, EMBED))) as z:
        for n in z.namelist():
            if n == "LICENSE.txt":
                win["licences/Python.txt"] = z.read(n)
            elif n != "python313._pth":
                win["runtime/" + n] = z.read(n)
        stdlib = {re.sub(r"(/__init__)?\.pyc$", "", x).split("/")[0] for x in zipfile.ZipFile(io.BytesIO(z.read("python313.zip"))).namelist()}
        pyd = {n[:-4] for n in z.namelist() if n.endswith(".pyd")}
    win["runtime/python313._pth"] = PTH.encode()
    site = set()
    for p in WIN_PKGS:
        for n, b in pkgs[p].items():
            win["runtime/Lib/site-packages/" + n] = b
            site.add(n.split("/")[0].split(".")[0])
    win.update(licences({p: pkgs[p] for p in WIN_PKGS}))
    own = {n.split(".")[0] for n in setup.MODULES}
    n_imp = check_imports({n: b for n, b in win.items() if n.startswith(tuple(setup.MODULES))}, stdlib | pyd | site | own | WIN_BUILTIN,
                          {"fcntl", "gi", "System"})   # fcntl, gi: Linux branches; System: .NET through pythonnet
    webview_win = {n[len("runtime/Lib/site-packages/"):]: b for n, b in win.items()
                   if re.match(r"runtime/Lib/site-packages/webview/(__init__|guilib|util|http|window|event|menu|screen|errors|state|models|localization|dom/.*|platforms/(winforms|edgechromium))\.py$", n)}
    check_imports(webview_win, stdlib | pyd | site | WIN_BUILTIN, {"System", "Microsoft", "cryptography"})  # .NET; ssl=True only
    scan(win, "Windows package")
    name = f"Dispatcher-{setup.VERSION}-Windows.zip"
    size_w = write_zip(os.path.join(out, name), "Dispatcher", win)
    print(f"{name}: {len(win)} files, {size_w / 1e6:.1f} MB, {n_imp} imports checked")
    mk = shutil.which("makensis")                              # the installer: the same files, unpacked by NSIS
    if mk:
        setup_exe = os.path.join(out, f"Dispatcher-{setup.VERSION}-Setup.exe")
        with tempfile.TemporaryDirectory() as td:
            for n, b in win.items():
                if n == "Install.cmd":
                    continue
                os.makedirs(os.path.dirname(os.path.join(td, n)), exist_ok=True)
                with open(os.path.join(td, n), "wb") as f:
                    f.write(b)
            subprocess.run([mk, "-V2", "-DVERSION=" + setup.VERSION, "-DPKG=" + td, "-DOUT=" + setup_exe, "Dispatcher.nsi"],
                           cwd=os.path.join(HERE, "installer"), check=True)
        print(f"{os.path.basename(setup_exe)}: {os.path.getsize(setup_exe) / 1e6:.1f} MB")
    else:
        print("makensis not found: no Setup.exe (the zip with Install.cmd is complete by itself)")

    # ── Linux ──
    lin = dict(app, **lic)
    lin["install.sh"] = open(os.path.join(HERE, "install.sh"), "rb").read()
    for p in LIN_PKGS:
        for n, b in pkgs[p].items():
            if p == "pywebview" and re.match(r"webview/(lib/|platforms/(winforms|edgechromium|mshtml|cocoa|android|cef))", n):
                continue                                              # Windows / macOS / Android parts
            if p == "QtPy" and n.startswith("qtpy/tests/"):
                continue                                              # QtPy's own tests
            lin["vendor/" + n] = b
    lin.update(licences({p: pkgs[p] for p in LIN_PKGS}))
    scan(lin, "Linux package")
    name = f"Dispatcher-{setup.VERSION}-Linux.zip"
    size_l = write_zip(os.path.join(out, name), "Dispatcher", lin, exec_names={"install.sh", "Dispatcher.pyw"})
    print(f"{name}: {len(lin)} files, {size_l / 1e6:.1f} MB")
    with open(os.path.join(out, "SHA256SUMS.txt"), "w", encoding="utf-8", newline="\n") as f:
        for n in sorted(os.listdir(out)):
            if n.endswith((".zip", ".exe")):
                f.write(f"{sha(open(os.path.join(out, n), 'rb').read())}  {n}\n")
    print(f"manifest: {len(m['files'])} files")
    write_update_json(out)


def write_update_json(out, notes=""):
    """update.json for the repository, from the files just built. Push it only after the release with these files
    is published: Dispatcher offers the update as soon as it reads this file."""
    v = setup.VERSION
    base = f"https://github.com/{update.REPO}/releases/download/v{v}/Dispatcher-{v}-"
    def entry(kind):
        p = os.path.join(out, f"Dispatcher-{v}-{kind}")
        b = open(p, "rb").read()
        return {"url": base + kind, "sha256": sha(b), "size": len(b)}
    info = {"version": v, "notes": notes, "page": f"https://github.com/{update.REPO}/releases/tag/v{v}",
            "packages": {"windows": entry("Windows.zip"), "linux": entry("Linux.zip")}}
    if os.path.isfile(os.path.join(out, f"Dispatcher-{v}-Setup.exe")):
        info["windows"] = {k: x for k, x in entry("Setup.exe").items() if k != "size"}    # 1.0.0 reads only this
    key = os.environ.get("DISPATCHER_SIGNING_KEY") or ""                                 # the private key file, never in the repository
    assert os.path.isfile(key), "set DISPATCHER_SIGNING_KEY to the update signing key file (without it nobody gets one-click updates)"
    from cryptography.hazmat.primitives import serialization                           # a build tool only, not shipped
    with open(key, "rb") as f:
        info["sig"] = serialization.load_pem_private_key(f.read(), None).sign(update.signed_bytes(info)).hex()
    assert update.clean(info, "0.0.1")["packages"].keys() == {"windows", "linux"}       # what Dispatcher will accept
    with open(os.path.join(out, "update.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(info, f, indent=1)
        f.write("\n")
    print("update.json written (push it after the release is published)")


if __name__ == "__main__":
    main()
