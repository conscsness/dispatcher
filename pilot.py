"""Who flies and where this PC's files go. Nothing personal is in the program itself (11 Dec 2026).

File: <data folder>/pilot.json, written when the pilot saves the Pilot window. Until then the values come
from pilot.local.json next to the program when there is one (this PC only, never part of the package),
else from defaults(): no name, home base Toronto, no SimBrief account.

"filesDir" (optional) is where the logbook export, the Volanta lists and the crash reports are kept.
Without it: Documents/Dispatcher, and crash reports in the data folder.
"""
import json, os, re, secrets, threading

import plat

RANKS = ("FO", "CPT")
ICAO = re.compile(r"[A-Z]{4}")
SB_TYPE = re.compile(r"[A-Za-z0-9_]{2,40}")
AIRLINE = re.compile(r"[A-Z]{3}")


def random_airline():
    """Three letters at random: this installation's own airline code, the start of every callsign."""
    return "".join(secrets.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZ") for _ in range(3))


def defaults():
    return {"first": "", "last": "", "rank": "CPT", "home": "CYYZ", "airline": "", "simbrief": {"username": "", "pilotId": ""},
            "types": {}, "filesDir": ""}


def _text(x, n=40):
    return " ".join("".join(c for c in x if c.isprintable()).split())[:n] if isinstance(x, str) else ""


def clean(raw, base=None):
    """Checked values: one that is missing or wrong stays as in base."""
    v = json.loads(json.dumps(base or defaults()))
    raw = raw if isinstance(raw, dict) else {}
    for k in ("first", "last"):
        if isinstance(raw.get(k), str):
            v[k] = _text(raw[k])
    if raw.get("rank") in RANKS:
        v["rank"] = raw["rank"]
    if isinstance(raw.get("home"), str) and ICAO.fullmatch(raw["home"].strip().upper()):
        v["home"] = raw["home"].strip().upper()
    if isinstance(raw.get("airline"), str) and AIRLINE.fullmatch(raw["airline"].strip().upper()):
        v["airline"] = raw["airline"].strip().upper()
    sb = raw.get("simbrief")
    if isinstance(sb, dict):
        for k in ("username", "pilotId"):
            if isinstance(sb.get(k), (str, int)) and not isinstance(sb.get(k), bool):
                v["simbrief"][k] = _text(str(sb[k]))
    if isinstance(raw.get("types"), dict):             # own SimBrief airframes: {"A321": "<id>"}
        v["types"] = {k: x for k, x in raw["types"].items()
                      if isinstance(k, str) and isinstance(x, str) and SB_TYPE.fullmatch(x)}
    if isinstance(raw.get("filesDir"), str) and len(raw["filesDir"]) < 300:
        v["filesDir"] = raw["filesDir"].strip()
    return v


class Pilot:
    def __init__(self, path, seed, data_dir):
        self.path, self.seed, self.data = path, seed, data_dir
        self.lock, self.v = threading.Lock(), defaults()
        self.load()

    def load(self):
        import selfcheck
        for p in (self.path, self.seed):
            raw = selfcheck.load_json(p, None, valid=lambda r: isinstance(r, dict)) if p == self.path else None
            if p != self.path:
                try:
                    with open(p, encoding="utf-8-sig") as f:
                        raw = json.load(f)
                except (OSError, ValueError):
                    continue
            if isinstance(raw, dict):
                self.v = clean(raw)
                break
        else:
            self.v = defaults()
        if not self.v["airline"]:                      # first start, or a file from before 1.0.2: drawn once and kept
            self.v["airline"] = random_airline()
            self._write(self.v)
        return self.v

    def _write(self, v):
        tmp = self.path + ".tmp"
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(v, f, indent=1, ensure_ascii=False)
            os.replace(tmp, self.path)
            return ""
        except OSError as e:
            return "Not saved: " + (e.strerror or str(e))

    def save(self, raw):
        """"" or why not. The page sends what the Pilot window holds; types and filesDir are kept."""
        raw = {k: x for k, x in raw.items() if k not in ("types", "filesDir")} if isinstance(raw, dict) else {}
        with self.lock:
            v = clean(raw, self.v)
            why = self._write(v)
            if why:
                return why
            self.v = v
        return ""

    def files_dir(self):
        return self.v["filesDir"] or os.path.join(plat.documents(), "Dispatcher")

    def crash_dir(self):
        return os.path.join(self.v["filesDir"], "xp_crash_logs") if self.v["filesDir"] else os.path.join(self.data, "crash_logs")
