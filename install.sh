#!/bin/sh
# Dispatcher on Linux: an entry in the applications menu. The program stays in this folder, nothing is downloaded.
#   sh install.sh            add the entry (again after moving the folder)
#   sh install.sh --remove   take it away (the program folder and your logbook and settings stay)
# Needs Python 3.9 or later (python3). Dispatcher opens in its own window when the system has a web view for
# Python; without one it opens in a Chrome / Chromium / Edge app window, else in the default browser.
#   Debian / Ubuntu:  sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-webkit2-4.1
#   other systems:    PyGObject with WebKit2GTK 4.1 (or 4.0) from your distribution's packages
set -eu
dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
entry="${XDG_DATA_HOME:-$HOME/.local/share}/applications/dispatcher.desktop"
if [ "${1:-}" = "--remove" ]; then
    rm -f -- "$entry"
    echo "Removed $entry"
    echo "The plugin in X-Plane is not removed by this: with X-Plane closed, delete X-Plane 12/Resources/plugins/Dispatcher."
    echo "The program folder ($dir) and your logbook and settings (${XDG_DATA_HOME:-$HOME/.local/share}/Dispatcher) stay."
    exit 0
fi
py=$(command -v python3) || { echo "python3 was not found. Install Python 3.9 or later, then run this again."; exit 1; }
"$py" -c 'import sys; sys.exit(sys.version_info < (3, 9))' || { echo "Python 3.9 or later is needed ($py is older)."; exit 1; }
case "$dir" in *[\"\`\$\\%]*) echo "Please move the folder: its path has a character that menu entries cannot hold"; exit 1;; esac
for f in Dispatcher.pyw index.html manifest.json vendor/webview/__init__.py plugin/Dispatcher/lin_x64/Dispatcher.xpl; do
    [ -f "$dir/$f" ] || { echo "This copy is not complete ($f is missing). Extract the whole zip file again."; exit 1; }
done
mkdir -p -- "$(dirname -- "$entry")"
cat > "$entry.tmp" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Dispatcher
Comment=Dispatch, flight following and company messages for X-Plane 12
Exec="$py" "$dir/Dispatcher.pyw"
Path=$dir
Icon=$dir/Dispatcher.png
Terminal=false
Categories=Game;Simulation;
DESKTOP
mv -f -- "$entry.tmp" "$entry"
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database -q "$(dirname -- "$entry")" 2>/dev/null || true
echo "Added Dispatcher to the applications menu."
view=$(cd "$dir" && "$py" -c '
import importlib.util as u
try:
    import gi
    for v in ("4.1", "4.0"):
        try:
            gi.require_version("WebKit2", v); print("WebKitGTK " + v); raise SystemExit
        except ValueError:
            pass
except ImportError:
    pass
for q in ("PyQt6", "PyQt5"):
    if u.find_spec(q) and u.find_spec(q + ".QtWebEngineWidgets"):
        print(q + " QtWebEngine"); raise SystemExit
' 2>/dev/null || true)
if [ -n "$view" ]; then
    echo "Its own window: yes ($view)."
else
    echo "Its own window: not yet - it opens in a browser window. For its own window (Debian / Ubuntu):"
    echo "  sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-webkit2-4.1"
fi
echo "Start Dispatcher from the applications menu. It finds X-Plane 12 by itself and puts its plugin into"
echo "X-Plane's Resources/plugins while X-Plane is closed (Settings > X-Plane 12 connection shows it)."
