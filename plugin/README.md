# Dispatcher plugin for X-Plane 12

One folder for Windows and Linux (64-bit): `Dispatcher/win_x64/Dispatcher.xpl` and `Dispatcher/lin_x64/Dispatcher.xpl`.

**Install:** Dispatcher installs it by itself: Settings, "X-Plane 12 connection", Install (with X-Plane closed).
Or copy the folder `Dispatcher` to `X-Plane 12/Resources/plugins/`. **Remove:** the Remove button there, or take the folder out.

**In X-Plane:** menu Plugins, Dispatcher. Commands for keys and buttons: `dispatcher/window`, `dispatcher/open`,
`dispatcher/ask_weather`, `dispatcher/ask_stand`, `dispatcher/ask_next`.

**For other plugins** (read only, empty while Dispatcher is not connected): `dispatcher/flight/number`, `.../callsign`,
`.../origin`, `.../destination`, `.../alternate`, `.../aircraft`, `.../stand`, `.../phase` (gate, out, off, on, in),
`dispatcher/message/text`, `dispatcher/message/header` (byte datarefs), `dispatcher/connected` (int).
`dispatcher/inbox` (byte, writable): write a whole message (offset 0, up to 400 characters) and the pilot sees it in
Dispatcher and in this window; at most one a second.

**What it does**
- Reads the datarefs Dispatcher asks for, ten times a second, and sends what changed to the program on this PC (127.0.0.1). It opens no port and never contacts the internet.
- Measures each landing frame by frame into `Output/acd_touchdowns.jsonl`, also when Dispatcher is closed.
- Shows the flight, OUT OFF ON IN, the last company message and the request buttons.
- A330: gives this leg's `.fms` plan to X-Plane's FMS, on the ground only, when you press the button (X-Plane 12.1 or later).
- Writes one dataref only, `trafficglobal/user_parking` (the stand reservation), and no `sim/` dataref.

**Build:** `python build.py <SDK folder>` (needs `pip install ziglang==0.17.1` and the X-Plane SDK 4.x). Test: `tests/t_plugin.py`.

Uses the X-Plane SDK, copyright (c) 2008 Sandy Barbour and Ben Supnik; licence in `SDK_license.txt`.
