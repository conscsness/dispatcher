"""ATC's taxi route on the aircraft's airport map (the free "ToLiss OANS" plugin, version 0.4.55, in an aircraft's
plugins folder). That plugin draws the airport on the navigation display; its map code is the Lua file
assets/a350/map_engine.lua. Dispatcher adds one block of its own (oans_route.lua) that draws the route from
acd_route.txt, which Dispatcher writes beside it.

Only the exact file of version 0.4.55 is changed (SHA-256 below); any other version is left alone and reported.
The original is kept beside it as map_engine.lua.orig-0.4.55, and remove() puts it back.
"""
import glob, hashlib, os

SUB = os.path.join("plugins", "00_ToLissOANS", "assets", "a350")
NAME, KEEP = "map_engine.lua", "map_engine.lua.orig-0.4.55"
ORIG_SHA = "ca778df4295f8e7d34510bdb9a9128d17eaa5c6be40c06a03b16a1dfa76a73c7"     # map_engine.lua of ToLiss OANS 0.4.55
AT_BLOCK, AT_CALL = 4058, 4173             # lines of the original after which the block and the call go
MARK = b"ACD_ROUTE.draw"
SPLIT = b"-- CALL (inserted in a350_render, before the ownship is drawn):\n"
HERE = os.path.dirname(os.path.abspath(__file__))


def _sha(b):
    return hashlib.sha256(b).hexdigest()


def addition():
    with open(os.path.join(HERE, "oans_route.lua"), "rb") as f:
        block, call = f.read().split(SPLIT)
    return block, call


def patched(orig):
    """The original 0.4.55 file with Dispatcher's block and its one call line."""
    if _sha(orig) != ORIG_SHA:
        raise ValueError("not the map_engine.lua of ToLiss OANS 0.4.55")
    block, call = addition()
    lines = orig.split(b"\n")
    return b"\n".join(lines[:AT_BLOCK]) + b"\n" + block + b"\n".join(lines[AT_BLOCK:AT_CALL]) + b"\n" + call + b"\n".join(lines[AT_CALL:])


def folders(xdir):
    """Every aircraft's OANS map folder, up to three folders deep under Aircraft."""
    base = os.path.join(glob.escape(xdir), "Aircraft")
    found = []
    for depth in ("*", os.path.join("*", "*"), os.path.join("*", "*", "*")):
        found += glob.glob(os.path.join(base, depth, SUB))
    return sorted(d for d in dict.fromkeys(found) if os.path.isdir(d))


def state(folder):
    """"ready" (the route is drawn), "plain" (0.4.55 as delivered: can be added), "other" (another version: not
    touched), "absent" (no map file)."""
    try:
        with open(os.path.join(folder, NAME), "rb") as f:
            b = f.read()
    except OSError:
        return "absent"
    return "ready" if MARK in b else "plain" if _sha(b) == ORIG_SHA else "other"


def install(folder):
    """Adds the route to a "plain" map file. Returns None, or what went wrong."""
    path = os.path.join(folder, NAME)
    try:
        with open(path, "rb") as f:
            orig = f.read()
        new = patched(orig)
        keep = os.path.join(folder, KEEP)
        if not os.path.exists(keep):
            with open(keep + ".tmp", "wb") as f:
                f.write(orig)
            os.replace(keep + ".tmp", keep)
        with open(path + ".tmp", "wb") as f:
            f.write(new)
        os.replace(path + ".tmp", path)
        with open(path, "rb") as f:
            if f.read() != new:
                return "the file did not keep the change"
        return None
    except ValueError as e:
        return str(e)
    except OSError as e:
        return f"cannot write in {folder}: {e.strerror or e}"


def remove(folder):
    """Puts the kept original back. Returns None, or what went wrong."""
    path, keep = os.path.join(folder, NAME), os.path.join(folder, KEEP)
    try:
        with open(keep, "rb") as f:
            orig = f.read()
        if _sha(orig) != ORIG_SHA:
            return "the kept original is not the 0.4.55 file"
        with open(path + ".tmp", "wb") as f:
            f.write(orig)
        os.replace(path + ".tmp", path)
        return None
    except OSError as e:
        return f"cannot restore in {folder}: {e.strerror or e}"


def view(xdir):
    """[{"aircraft", "state"}] for the setup window."""
    out = []
    for d in folders(xdir):
        acf = os.path.basename(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(d)))))
        out.append({"aircraft": acf, "folder": d, "state": state(d)})
    return out
