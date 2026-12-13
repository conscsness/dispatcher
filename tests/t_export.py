"""Tests for the logbook CSV export (Dispatcher.pyw export_logbook, POST /logbook/export).
Uses a temporary data folder and file only. Run:  python "...\\AC dispatch\\tests\\t_export.py"
"""
import csv, importlib.machinery, importlib.util, json, os, sys, tempfile
sys.dont_write_bytecode = True
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
loader = importlib.machinery.SourceFileLoader("dispatcher", os.path.join(APP, "Dispatcher.pyw"))
spec = importlib.util.spec_from_loader("dispatcher", loader)
app = importlib.util.module_from_spec(spec); loader.exec_module(app)

fails, passes = [], []
def check(name, got, want):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + name + f": {got!r}" + ("" if ok else f"  (want {want!r})"))
    (passes if ok else fails).append(name)

check("the one CSV path", os.path.basename(app.LOGBOOK_CSV), "logbook.csv")
d = tempfile.mkdtemp()
out = os.path.join(d, "x.csv")
flown = [
    {"id": "R1796584403033", "date": "2026-12-06", "flt": "790", "cs": "ACAX79B", "dep": "CYYZ", "dest": "MZBZ", "ac": "A321-200",
     "reg": "C-GTLU", "out": "19:59", "off": "20:15", "on": "00:09", "in": "00:13", "blockMin": 255, "airMin": 234, "planMin": 265,
     "landingFpm": -455, "landingG": 2.09, "bounces": 0, "landingRwy": "07", "landingPastM": 429, "landingOffM": -4.9, "landingPitch": 3.7,
     "dly": {"min": 5}},
    {"id": "volanta-x", "source": "volanta", "date": "2026-10-02", "depZ": "22:20", "cs": "ACAT179X", "dep": "TTPP", "dest": "CYUL",
     "ac": "A321-200", "out": "22:20", "in": "03:49", "blockMin": 328, "landingFpm": -393, "punctuality": "Delayed, late"}]
r = app.sync_storage(d, [{"k": "ac.flown", "v": json.dumps(flown), "t": 1}])
check("test logbook stored", r.get("ok"), True)
r = app.export_logbook(d, out)
check("export ok, 2 rows", (r["ok"], r["rows"], r["file"]), (True, 2, out))
raw = open(out, "rb").read()
check("UTF-8 with BOM, CRLF lines", (raw[:3], raw.count(b"\r\n")), (b"\xef\xbb\xbf", 3))
rows = list(csv.reader(open(out, encoding="utf-8-sig", newline="")))
check("header", rows[0], [c for c, _ in app.LOGBOOK_COLS])
h = rows[0]
a = dict(zip(h, rows[1])); b = dict(zip(h, rows[2]))
check("own flight values", [a[k] for k in ("date", "out_utc", "in_utc", "callsign", "flight", "from", "to", "block_min", "landing_fpm", "landing_g", "runway", "past_threshold_m", "centreline_offset_m", "source")],
      ["2026-12-06", "19:59", "00:13", "ACAX79B", "790", "CYYZ", "MZBZ", "255", "-455", "2.09", "07", "429", "-4.9", "dispatcher"])
check("Volanta flight: empty cells for what it lacks, comma inside quotes kept", [b["flight"], b["off_utc"], b["punctuality"], b["source"]], ["", "", "Delayed, late", "volanta"])
check("no temporary file left", os.path.exists(out + ".tmp"), False)
r = app.export_logbook(d, os.path.join(d, "missing-folder", "x.csv"))
check("unwritable path: ok False, error named", (r["ok"], "cannot write" in r.get("error", "")), (False, True))
print(f"{len(passes)} passed, {len(fails)} failed"); print("FAILURES" if fails else "ALL PASS")
sys.exit(1 if fails else 0)
