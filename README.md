# Dispatcher for X-Plane 12 — Canadian edition

An airline dispatch office on your desktop: dispatch releases, SimBrief filing, flight following (OUT/OFF/ON/IN),
company messages to the MCDU over Hoppie's ACARS, a taxi map with X-Plane ATC's route, a route map on a globe and
a logbook. Windows and Linux.

**Canadian edition:** the flights are on a Canadian airline network (Canada, the United States and beyond), flown with
the A330-300, A321, A321XLR and Dash 8-400.

**Download:** [Releases](https://github.com/conscsness/dispatcher/releases/latest). Windows: `Dispatcher-…-Setup.exe`.
Linux: the Linux zip, then `sh install.sh`. Free, non-commercial, not affiliated with any airline. For flight simulation only.

Users: see [README.txt](README.txt). Other programs and plugins: see [INTEGRATION.md](INTEGRATION.md).

## Layout

| Path | What |
|---|---|
| `Dispatcher.pyw` | the program: local web server, window, X-Plane link |
| `index.html` | the whole interface (one page) |
| `acars.py`, `wx.py` | company messages, Hoppie, weather |
| `xplink.py`, `pluglink.py`, `taximap.py` | X-Plane: folders, plugin link, airports and ATC taxi routes |
| `doctor.py`, `selfcheck.py` | troubleshooter, self-check and self-repair |
| `update.py`, `updater.py`, `ed25519.py`, `update.json` | the daily update check (reads `update.json` from this repository), the one-click update and the swap that puts it in place |
| `integrations.py` | the open channel for other programs (`/api/v1`) |
| `oans.py`, `oans_route.lua` | ATC's taxi route for the ToLiss OANS airport map |
| `plugin/` | the X-Plane plugin (C++, built with zig for Windows and Linux) |
| `launcher/`, `installer/` | `Dispatcher.exe` and the Windows installer (NSIS) |
| `setup.py`, `Install.cmd`, `install.sh` | installing from the zip packages |
| `build_release.py` | builds the release packages from checked downloads |
| `tests/` | tests |

## Run from source

Python 3.9 or later, `pip install pywebview` (on Windows also `pythonnet`), then `python Dispatcher.pyw`.

## Tests

    python tests/t_api.py            (each test file runs by itself)
    node tests/t_page.js

No network and no X-Plane are needed, except for `t_audit`, `t_position`, `t_taximap`, `t_crash_watch` and
`t_xplink`, which read a real X-Plane 12 folder given in the environment variable `ACD_XPLANE`, and `t_appwin`
(Windows only). `t_plugin` needs the stand-in host library from `tests/xplm_host` (`ACD_HOST_DLL`).

## Build the packages

    python plugin/build.py           (the plugin, both systems; needs `pip install ziglang`)
    python launcher/build.py         (Dispatcher.exe)
    python build_release.py <downloads folder> [output folder]

`build_release.py` names every download it needs with its SHA-256, fetches nothing, and stops if a needed module is
missing, or if an airline name or anything private is found. Put your own words to block, one per line, in
`private_words.txt` (not tracked).

## Licence

MIT, see [LICENSE](LICENSE). Third-party parts keep their own licences.
