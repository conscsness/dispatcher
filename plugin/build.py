"""Builds the Dispatcher plugin for Windows and Linux (64-bit) in one go, on either system.

    pip install ziglang==0.17.1
    python build.py <folder with CHeaders and Libraries of the X-Plane SDK 4.x>

Windows: MinGW target, C++ library built in, needs only the Windows C runtime (UCRT, part of Windows 10 and 11).
Linux: glibc 2.28 or newer, C++ library built in. XPLM functions stay undefined on purpose: X-Plane provides them.
"""
import os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
DEFS = ["-DXPLM200=1", "-DXPLM210=1", "-DXPLM300=1", "-DXPLM301=1", "-DXPLM303=1", "-DXPLM400=1"]


def main(sdk):
    zig = [sys.executable, "-m", "ziglang"]
    src, inc = os.path.join(HERE, "src", "dispatcher.cpp"), os.path.join(sdk, "CHeaders", "XPLM")
    out = os.path.join(HERE, "Dispatcher")
    os.makedirs(os.path.join(out, "win_x64"), exist_ok=True)
    os.makedirs(os.path.join(out, "lin_x64"), exist_ok=True)
    common = ["-std=c++17", "-O2", "-shared", "-fno-sanitize=undefined", "-Wall", "-Wextra", "-s", "-isystem", inc] + DEFS
    lin = zig + ["c++", "-target", "x86_64-linux-gnu.2.28", "-fPIC", "-fvisibility=hidden", "-Wl,-undefined,dynamic_lookup",
                 "-Wl,--version-script=" + os.path.join(HERE, "src", "exports.map"), "-Wl,-z,relro", "-Wl,-z,now",
                 "-DIBM=0", "-DLIN=1", "-DAPL=0"] + common + [src, "-o", os.path.join(out, "lin_x64", "Dispatcher.xpl"), "-lpthread"]
    win = zig + ["c++", "-target", "x86_64-windows-gnu", "-DIBM=1", "-DLIN=0", "-DAPL=0", "-D_CRT_SECURE_NO_WARNINGS"] + common + \
        [src, os.path.join(sdk, "Libraries", "Win", "XPLM_64.lib"), "-lws2_32", "-o", os.path.join(out, "win_x64", "Dispatcher.xpl")]
    for cmd in (lin, win):
        subprocess.run(cmd, check=True)
    for junk in ("dispatcher.lib", "Dispatcher.lib", "Dispatcher.pdb"):
        p = os.path.join(out, "win_x64", junk)
        if os.path.exists(p):
            os.remove(p)
    print("built", os.path.join(out, "win_x64", "Dispatcher.xpl"), "and", os.path.join(out, "lin_x64", "Dispatcher.xpl"))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
