"""The flight number carries the installation's own two letters everywhere, never a fixed airline's.
Run:  python tests/t_flightno.py"""
import os, sys, calendar
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__)); APP = os.path.dirname(HERE); sys.path.insert(0, APP)
import acars  # noqa: E402
passes, fails = [], []
def check(name, got, want=True):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + name + f": {got!r}"[:240] + ("" if ok else f"  (want {want!r})"))
    (passes if ok else fails).append(name)

NOW = calendar.timegm((2026, 12, 13, 17, 33, 20))
F = {"id": "R1", "flt": "441", "cs": "YADT44W", "dep": "CYYZ", "dest": "CYQG", "ac": "DH8D", "acName": "Dash 8-400",
     "blockMin": 53, "pax": 61, "cap": 78, "filed": True, "std": NOW + 3600, "schedOut": NOW + 3600}
first = lambda t: t.split("\n")[0]
check("1 the two letters come from the release's own callsign",
      [acars.fno({"cs": c, "flt": n}) for c, n in (("YADT44W", "441"), ("ACAT41C", "973"), ("", "12"), ("N123AB", "7"))], ["YA441", "AC973", "12", "7"])
check("2 release", first(acars.telex_release(F, NOW)).startswith("YA441 DISPATCH RELEASE"), True)
check("3 delay, gate, next leg, answer", [first(t)[:5] for t in (acars.telex_delay(F, NOW, NOW + 900, NOW), acars.telex_gate(F, "GATE 12", NOW, NOW),
      acars.telex_next(F, dict(F, std=NOW), NOW), acars.telex_ack(F, "WX", [], NOW))], ["YA441"] * 4)
check("4 the next leg's own row", [r for r in acars.next_rows(dict(F, cs="YADW44T", flt="448", std=NOW)) if r.startswith("FLT")], ["FLT................YA448"])
src = "".join(open(os.path.join(APP, n), encoding="utf-8").read() for n in ("acars.py", "Dispatcher.pyw", "index.html"))
check("5 no fixed airline prefix is left in the program", [x for x in ('f"AC{', "'AC' +", '"AC" +') if x in src], [])
print(f"{len(passes)} passed, {len(fails)} failed"); print("ALL PASS" if not fails else "FAILURES"); sys.exit(1 if fails else 0)
