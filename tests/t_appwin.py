"""Tests for the app window logic in Dispatcher.pyw (AppApi, geometry, fallback checks).
No window is opened: a fake window object stands in for pywebview's. TEMP files only.
Run:  python tests/t_appwin.py
"""
import importlib.machinery, importlib.util, json, os, sys, tempfile, webbrowser
sys.dont_write_bytecode = True
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
loader = importlib.machinery.SourceFileLoader("dispatcher", os.path.join(APP, "Dispatcher.pyw"))
spec = importlib.util.spec_from_loader("dispatcher", loader)
app = importlib.util.module_from_spec(spec); loader.exec_module(app)   # main() is not run

fails, passes = [], []
def check(name, got, want):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + name + f": {got!r}" + ("" if ok else f"  (want {want!r})"))
    (passes if ok else fails).append(name)

class FakeWin:
    """Like pywebview's Window: maximize/restore change the size and fire resize tracking."""
    def __init__(self, api):
        self.api, self.width, self.height, self.x, self.y, self.calls = api, 1500, 950, 200, 80, []
        self._normal = None
    def maximize(self):
        self.calls.append("maximize"); self._normal = (self.width, self.height, self.x, self.y)
        self.width, self.height, self.x, self.y = 2560, 1048, 0, 0
        self.api._track()                                  # pywebview fires resized/moved here
    def restore(self):
        self.calls.append("restore"); self.width, self.height, self.x, self.y = self._normal
        self.api._track()
    def minimize(self): self.calls.append("minimize")
    def destroy(self): self.calls.append("destroy")
    def resize(self, w, h): self.calls.append(("resize", w, h)); self.width, self.height = w, h

tmp = tempfile.mkdtemp(prefix="acapp_")
app.APP_GEOMETRY = os.path.join(tmp, "app_window.json")
app.DATA_DIR = tmp
app.log = lambda m: None                                  # nothing into the real log
api = app.AppApi(); win = FakeWin(api); api._win = win
api._fit_maximized = lambda: None                         # needs the real WinForms form

check("not maximized at start", api.is_maximized(), False)
check("maximize", (api.toggle_maximize(), win.calls[-1]), (True, "maximize"))
check("normal size kept while maximized (not the maximized size)", api._normal, {"width": 1500, "height": 950, "x": 200, "y": 80})
api._save()
saved = json.load(open(app.APP_GEOMETRY, encoding="utf-8"))
check("saved: normal size and position, plus maximized", saved, {"width": 1500, "height": 950, "x": 200, "y": 80, "maximized": True})
check("restore", (api.toggle_maximize(), win.calls[-1], (win.width, win.height)), (False, "restore", (1500, 950)))
check("resize from the page while normal", (api.resize_to(1700, 980), win.calls[-1]), (True, ("resize", 1700, 980)))
check("resize never below the minimum", (api.resize_to(300, 200), win.calls[-1]), (True, ("resize", 900, 600)))
api.toggle_maximize(); n = len(win.calls); api.resize_to(1800, 1000)
check("no resize while maximized", len(win.calls), n)
api.toggle_maximize()
api.minimize(); check("minimize", win.calls[-1], "minimize")
api.close(); check("close", win.calls[-1], "destroy")

# geometry: a saved position that is still on a screen is used, an off-screen one is not
vx, vy = app.user32.GetSystemMetrics(76), app.user32.GetSystemMetrics(77)
json.dump({"width": 1500, "height": 950, "x": vx + 50, "y": vy + 50, "maximized": False}, open(app.APP_GEOMETRY, "w"))
check("geometry on screen: used", (app.load_geometry() or {}).get("width"), 1500)
json.dump({"width": 1500, "height": 950, "x": vx + 99999, "y": 50, "maximized": False}, open(app.APP_GEOMETRY, "w"))
check("geometry off every screen: ignored (default size used)", app.load_geometry(), None)
json.dump({"width": 300, "height": 200, "x": vx + 10, "y": vy + 10}, open(app.APP_GEOMETRY, "w"))
check("geometry below the minimum size: ignored", app.load_geometry(), None)
open(app.APP_GEOMETRY, "w").write("not json")
check("damaged geometry file: ignored", app.load_geometry(), None)

# SimBrief opens in the default browser; nothing else can be opened from the page
opened = []
real_open = webbrowser.open
webbrowser.open = lambda u: opened.append(u) or True
check("SimBrief dispatch page opens", api.open_external("https://dispatch.simbrief.com/options/custom?orig=CYOW"), True)
check("SimBrief home opens", api.open_external("https://www.simbrief.com/home/"), True)
check("other sites refused", (api.open_external("https://example.com/"), api.open_external("http://dispatch.simbrief.com/")), (False, False))
check("a look-alike host is refused", api.open_external("https://simbrief.com.evil.example/"), False)
check("only the SimBrief pages were opened", len(opened), 2)
webbrowser.open = real_open

# fallback checks
check("WebView2 runtime found on this PC", bool(app.webview2_runtime()), True)
check("app window available here (pywebview + WebView2)", app.app_window_problem(), None)
check("the flag is on", app.APP_WINDOW, True)
check("the window finder knows both window kinds",
      ("Chrome_WidgetWin_1" in open(os.path.join(APP, "Dispatcher.pyw"), encoding="utf-8").read(),
       'startswith("WindowsForms10.")' in open(os.path.join(APP, "Dispatcher.pyw"), encoding="utf-8").read()), (True, True))

print(f"{len(passes)} passed, {len(fails)} failed" + (f": {fails}" if fails else ""))
print("ALL PASS" if not fails else "FAILURES")
sys.exit(1 if fails else 0)
