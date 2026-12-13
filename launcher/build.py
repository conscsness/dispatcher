"""Builds Dispatcher.exe (the Windows starter) with zig, on any system:  python launcher/build.py
Needs: pip install ziglang (tested with 0.17.1)."""
import os, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__)); APP = os.path.dirname(HERE)
out = os.path.join(APP, "Dispatcher.exe")
subprocess.run([sys.executable, "-m", "ziglang", "cc", "-target", "x86_64-windows-gnu", "-O2", "-municode",
                "-Wl,--subsystem,windows", "dispatcher_exe.c", "dispatcher_exe.rc", "-lshell32", "-luser32", "-o", out],
               cwd=HERE, check=True)
for extra in (out[:-4] + ".pdb", out[:-4] + ".lib"):
    if os.path.exists(extra):
        os.remove(extra)
print(out, os.path.getsize(out))
