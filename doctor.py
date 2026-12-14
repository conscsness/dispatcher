"""Troubleshooter: one ordered list of checks, from the program itself to the last message.

run(c) is a pure function: the facts go in as a dict (Dispatcher.pyw collects them), the checks come out in
the order a pilot has to solve them. Each check is
    {"id", "name", "st", "say", "steps": [...], "fix": {"id", "label"} or None, "alt": [...]}
alt: the way by hand, shown when the fix did not help.
st: "ok"    works
    "bad"   does not work: a fix the program can apply (fix), or steps for the pilot (steps)
    "tip"   works, but something better is possible
    "wait"  nothing wrong, its turn has not come
A check that depends on a broken one before it is "wait", so there is always exactly one next thing to do.
Nothing is changed here. FIXES lists the only changes the program may make, each one after a click.
"""
FIXES = ("dir", "port", "plugin_on", "plugin_put", "boardHold", "mcduTx", "twoway", "link", "callsign",
         "page_ofp", "page_fms")          # page_*: done by the page itself
NAMES = {"A333": "A330-300", "A321": "A321-200", "A21N": "A321XLR", "DH8D": "Q400"}
SAME = ({"A321", "A21N"}, {"A333", "A330"})      # one X-Plane model stands for both


def same_type(want, have):
    return want == have or any(want in s and have in s for s in SAME)


def old_xplane(v):
    """X-Plane before 12.1.4 has no web interface Dispatcher can use (developer.x-plane.com: Web API v2 came with 12.1.4)."""
    try:
        n = tuple(int(x) for x in str(v).split(".")[:3])
    except ValueError:
        return False
    return len(n) >= 2 and n[0] == 12 and (n + (0,))[:3] < (12, 1, 4)


