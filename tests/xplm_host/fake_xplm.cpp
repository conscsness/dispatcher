// A stand-in for X-Plane's XPLM_64.dll, for tests/t_plugin.py only: datarefs are set by the test, frames are driven
// by the test, drawn texts are collected. It keeps the SDK's rules: one thread only, freed objects are errors.
#if IBM
#include <windows.h>
#define EXPORT __declspec(dllexport)
static unsigned long tid() { return GetCurrentThreadId(); }
#else
#include <dlfcn.h>
#include <pthread.h>
#define EXPORT __attribute__((visibility("default")))
static unsigned long tid() { return (unsigned long)pthread_self(); }
typedef unsigned long DWORD;
#endif
#include <cstdio>
#include <cstring>
#include <map>
#include <string>
#include <vector>
#define XPLM_FMOD_STUDIO_H
#include "XPLMDefs.h"
#undef XPLM_API
#define XPLM_API extern "C" EXPORT
#include "XPLMDataAccess.h"
#include "XPLMDisplay.h"
#include "XPLMGraphics.h"
#include "XPLMMenus.h"
#include "XPLMNavigation.h"
#include "XPLMPlugin.h"
#include "XPLMProcessing.h"
#include "XPLMUtilities.h"
#define T extern "C" EXPORT
struct R { std::string name; int types = 0; double d = 0; std::vector<float> f; std::vector<int> i; std::string b; bool good = true, writable = false; };
static std::map<std::string, R *> refs;
static std::string log_, drawn, dir_, plan_, lua_, feats;
static DWORD owner = 0;
static int finds = 0, bad_thread = 0, win_vis = 0, win_mode = -9, plan_entries = 0, has41 = 1, live_objects = 0;
static float now_ = 0;
static XPLMCreateWindow_t W; static int geo[4];
static XPLMFlightLoop_f loop_fn = nullptr; static void *loop_ref; static bool scheduled = false;
struct C { std::string name; XPLMCommandCallback_f f = nullptr; void *ref = nullptr; };
static std::vector<C *> cmds;
static void me() { if (owner && tid() != owner) bad_thread++; }
#define ME me()

T void h_begin(const char *dir) { owner = tid(); dir_ = dir; }
T void h_num(const char *n, int types, double v) { R *&r = refs[n]; if (!r) r = new R; r->name = n; r->types = types; r->d = v; r->good = true; }
T void h_floats(const char *n, const float *p, int k) { R *&r = refs[n]; if (!r) r = new R; r->name = n; r->types = xplmType_FloatArray; r->f.assign(p, p + k); }
T void h_ints(const char *n, const int *p, int k) { R *&r = refs[n]; if (!r) r = new R; r->name = n; r->types = xplmType_IntArray; r->i.assign(p, p + k); }
T void h_bytes(const char *n, const char *p, int k, int wr) { R *&r = refs[n]; if (!r) r = new R; r->name = n; r->types = xplmType_Data; r->b.assign(p, k); r->writable = wr; }
T void h_gone(const char *n) { auto it = refs.find(n); if (it != refs.end()) { it->second->good = false; refs.erase(it); } }
T int h_get(const char *n, char *out, int max) { R *r = refs[n]; int k = r ? (int)r->b.size() : 0; memcpy(out, r ? r->b.data() : "", k < max ? k : max); return k; }
T float h_frame(float dt) { now_ += dt; return loop_fn && scheduled ? loop_fn(dt, dt, 0, loop_ref) : 0.f; }
T const char *h_log() { return log_.c_str(); }
T const char *h_draw() { drawn.clear(); if (W.drawWindowFunc && win_vis) W.drawWindowFunc((XPLMWindowID)&W, W.refcon); return drawn.c_str(); }
T void h_click(int x, int y) { W.handleMouseClickFunc((XPLMWindowID)&W, x, y, xplm_MouseDown, 0); W.handleMouseClickFunc((XPLMWindowID)&W, x, y, xplm_MouseUp, 0); }
T void h_wheel(int n) { W.handleMouseWheelFunc((XPLMWindowID)&W, 0, 0, 0, n, 0); }
T int h_cmd(const char *n) { for (auto c : cmds) if (c->name == n && c->f) { c->f(c, xplm_CommandBegin, c->ref); c->f(c, xplm_CommandEnd, c->ref); return 1; } return 0; }
T const char *h_plan() { return plan_.c_str(); }
T void h_set(int entries, int with41, const char *lua) { plan_entries = entries; has41 = with41; lua_ = lua; }
T int h_stat(int k) { int v[] = {finds, bad_thread, win_vis, win_mode, live_objects, (int)(loop_fn != nullptr), geo[0], geo[1], geo[2], geo[3]}; return v[k]; }

