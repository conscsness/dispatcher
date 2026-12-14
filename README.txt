DISPATCHER 1.0.2 for X-Plane 12 (Windows and Linux) - Canadian edition

Dispatch releases, SimBrief filing, flight following, company messages and a
logbook. It runs on this computer only.

Canadian edition: the flights are on a Canadian airline network (Canada, the
United States and beyond), with the A330-300, A321, A321XLR and Dash 8-400.

Not affiliated with any airline, and for the simulator only.


WHAT YOU NEED
- Windows 10 or 11 (64-bit), or Linux (64-bit) with Python 3.9 or later
- X-Plane 12. No add-ons are needed.
- A free SimBrief account, for flight plans


INSTALL ON WINDOWS
1. Double-click Dispatcher-1.0.2-Setup.exe and click Install.
   If Windows shows "Windows protected your PC": this program is not signed.
   Click "More info", then "Run anyway", if you trust where you got it.
   (From the zip file instead: right-click it, "Extract All...", then
   double-click Install in the extracted folder.)
2. Start Dispatcher from the Desktop or the Start menu.
3. The Set up window opens. Follow its six steps (see FIRST START below).

INSTALL ON LINUX
1. Extract the zip file where the program should stay, for example in your home folder.
2. In a terminal, in the extracted Dispatcher folder:   sh install.sh
   It adds Dispatcher to the applications menu and says whether it can open in
   its own window. If not, it shows the one command that makes it so (it then
   uses a browser window until you do).
3. Start Dispatcher from the applications menu.
4. The Set up window opens. Follow its six steps (see FIRST START below).