def run(c):
    out = []

    def add(i, name, st, say, steps=(), fix=None, alt=()):
        out.append({"id": i, "name": name, "st": st, "say": say, "steps": list(steps), "alt": list(alt),
                    "fix": {"id": fix[0], "label": fix[1]} if fix else None})

    f, state, feats = c.get("flight") or {}, c.get("state"), c.get("features") or {}
    phase = c.get("phase")
    up, left = state == "connected", phase in ("out", "off", "on", "in")     # left: off the gate, too late to plan
    wait_sim = "Checked when X-Plane runs with a flight loaded"

    # 1. the program
    if c.get("stale"):
        add("app", "Dispatcher", "bad", "It was updated while running. The old version is still active.",
            ["Close Dispatcher.", "Open it again."])
    elif not c.get("dataOk", True):
        add("app", "Dispatcher", "bad", "It cannot save in its data folder: " + str(c.get("data")),
            ["Check that the drive is not full.", "Check that you may write in that folder.",
             "Close Dispatcher and open it again."])
    elif c.get("win") and c.get("windowFailed") and not c.get("installed"):
        # started straight from the downloaded folder: Windows blocks parts of a download until it is installed
        add("app", "Dispatcher", "tip", "Running in a browser window: its own window could not open from the downloaded folder.",
            ["Close Dispatcher.", "In the Dispatcher folder, double-click Install. It installs Dispatcher for your user.",
             "Start Dispatcher from the Desktop or the Start menu."])
    elif c.get("win") and c.get("windowFailed"):
        add("app", "Dispatcher", "tip", "Running in a browser window: its own window could not open.",
            ["Close Dispatcher and open it again.", "Still a browser window: install Dispatcher again with its Setup file. Your logbook and settings stay."])
    else:
        add("app", "Dispatcher", "ok", "Running, data is saved")
    fc = c.get("files")
    if fc and (fc.get("missing") or fc.get("changed")):
        bad = (fc.get("missing") or []) + (fc.get("changed") or [])
        add("files", "Program files", "bad", f"{len(bad)} of the program's files are missing or damaged: " + ", ".join(bad[:5]) +
            (" and more" if len(bad) > 5 else "") + ".",
            ["Download Dispatcher again from its release page.", "Windows: run the Setup file. Linux: extract the zip over this folder and run sh install.sh.",
             "Your logbook and settings stay."])
    elif fc:
        add("files", "Program files", "ok", f"All present and unchanged (version {fc.get('version')})")
    rep = c.get("repairs") or []
    if rep:
        add("rep", "Repaired by itself", "ok", "; ".join(r["what"] + " " + r["say"] for r in rep[-3:]))

    # 2. X-Plane's folder
    if c.get("dirOk"):
        add("dir", "X-Plane folder", "ok", str(c.get("dir")))
    elif c.get("found"):
        add("dir", "X-Plane folder", "bad", "The folder in Settings has no X-Plane. One was found in " + c["found"] + ".",
            fix=("dir", "Use this folder"),
            alt=["Open Settings, then X-Plane 12 connection.", "Empty the folder field. Click Save."])
    else:
        add("dir", "X-Plane folder", "bad", "X-Plane 12 was not found on this computer.",
            ["Open Settings, then X-Plane 12 connection.", "Enter the folder that holds the X-Plane program.", "Click Save."])

    # 3. running and answering
    plug = c.get("plugin") or {}
    have = plug.get("file") in ("ok", "old")
    if state in ("not_running", None):
        add("xp", "X-Plane", "wait", "Not running. Start X-Plane when you are ready to fly.")
    elif up or state == "no_flight":
        add("xp", "X-Plane", "ok", "Connected" + (", " + str(c["version"]) if c.get("version") else "") +
            (", through the plugin" if plug.get("live") else ", through its web server"))
    elif have and plug.get("on") is False:
        add("xp", "X-Plane", "bad", "X-Plane does not answer. The plugin is installed but switched off here.",
            fix=("plugin_on", "Switch the plugin on"),
            alt=["Open Settings, then X-Plane 12 connection.", "Tick Use the plugin when it is running.", "Restart X-Plane."])
    elif state == "api_off" and c.get("otherPort"):
        add("xp", "X-Plane", "bad", f"Nothing answers on port {c.get('port')}. X-Plane answers on port {c['otherPort']}.",
            fix=("port", f"Use port {c['otherPort']}"),
            alt=["Open Settings, then X-Plane 12 connection.", f"Type {c['otherPort']} as web server port. Click Save."])
    elif state == "api_off" and old_xplane(c.get("version")):
        add("xp", "X-Plane", "bad", f"This X-Plane is version {c['version']}. Dispatcher needs X-Plane 12.1.4 or later.",
            ["Update X-Plane: start its installer and choose Update X-Plane, or let Steam update it.", "Start X-Plane again."])
    else:
        add("xp", "X-Plane", "bad", "X-Plane refuses the connection." if state == "blocked"
            else f"X-Plane runs, but does not answer on port {c.get('port')}.",
            ["In X-Plane, open Settings, then Network.", 'Untick "Disable incoming traffic".',
             "Click Done. Wait ten seconds.", "Still no answer: restart X-Plane."])
    alive = up or state == "no_flight"

    # 4. the plugin
    running = state not in ("not_running", None)
    if not c.get("dirOk"):
        add("plug", "Plugin", "wait", "Checked when the X-Plane folder is known")
    elif plug.get("file") == "none":
        add("plug", "Plugin", "tip", "The plugin files are missing from the Dispatcher folder. The web server is used.",
            ["Copy the folder named plugin again from your Dispatcher download."])
    elif plug.get("file") in ("absent", "old"):
        word = "Install" if plug["file"] == "absent" else "Update"
        add("plug", "Plugin", "tip", ("Not installed. The window in X-Plane needs it." if word == "Install"
            else "The installed plugin is not the one that belongs to this version.") +
            (f" Dispatcher could not put it there by itself: {c['pluginWhy']}." if c.get("pluginWhy") and not running else ""),
            ["Close X-Plane.", f"Come back here and click {word}.", "Start X-Plane again."] if running else [],
            None if running else ("plugin_put", word))
    elif plug.get("on") is False:
        add("plug", "Plugin", "tip", "Installed, but switched off here. The web server is used.",
            fix=None if not alive and running else ("plugin_on", "Switch it on"))
    elif plug.get("live") or not running:
        add("plug", "Plugin", "ok", "Connected" if plug.get("live") else "Installed, starts with X-Plane")
    else:
        add("plug", "Plugin", "tip" if alive else "bad", "Installed, but not connected.",
            ["In X-Plane, open Plugins, then Plugin Admin.", "Tick Dispatcher as enabled.",
             "Not in the list: restart X-Plane."])

    # 5. the flight in X-Plane
    if up:
        add("load", "Flight in X-Plane", "ok", "Loaded" + (", " + c["icao"] if c.get("icao") else ""))
    elif state == "no_flight":
        add("load", "Flight in X-Plane", "wait", "X-Plane is in its menu. Start a flight.")
    else:
        add("load", "Flight in X-Plane", "wait", "Comes after X-Plane")

    # 6. the release, the aircraft, the place
    if not f:
        add("rel", "Release", "wait", "None open. Request a dispatch release.")
    else:
        add("rel", "Release", "ok", f"{f.get('cs')}, {f.get('dep')} to {f.get('dest')}")
    ac, icao = str(f.get("ac") or ""), str(c.get("icao") or "").upper()
    want = f.get("acName") or NAMES.get(ac, ac)
    ac_ok = True
    if not (f and up):
        add("ac", "Aircraft", "wait", "Checked with a release open and a flight loaded")
    elif not icao or not ac or same_type(ac, icao):
        add("ac", "Aircraft", "ok", "Matches the release" if icao else "X-Plane does not name its type")
    elif left:
        add("ac", "Aircraft", "tip", f"The release is for the {want}. You fly {icao}.")
    else:
        ac_ok = False
        add("ac", "Aircraft", "bad", f"The release is for the {want}. X-Plane has {icao} loaded.",
            [f"In X-Plane, load the {want}.",
             "To keep this aircraft instead: click Change flight on the release, then request a new one."])
    nm = c.get("depNm")
    if left and f and up:
        add("pos", "Position", "ok", "Flight complete" if phase == "in" else "Under way")
    elif not (f and up) or nm is None:
        add("pos", "Position", "wait", "Checked with a release open and a flight loaded")
    elif nm <= 5:
        add("pos", "Position", "ok", f"At {f.get('dep')}")
    else:
        add("pos", "Position", "bad", f"The aircraft is {round(nm):,} NM from {f.get('dep')}.",
            [f"In X-Plane, start the flight at {f.get('dep')}.",
             "To leave from where you are instead: click Change flight, then Use my position."])

    # 7. the times
    live = c.get("live") or {}
    if not (f and up):
        add("time", "OUT OFF ON IN", "wait", "Start with a release open and a flight loaded")
    elif phase == "in":
        add("time", "OUT OFF ON IN", "ok", "Complete")
    elif live.get("crashed"):
        add("time", "OUT OFF ON IN", "bad", "The aircraft has crashed. Times have stopped.",
            ["In X-Plane, start the flight again."])
    elif live.get("replay"):
        add("time", "OUT OFF ON IN", "bad", "X-Plane shows a replay. No times are logged.", ["Close the replay in X-Plane."])
    elif live.get("gated"):
        add("time", "OUT OFF ON IN", "tip", "OUT waits until SimLoad Manager has finished boarding.",
            ["Finish boarding in SimLoad Manager.", "Not boarding this flight: use the button."],
            ("boardHold", "Log OUT without boarding"))
    elif live.get("paused"):
        add("time", "OUT OFF ON IN", "wait", "X-Plane is paused")
    else:
        add("time", "OUT OFF ON IN", "ok", {"out": "OUT is logged", "off": "OFF is logged", "on": "ON is logged"}
            .get(phase, "Ready. OUT logs when you move"))

    # 8. the flight plan
    o = c.get("ofp")                                        # from the page: filed, none, other, error
    if not f:
        add("plan", "Flight plan", "wait", "Comes after the release")
    elif o == "filed":
        add("plan", "Flight plan", "ok", "Filed in SimBrief for this flight")
    elif left:
        add("plan", "Flight plan", "tip", "This flight left without a SimBrief plan.")
    elif o == "error":
        add("plan", "Flight plan", "bad", "SimBrief does not answer.",
            ["Check your internet connection.", "Open Settings, then SimBrief link. Check your SimBrief username.",
             "Then use the button."], ("page_ofp", "Fetch again"))
    elif o == "other":
        add("plan", "Flight plan", "wait", "Your latest SimBrief plan is for another flight. Click File in SimBrief, then Generate.",
            fix=("page_ofp", "Fetch again"))
    else:
        add("plan", "Flight plan", "wait", "Not filed yet. Click File in SimBrief.")
    if not (f and o == "filed"):
        add("fms", "Plan for the aircraft", "wait", "Comes after the flight plan")
    elif not c.get("dirOk"):
        add("fms", "Plan for the aircraft", "wait", "Checked when the X-Plane folder is known")
    elif not c.get("fmsDir"):
        add("fms", "Plan for the aircraft", "bad", "No flight plan has been saved into X-Plane yet.",
            ["Click Save it now. Dispatcher makes the folder and saves the plan."], fix=("page_fms", "Save it now"))
    elif c.get("fmsFile"):
        add("fms", "Plan for the aircraft", "ok", c["fmsFile"] + " is in X-Plane")
    elif left:
        add("fms", "Plan for the aircraft", "wait", "No plan was saved for this flight")
    else:
        add("fms", "Plan for the aircraft", "bad", "The plan has not been saved in X-Plane.", fix=("page_fms", "Save it now"),
            alt=["In SimBrief, open the plan's downloads.", "Download the X-Plane 11/12 file.",
                 "Put it in X-Plane's folder Output, FMS plans."])

    # 9. company messages
    why = c.get("deskWhy")
    cs = str(f.get("cs") or "").upper()
    flt_steps = ["In the MCDU, open INIT.", f"Type {cs} in FLT NBR.", "Wait ten seconds."]
    if not f:
        add("msg", "Company messages", "wait", "Start with a release open")
    elif not feats.get("mcduTx", True):
        add("msg", "Company messages", "tip", "Sending to the MCDU is switched off. Messages stay on this page.",
            fix=("mcduTx", "Switch it on"),
            alt=["Open Settings, then MCDU and company messages.", "Tick Send messages to the MCDU."])
    elif why == "aircraft" and c.get("canLink"):
        add("msg", "Company messages", "tip", "The MCDU link is switched off for this aircraft.", fix=("link", "Switch it on"),
            alt=["Open Settings, then MCDU and company messages.", "Under MCDU link by aircraft, tick this aircraft."])
    elif why == "aircraft":
        add("msg", "Company messages", "ok", "This aircraft has no company datalink. Messages show on this page")
    elif why == "logon":
        add("msg", "Company messages", "bad" if c.get("logonSaved") else "tip", "The saved Hoppie logon code cannot be read on this computer."
            if c.get("logonSaved") else "No Hoppie logon code. Messages stay on this page.",
            ([] if c.get("logonSaved") else ["Get a free logon code on hoppie.nl."]) +
            ["Open Settings, then Hoppie logon.", "Paste the code. Click Save.", "Enter the same code in the aircraft."])
    elif not up or not ac_ok:
        add("msg", "Company messages", "wait", wait_sim if not up else "Comes after the aircraft")
    elif c.get("callsignSrc") == "toliss" and not c.get("toliss"):
        add("msg", "Company messages", "bad", "Settings take the callsign from a ToLiss. None is loaded.",
            fix=("callsign", "Find the callsign automatically"),
            alt=["Open Settings, then MCDU and company messages.", "Set the aircraft's callsign to Automatic."])
    elif not c.get("callsign"):
        add("msg", "Company messages", "wait" if phase == "gate" else "bad",
            "The aircraft has no flight number yet. " + "Type " + cs + " on the INIT page of the MCDU."
            if phase == "gate" else "The aircraft has no flight number.", [] if phase == "gate" else flt_steps)
    elif str(c["callsign"]).upper() != cs:
        add("msg", "Company messages", "bad", f"The aircraft says {c['callsign']}. The release says {cs}.", flt_steps)
    elif c.get("online") is False:
        add("msg", "Company messages", "bad", cs + " is not logged on to Hoppie.",
            ["Check that the aircraft has electrical power.", "Check that the same logon code is in the aircraft.",
             "Wait one minute."])
    else:
        add("msg", "Company messages", "ok", cs + (" is online" if c.get("online") else ", checked before each message"))
    if f and not why and feats.get("mcduTx", True) and not feats.get("twoway", True):
        add("ask", "Requests from the MCDU", "tip", "Receiving is switched off.", fix=("twoway", "Switch it on"),
            alt=["Open Settings, then MCDU and company messages.", "Tick Receive requests from the MCDU."])

    # 10. weather
    if up and c.get("weather") in (0, 2):
        add("wx", "Weather", "tip", "X-Plane flies preset weather. Company weather messages report the real weather.",
            ["In X-Plane, open Flight Configuration, then Weather.", "Choose real weather."])
    return out


def first(checks):
    """The one thing to do now: the first broken check, or None."""
    return next((q for q in checks if q["st"] == "bad"), None)