XPLMDataRef XPLMFindDataRef(const char *n) { ME; finds++; auto i = refs.find(n); return i == refs.end() ? nullptr : i->second; }
int XPLMCanWriteDataRef(XPLMDataRef r) { ME; return ((R *)r)->writable; }
int XPLMIsDataRefGood(XPLMDataRef r) { ME; return ((R *)r)->good; }
XPLMDataTypeID XPLMGetDataRefTypes(XPLMDataRef r) { ME; return ((R *)r)->types; }
int XPLMGetDatai(XPLMDataRef r) { ME; return (int)((R *)r)->d; }
float XPLMGetDataf(XPLMDataRef r) { ME; return (float)((R *)r)->d; }
double XPLMGetDatad(XPLMDataRef r) { ME; return ((R *)r)->d; }
template <class V, class O> static int part(const V &v, O *o, int off, int max) { if (!o) return (int)v.size(); int k = 0; for (; k < max && off + k < (int)v.size(); k++) o[k] = v[off + k]; return k; }
int XPLMGetDatavf(XPLMDataRef r, float *o, int a, int m) { ME; return part(((R *)r)->f, o, a, m); }
int XPLMGetDatavi(XPLMDataRef r, int *o, int a, int m) { ME; return part(((R *)r)->i, o, a, m); }
int XPLMGetDatab(XPLMDataRef r, void *o, int a, int m) { ME; return part(((R *)r)->b, (char *)o, a, m); }
void XPLMSetDatab(XPLMDataRef r, void *p, int off, int n) { ME; std::string &b = ((R *)r)->b; if ((int)b.size() < off + n) b.resize(off + n); memcpy(&b[off], p, n); }
void XPLMDebugString(const char *s) { ME; log_ += s; }
void XPLMGetSystemPath(char *o) { ME; strcpy(o, dir_.c_str()); }
const char *XPLMGetDirectorySeparator(void) { ME; return IBM ? "\\" : "/"; }
int XPLMHasFeature(const char *) { ME; return 1; }
void XPLMEnableFeature(const char *n, int) { ME; feats += n; }
void XPLMGetVersions(int *a, int *b, XPLMHostApplicationID *c) { ME; *a = 12450; *b = 440; *c = 1; }
#if IBM
void *XPLMFindSymbol(const char *n) { ME; return has41 ? (void *)GetProcAddress(GetModuleHandleA("XPLM_64.dll"), n) : nullptr; }
#else
void *XPLMFindSymbol(const char *n) { ME; return has41 ? dlsym(RTLD_DEFAULT, n) : nullptr; }
#endif
float XPLMGetElapsedTime(void) { ME; return now_; }
XPLMFlightLoopID XPLMCreateFlightLoop(XPLMCreateFlightLoop_t *p) { ME; loop_fn = p->callbackFunc; loop_ref = p->refcon; scheduled = false; live_objects++; return (void *)&loop_fn; }
void XPLMDestroyFlightLoop(XPLMFlightLoopID) { ME; loop_fn = nullptr; live_objects--; }
void XPLMScheduleFlightLoop(XPLMFlightLoopID, float, int) { ME; scheduled = true; }
int XPLMCountPlugins(void) { ME; return lua_.empty() ? 0 : 1; }
XPLMPluginID XPLMGetNthPlugin(int) { ME; return 7; }
void XPLMGetPluginInfo(XPLMPluginID, char *n, char *p, char *, char *) { ME; strcpy(n, lua_.c_str()); *p = 0; }
int XPLMIsPluginEnabled(XPLMPluginID) { ME; return 1; }
XPLMCommandRef XPLMCreateCommand(const char *n, const char *) { ME; C *c = new C; c->name = n; cmds.push_back(c); return c; }
void XPLMRegisterCommandHandler(XPLMCommandRef c, XPLMCommandCallback_f f, int, void *r) { ME; ((C *)c)->f = f; ((C *)c)->ref = r; live_objects++; }
void XPLMUnregisterCommandHandler(XPLMCommandRef c, XPLMCommandCallback_f, int, void *) { ME; ((C *)c)->f = nullptr; live_objects--; }
XPLMMenuID XPLMFindPluginsMenu(void) { ME; return (void *)1; }
int XPLMAppendMenuItem(XPLMMenuID, const char *, void *, int) { ME; live_objects++; return 3; }
void XPLMRemoveMenuItem(XPLMMenuID, int) { ME; live_objects--; }
XPLMMenuID XPLMCreateMenu(const char *, XPLMMenuID, int, XPLMMenuHandler_f, void *) { ME; live_objects++; return (void *)2; }
void XPLMDestroyMenu(XPLMMenuID) { ME; live_objects--; }
int XPLMAppendMenuItemWithCommand(XPLMMenuID, const char *, XPLMCommandRef) { ME; return 0; }
XPLMWindowID XPLMCreateWindowEx(XPLMCreateWindow_t *p) { ME; W = *p; win_vis = p->visible; live_objects++; return (XPLMWindowID)&W; }
void XPLMDestroyWindow(XPLMWindowID) { ME; W = {}; win_vis = 0; live_objects--; }
void XPLMSetWindowTitle(XPLMWindowID, const char *) { ME; }
void XPLMSetWindowResizingLimits(XPLMWindowID, int, int, int, int) { ME; }
void XPLMSetWindowPositioningMode(XPLMWindowID, XPLMWindowPositioningMode m, int) { ME; win_mode = m; }
void XPLMSetWindowGeometry(XPLMWindowID, int l, int t, int r, int b) { ME; geo[0] = l; geo[1] = t; geo[2] = r; geo[3] = b; }
void XPLMGetWindowGeometry(XPLMWindowID, int *l, int *t, int *r, int *b) { ME; *l = geo[0]; *t = geo[1]; *r = geo[2]; *b = geo[3]; }
void XPLMGetScreenBoundsGlobal(int *l, int *t, int *r, int *b) { ME; *l = 0; *t = 1440; *r = 2560; *b = 0; }
int XPLMGetWindowIsVisible(XPLMWindowID) { ME; return win_vis; }
void XPLMSetWindowIsVisible(XPLMWindowID, int v) { ME; win_vis = v; }
void XPLMBringWindowToFront(XPLMWindowID) { ME; }
void XPLMDrawString(float *, int x, int y, const char *s, int *, XPLMFontID) { ME; drawn += std::to_string(x) + " " + std::to_string(y) + " " + s + "\n"; }
void XPLMDrawTranslucentDarkBox(int, int, int, int) { ME; }
float XPLMMeasureString(XPLMFontID, const char *, int n) { ME; return n * 6.f; }
void XPLMLoadFMSFlightPlan(int, const char *p, unsigned int n) { ME; plan_.assign(p, n); }
int XPLMCountFMSFlightPlanEntries(XPLMNavFlightPlan) { ME; return plan_entries; }

