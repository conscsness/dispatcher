"""Weather for Dispatcher company messages: aviationweather.gov data API (free, no key).

Flight categories (FAA bands, by ceiling = lowest BKN/OVC/VV and visibility):
  VFR  ceiling > 3000 ft and visibility > 5 SM
  MVFR ceiling 1000-3000 ft or visibility 3-5 SM
  IFR  ceiling 500-999 ft or visibility 1 to <3 SM
  LIFR ceiling < 500 ft or visibility < 1 SM
CAT I minimums used for the diversion advisory: ceiling 200 ft, visibility 1/2 SM (RVR 2600 ft).
A321 crosswind: 38 kt including gusts (Airbus maximum demonstrated), on the best runway.
"""
import json, math, re, time, urllib.parse, urllib.request

API = "https://aviationweather.gov/api/data/"
CATS = ["VFR", "MVFR", "IFR", "LIFR"]
XWIND_LIMIT_KT = 38
CAT1_CEIL_FT, CAT1_VIS_SM = 200, 0.5


def fetch(kind, ids, timeout=15):
    """kind 'metar' or 'taf'; returns {icao: record}. Raises on network trouble."""
    q = urllib.parse.urlencode({"ids": ",".join(ids), "format": "json"})
    req = urllib.request.Request(API + kind + "?" + q, headers={"User-Agent": "Dispatcher/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read(400000)
    data = json.loads(body or b"[]") if body.strip() else []
    out = {}
    for rec in data if isinstance(data, list) else []:
        icao = str(rec.get("icaoId") or "").upper()
        if icao and icao not in out:                 # newest first in the API's answer
            out[icao] = rec
    return out


def vis_sm(v):
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().upper().replace("SM", "")
    plus = s.endswith("+")
    s = s.rstrip("+")
    try:
        if " " in s:                                  # "1 1/2"
            a, b = s.split(" ", 1); n, d = b.split("/"); return float(a) + float(n) / float(d)
        if "/" in s:
            n, d = s.split("/"); return float(n) / float(d)
        return float(s) + (0.01 if plus else 0)
    except ValueError:
        return None


def ceiling_ft(rec):
    vv = rec.get("vertVis")
    best = None
    for c in rec.get("clouds") or []:
        if str(c.get("cover") or "").upper() in ("BKN", "OVC", "OVX", "VV") and c.get("base") is not None:
            best = c["base"] if best is None else min(best, c["base"])
    if vv not in (None, ""):
        try:
            v = float(vv) * (100 if float(vv) < 100 else 1)
            best = v if best is None else min(best, v)
        except (TypeError, ValueError):
            pass
    return best


def category(ceil, vis):
    c = 0
    if ceil is not None:
        c = 3 if ceil < 500 else 2 if ceil < 1000 else 1 if ceil <= 3000 else 0
    v = 0
    if vis is not None:
        v = 3 if vis < 1 else 2 if vis < 3 else 1 if vis <= 5 else 0
    return CATS[max(c, v)]


def worse(a, b):
    """True when category a is worse than b."""
    return a in CATS and b in CATS and CATS.index(a) > CATS.index(b)


def wind(rec):
    d = rec.get("wdir")
    d = None if d in (None, "", "VRB") or isinstance(d, str) else float(d)
    return d, float(rec.get("wspd") or 0), float(rec.get("wgst") or 0)


def best_crosswind(rec, runways):
    """Smallest crosswind (kt, gust included) over the runways; None if unknown."""
    if not runways:
        return None
    d, spd, gst = wind(rec)
    peak = max(spd, gst)
    if d is None:
        return peak if peak >= 3 else 0.0            # variable: assume the worst
    return min(abs(peak * math.sin(math.radians(d - h))) for _, h in runways)


def summary(rec, runways=None):
    ceil, vis = ceiling_ft(rec), vis_sm(rec.get("visib"))
    d, spd, gst = wind(rec)
    return {"cat": rec.get("fltCat") if rec.get("fltCat") in CATS else category(ceil, vis),
            "ceil": ceil, "vis": vis, "wdir": d, "wspd": spd, "wgst": gst,
            "xwind": best_crosswind(rec, runways or []), "raw": rec.get("rawOb") or rec.get("rawTAF") or "",
            "time": rec.get("obsTime")}


def taf_worst(rec, t0, t1):
    """Worst category forecast between t0 and t1 (epoch), TEMPO/PROB periods included."""
    worst = None
    for f in rec.get("fcsts") or []:
        a, b = f.get("timeFrom") or 0, f.get("timeTo") or 0
        if b < t0 or a > t1:
            continue
        cat = category(ceiling_ft(f), vis_sm(f.get("visib")))
        if worst is None or worse(cat, worst):
            worst = cat
    return worst


def taf_issue(rec):
    return str(rec.get("issueTime") or "")


def is_amendment(rec):
    return str(rec.get("rawTAF") or "").upper().startswith(("TAF AMD", "TAF COR"))


def below_cat1(s):
    return (s["ceil"] is not None and s["ceil"] < CAT1_CEIL_FT) or (s["vis"] is not None and s["vis"] < CAT1_VIS_SM)


def closed(raw, plan_rwy=None):
    """Airport or the planned runway reported closed in the METAR."""
    t = " " + str(raw or "").upper() + " "
    if re.search(r"\b(AD|AP|AERODROME|AIRPORT)\s+CLSD\b", t):
        return "AIRPORT CLOSED"
    if plan_rwy:
        r = re.escape(str(plan_rwy).upper().lstrip("0"))
        if re.search(r"\bRWY\s*0?" + r + r"(/\d{1,2}[LRC]?)?\s+CLSD\b", t):
            return f"RWY {plan_rwy} CLOSED"
    return None


def short(s):
    """One-row summary: 'IFR 400FT 3/4SM 27015G28'."""
    bits = [s["cat"]]
    if s["ceil"] is not None:
        bits.append(f"{int(s['ceil'])}FT")
    if s["vis"] is not None:
        v = s["vis"]
        bits.append(f"{v:g}SM" if v >= 1 else ("3/4SM" if v >= 0.75 else "1/2SM" if v >= 0.5 else "1/4SM"))
    return " ".join(bits)


def wind_str(s):
    d = "VRB" if s["wdir"] is None else f"{int(s['wdir']):03d}"
    w = f"{d}{int(s['wspd']):02d}"
    if s["wgst"]:
        w += f"G{int(s['wgst']):02d}"
    return w + "KT"