FIRST START: THE SET UP WINDOW
It opens by itself the first time, and later with the SET UP button at the top.
1. X-Plane 12      found by Dispatcher (X-Plane's own list of its folders, Steam)
2. Plugin          put into X-Plane by Dispatcher while X-Plane is closed
3. Pilot           your name, rank and home base
4. SimBrief        your SimBrief username or pilot ID (the account is free)
5. Hoppie          optional: company messages on the aircraft's MCDU
6. Airport map     optional: ATC's taxi route on the navigation display

HOPPIE (STEP 5)
Hoppie's ACARS is the free network that carries the messages to the MCDU.
Without it Dispatcher still works: the messages appear in Dispatcher and in
its window inside X-Plane (menu bar, Plugins, Dispatcher).
a. In Set up, click "Get a free code". On Hoppie's page enter your name and
   e-mail address. The logon code arrives by e-mail.
b. Paste the code in Set up and click Save.
c. Put the same code into the aircraft, once for each aircraft:
   X-Plane's own Airbus A330-300
     - In X-Plane's settings, enter your Hoppie logon code.
     - MCDU: COMM CONFIG must show HOPPIE.
     - MCDU: AOC MENU, FLT INIT: the flight number is the release's callsign.
     - Read messages on the third MCDU: ATSU DATALINK, AOC MENU, RCVD MSGS.
   ToLiss Airbus (A321, A321neo, A330-900 and the others)
     - Menu bar: Plugins, ToLiss, Open ISCS screen, Settings/Accounts page.
     - Paste the code into "Hoppie CPDLC Logon".
     - MCDU INIT page: FROM/TO, and the release's callsign as flight number.
     - Read messages: MCDU MENU, ATSU, AOC MENU, RECEIVED MESSAGES.
   Dash 8 Q400 (FlyJSim Q4XP) and any other aircraft
     - No company datalink in the cockpit: nothing to enter, no code needed.
     - Read the messages in Dispatcher (COMPANY ACARS) or in X-Plane:
       menu bar, Plugins, Dispatcher, Show or hide the window.
A code that is not used for about four months expires. Ask for a new one the
same way.

THE TAXI MAP AND THE ROUTE MAP
On the ground Dispatcher shows the airport with the taxi route X-Plane's ATC
gave you, with the next turn and runway crossings. After takeoff the same
place shows the route map on a globe. The button at the top right of the map
(ROUTE / AIRPORT) switches between them. Settings, "Route, taxi and ATC".

AIRPORT MAP ON THE NAVIGATION DISPLAY (STEP 6, OPTIONAL, WINDOWS)
If an aircraft has the free "ToLiss OANS" plugin, version 0.4.55, in its
plugins folder, Dispatcher adds ATC's taxi route to that plugin's airport map
on the navigation display. It does this by itself while X-Plane is closed and
keeps the plugin's original file beside it (map_engine.lua.orig-0.4.55).
Another version of that plugin is never changed. Open the airport map the way
the plugin describes (menu bar, Plugins, ToLiss OANS). Switch: Settings,
"Route, taxi and ATC", "ATC's taxi route on the aircraft's airport map (OANS)".

LANDING RATE
The plugin measures every touchdown. FlyWithLua is not needed and nothing is
put into its Scripts folder.

X-PLANE
Dispatcher finds X-Plane 12 by itself (X-Plane's own list of its folders, and
Steam libraries). Its plugin is put into X-Plane's Resources/plugins folder
automatically while X-Plane is closed, and kept up to date. Settings,
"X-Plane 12 connection" shows the folder and the plugin; choose another folder
there if you have more than one X-Plane 12. If you click Remove there, the
plugin is not put back until you click Install.


UPDATE
Once a day Dispatcher asks its own page on github.com whether a newer version
is there. If so, SOFTWARE UPDATE AVAILABLE shows beside the clock. Click it,
then Update now: Dispatcher downloads the new version, checks every file,
closes for a few seconds, puts the new version in place of the old one and
opens again. Windows and Linux alike. No old copy is left behind, and if
anything goes wrong the old version stays and says why.
Your logbook and settings stay. The plugin in X-Plane is updated by itself
the next time X-Plane is closed. Not while airborne: update after landing.
Every update is signed by the publisher and Dispatcher checks that signature
before a click can install anything. Without it you only get a link to the
release page.
Switch: Settings, "Look for a new version once a day".

REMOVE
Windows: Settings, Apps, Dispatcher, Uninstall. This also takes the plugin
out of X-Plane when X-Plane is closed.
Linux: sh install.sh --remove, then delete the program folder. Take the plugin
out first in Settings, "X-Plane 12 connection", Remove.
Your logbook and settings stay (see below). Delete that folder if you do not
want them.


WHERE YOUR FILES ARE
                   Windows                                Linux
Program            %LOCALAPPDATA%\Programs\Dispatcher     where you extracted it
Logbook, settings  %LOCALAPPDATA%\Dispatcher              ~/.local/share/Dispatcher
Logbook export     Documents\Dispatcher\logbook.csv       ~/Documents/Dispatcher/logbook.csv
                                                          (~/Dispatcher without a Documents folder)
Crash reports      %LOCALAPPDATA%\Dispatcher\crash_logs   (Windows only)
                   After an X-Plane crash Dispatcher copies X-Plane's logs and
                   Windows' own crash record for X-Plane there, to help find the
                   cause. Nothing is sent anywhere. Switch: Settings.


IF SOMETHING DOES NOT WORK
Dispatcher checks itself while it runs and repairs what cannot do harm by
itself: a damaged settings or logbook file is set aside and the newest good
copy taken, a missing or outdated plugin is put back while X-Plane is closed.
Click TROUBLESHOOT at the top of the window. It lists every check, what is
wrong, what was repaired, and a Fix button where one click fixes it. It also
says when any of the program's own files is missing or damaged.


OTHER PROGRAMS AND PLUGINS
Dispatcher has an open channel for other programs (ATC programs, virtual
airline clients, your own tools): a local web API and datarefs in X-Plane.
INTEGRATION.md describes it. Settings, "Other programs" shows its address and
switches the built-in links to SayIntentions.AI and VATSIM.

The licences of the parts used are in the folder "licences".