struct Own { std::string name; int types; int writable; XPLMGetDatai_f gi; XPLMGetDatab_f gb; XPLMSetDatab_f sb; void *rr; };
static std::map<std::string, Own *> owned;
XPLMDataRef XPLMRegisterDataAccessor(const char *n, XPLMDataTypeID t, int w, XPLMGetDatai_f gi, XPLMSetDatai_f, XPLMGetDataf_f, XPLMSetDataf_f,
    XPLMGetDatad_f, XPLMSetDatad_f, XPLMGetDatavi_f, XPLMSetDatavi_f, XPLMGetDatavf_f, XPLMSetDatavf_f, XPLMGetDatab_f gb, XPLMSetDatab_f sb, void *rr, void *) {
    ME; Own *o = new Own{n, t, w, gi, gb, sb, rr}; owned[n] = o; live_objects++; return o;
}
void XPLMUnregisterDataAccessor(XPLMDataRef r) { ME; for (auto it = owned.begin(); it != owned.end(); ++it) if (it->second == r) { delete it->second; owned.erase(it); live_objects--; return; } }
T int h_own_count() { return (int)owned.size(); }
T int h_own_int(const char *n) { auto i = owned.find(n); return i == owned.end() || !i->second->gi ? -999 : i->second->gi(i->second->rr); }
T int h_own_bytes(const char *n, char *out, int max) { auto i = owned.find(n); if (i == owned.end() || !i->second->gb) return -1; int k = i->second->gb(i->second->rr, out, 0, max); return k; }
T int h_own_write(const char *n, const char *s) { auto i = owned.find(n); if (i == owned.end() || !i->second->sb || !i->second->writable) return 0; i->second->sb(i->second->rr, (void *)s, 0, (int)strlen(s)); return 1; }
