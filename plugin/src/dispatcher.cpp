// Dispatcher plugin for X-Plane 12 (Windows and Linux, 64-bit).
//
// The part of Dispatcher that lives inside the simulator:
//   * reads the datarefs the Dispatcher program asks for, ten times a second, and sends what changed
//   * measures every landing frame by frame (Output/acd_touchdowns.jsonl), also while the program is closed
//   * a window in X-Plane with the flight, OUT OFF ON IN, the last company message and the request buttons
//   * commands for keys and buttons, and a menu
// It talks to the program only, over one connection to 127.0.0.1 that it opens itself (protocol: pluglink.py).
// It opens no port. The network runs on its own thread, which never calls X-Plane; X-Plane's thread never waits
// for the network. It writes one dataref, trafficglobal/user_parking (the stand reservation), and no sim/ dataref.
// For other plugins it publishes its own datarefs (dispatcher/flight/*, dispatcher/message/*, dispatcher/connected,
// read only) and dispatcher/inbox, a byte dataref another plugin writes a message into for the pilot.
//
// SDK: built with XPLM 4.0 features only, so it loads in X-Plane 12.04 and later. Loading a plan into the FMS is an
// XPLM 4.1 function: it is looked up by name while running, and the button says so when X-Plane does not have it.

#if IBM
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <process.h>
typedef SOCKET sock_t;
#define SOCK_BAD INVALID_SOCKET
#else
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <pthread.h>
#include <spawn.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <unistd.h>
extern char **environ;
typedef int sock_t;
#define SOCK_BAD (-1)
#endif

#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <map>
#include <string>
#include <vector>

#include "XPLMDataAccess.h"
#include "XPLMDefs.h"
#include "XPLMDisplay.h"
#include "XPLMGraphics.h"
#include "XPLMMenus.h"
#include "XPLMPlugin.h"
#include "XPLMProcessing.h"
#include "XPLMUtilities.h"

#define ACD_VERSION "3.0.0"
#define ACD_PROTO "dispatcher-plugin/1"
static const char *const WRITABLE[] = {"trafficglobal/user_parking"};   // the only dataref it ever writes
static const float SAMPLE_S = 0.1f;        // single values
static const float SAMPLE_BIG_S = 1.0f;    // arrays and texts
static const float LOOK_AGAIN_S = 10.0f;   // a dataref that was not there (aircraft plugins publish late)
static const size_t OUT_MAX = 2u << 20, IN_MAX = 8u << 20;
static const size_t WANT_MAX = 500;

// ── small things ────────────────────────────────────────────────────────────
struct Lock {
#if IBM
    SRWLOCK l = SRWLOCK_INIT;
    void on() { AcquireSRWLockExclusive(&l); }
    void off() { ReleaseSRWLockExclusive(&l); }
#else
    pthread_mutex_t l = PTHREAD_MUTEX_INITIALIZER;
    void on() { pthread_mutex_lock(&l); }
    void off() { pthread_mutex_unlock(&l); }
#endif
};
struct Hold {
    Lock &l;
    explicit Hold(Lock &x) : l(x) { l.on(); }
    ~Hold() { l.off(); }
    Hold(const Hold &) = delete;
    Hold &operator=(const Hold &) = delete;
};

static void nap(int ms) {
#if IBM
    Sleep((DWORD)ms);
#else
    usleep((useconds_t)ms * 1000);
#endif
}

static void say(const std::string &s) { XPLMDebugString(("Dispatcher: " + s + "\n").c_str()); }   // main thread only

static std::string b64(const unsigned char *p, size_t n) {
    static const char A[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    std::string o;
    o.reserve((n + 2) / 3 * 4);
    for (size_t i = 0; i < n; i += 3) {
        uint32_t v = (uint32_t)p[i] << 16 | (i + 1 < n ? (uint32_t)p[i + 1] << 8 : 0) | (i + 2 < n ? p[i + 2] : 0);
        o += A[v >> 18];
        o += A[v >> 12 & 63];
        o += i + 1 < n ? A[v >> 6 & 63] : '=';
        o += i + 2 < n ? A[v & 63] : '=';
    }
    return o;
}

static bool unb64(const std::string &s, std::string &out) {
    out.clear();
    uint32_t v = 0;
    int bits = 0;
    for (char c : s) {
        int d = c >= 'A' && c <= 'Z' ? c - 'A' : c >= 'a' && c <= 'z' ? c - 'a' + 26 : c >= '0' && c <= '9' ? c - '0' + 52
              : c == '+' ? 62 : c == '/' ? 63 : -1;
        if (c == '=') break;
        if (d < 0) return false;
        v = v << 6 | (uint32_t)d;
        bits += 6;
        if (bits >= 8) {
            bits -= 8;
            out += (char)(v >> bits & 255);
        }
    }
    return true;
}

static std::string num(double x, const char *fmt = "%.12g") {
    if (!std::isfinite(x)) return "null";
    char b[64];
    snprintf(b, sizeof b, fmt, x);
    for (char *p = b; *p; p++)
        if (*p == ',') *p = '.';          // another plugin may have set a locale with a decimal comma
    return b;
}

static std::string jstr(const std::string &s) {
    std::string o = "\"";
    for (unsigned char c : s) {
        if (c == '"' || c == '\\') { o += '\\'; o += (char)c; }
        else if (c >= 32 && c < 127) o += (char)c;
        else o += ' ';
    }
    return o + "\"";
}

static std::vector<std::string> split(const std::string &s, char sep) {
    std::vector<std::string> v;
    size_t a = 0;
    for (;;) {
        size_t b = s.find(sep, a);
        v.push_back(s.substr(a, b == std::string::npos ? b : b - a));
        if (b == std::string::npos) return v;
        a = b + 1;
    }
}

static std::string unesc(const std::string &s) {
    std::string o;
    for (size_t i = 0; i < s.size(); i++) {
        if (s[i] == '\\' && i + 1 < s.size()) {
            char c = s[++i];
            o += c == 'n' ? '\n' : c == 't' ? '\t' : c;
        } else o += s[i];
    }
    return o;
}

static FILE *open_utf8(const std::string &path, const char *mode) {
#if IBM
    wchar_t w[1024], m[8];
    if (!MultiByteToWideChar(CP_UTF8, 0, path.c_str(), -1, w, 1024)) return nullptr;
    MultiByteToWideChar(CP_UTF8, 0, mode, -1, m, 8);
    return _wfopen(w, m);
#else
    return fopen(path.c_str(), mode);
#endif
}

// ── plugin.ini, written by Dispatcher beside its data: how to reach and to start it ────────────────────────
struct Launch {
    std::string exe, script;
    int port = 8797;
};

static std::string ini_path() {
#if IBM
    wchar_t w[1024];
    DWORD n = GetEnvironmentVariableW(L"LOCALAPPDATA", w, 1024);
    if (!n || n >= 1024) return "";
    char b[3072];
    if (!WideCharToMultiByte(CP_UTF8, 0, w, -1, b, sizeof b, nullptr, nullptr)) return "";
    return std::string(b) + "\\Dispatcher\\plugin.ini";
#else
    const char *x = getenv("XDG_DATA_HOME"), *h = getenv("HOME");
    if (x && x[0] == '/') return std::string(x) + "/Dispatcher/plugin.ini";
    return h ? std::string(h) + "/.local/share/Dispatcher/plugin.ini" : "";
#endif
}

static Launch read_launch() {
    Launch l;
    FILE *f = open_utf8(ini_path(), "rb");
    if (!f) return l;
    char b[4096];
    size_t n = fread(b, 1, sizeof b - 1, f);
    fclose(f);
    for (std::string line : split(std::string(b, n), '\n')) {
        while (!line.empty() && (line.back() == '\r' || line.back() == ' ')) line.pop_back();
        size_t e = line.find('=');
        if (e == std::string::npos) continue;
        std::string k = line.substr(0, e), v = line.substr(e + 1);
        if (k == "exe") l.exe = v;
        else if (k == "script") l.script = v;
        else if (k == "port" && atoi(v.c_str()) > 0 && atoi(v.c_str()) < 65536) l.port = atoi(v.c_str());
    }
    return l;
}

static bool start_program(std::string &why) {
    Launch l = read_launch();
    if (l.exe.empty() || l.script.empty()) {
        why = "Start Dispatcher once yourself, then this button knows it";
        return false;
    }
#if IBM
    if (l.exe.find('"') != std::string::npos || l.script.find('"') != std::string::npos) return false;
    std::string cmd = "\"" + l.exe + "\" \"" + l.script + "\"", dir = l.script.substr(0, l.script.find_last_of("\\/"));
    wchar_t wc[4096], wd[1024];
    if (!MultiByteToWideChar(CP_UTF8, 0, cmd.c_str(), -1, wc, 4096) || !MultiByteToWideChar(CP_UTF8, 0, dir.c_str(), -1, wd, 1024)) return false;
    STARTUPINFOW si = {};
    PROCESS_INFORMATION pi = {};
    si.cb = sizeof si;
    if (!CreateProcessW(nullptr, wc, nullptr, nullptr, FALSE, 0, nullptr, wd, &si, &pi)) {
        why = "Dispatcher did not start (error " + std::to_string(GetLastError()) + ")";
        return false;
    }
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
#else
    // A shell puts it in the background and ends at once, so X-Plane has no child left to wait for. The paths are
    // arguments, never part of the shell text. Steam's library paths must not reach Python.
    const char *argv[] = {"/bin/sh", "-c", "unset LD_PRELOAD LD_LIBRARY_PATH; \"$0\" \"$1\" >/dev/null 2>&1 </dev/null &",
                          l.exe.c_str(), l.script.c_str(), nullptr};
    pid_t pid;
    int e = posix_spawn(&pid, "/bin/sh", nullptr, nullptr, const_cast<char *const *>(argv), environ);
    if (e) {
        why = std::string("Dispatcher did not start: ") + strerror(e);
        return false;
    }
    int st;
    while (waitpid(pid, &st, 0) < 0 && errno == EINTR) {}
#endif
    return true;
}

// ── the connection (its own thread; nothing here calls X-Plane) ─────────────────────────────────────────────
enum { LINK_DOWN, LINK_UP, LINK_OLD, LINK_OFF };   // not running / connected / answers but has no link / switched off
static struct Net {
    Lock lock;                          // out, in
    std::string out;
    std::vector<std::string> in;
    std::atomic<int> state{LINK_DOWN}, session{0};
    std::atomic<bool> stop{false}, now{false};       // now: try again at once
#if IBM
    HANDLE thread = nullptr;
#else
    pthread_t thread{};
#endif
    bool running = false;
} net;

static void sock_close(sock_t s) {
#if IBM
    closesocket(s);
#else
    close(s);
#endif
}

static bool would_block() {
#if IBM
    int e = WSAGetLastError();
    return e == WSAEWOULDBLOCK || e == WSAEINPROGRESS;
#else
    return errno == EINPROGRESS || errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR;
#endif
}

static int wait_sock(sock_t s, bool rd, bool wr, int ms) {   // bit 1 readable, bit 2 writable, bit 4 failed
#if !IBM
    if (s >= FD_SETSIZE) return 4;
#endif
    fd_set r, w, e;
    FD_ZERO(&r); FD_ZERO(&w); FD_ZERO(&e);
    if (rd) FD_SET(s, &r);
    if (wr) FD_SET(s, &w);
    FD_SET(s, &e);
    timeval tv = {ms / 1000, (ms % 1000) * 1000};
    int n = select((int)s + 1, &r, &w, &e, &tv);
    if (n < 0) return would_block() ? 0 : 4;
    return n == 0 ? 0 : (FD_ISSET(s, &r) ? 1 : 0) | (FD_ISSET(s, &w) ? 2 : 0) | (FD_ISSET(s, &e) ? 4 : 0);
}

static sock_t dial(int port) {
#if IBM
    sock_t s = socket(AF_INET, SOCK_STREAM, 0);
    if (s == SOCK_BAD) return s;
    u_long on = 1;
    ioctlsocket(s, FIONBIO, &on);
#else
    sock_t s = socket(AF_INET, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    if (s == SOCK_BAD) return s;
#endif
    int one = 1;
    setsockopt(s, IPPROTO_TCP, TCP_NODELAY, (const char *)&one, sizeof one);
    sockaddr_in a = {};
    a.sin_family = AF_INET;
    a.sin_port = htons((uint16_t)port);
    a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if (connect(s, (sockaddr *)&a, sizeof a) != 0) {
        if (!would_block()) { sock_close(s); return SOCK_BAD; }
        int got = 0;
        for (int i = 0; i < 30 && !got && !net.stop; i++) got = wait_sock(s, false, true, 100);
        int err = 1;
        socklen_t n = sizeof err;
        if (!(got & 2) || (got & 4) || getsockopt(s, SOL_SOCKET, SO_ERROR, (char *)&err, &n) != 0 || err) { sock_close(s); return SOCK_BAD; }
    }
    return s;
}

static int put(sock_t s, const char *p, size_t n) {
#if IBM
    return send(s, p, (int)(n > 65536 ? 65536 : n), 0);
#else
    return (int)send(s, p, n, MSG_NOSIGNAL);
#endif
}

static void talk(sock_t s, int port) {
    std::string out = "GET /plugin/link HTTP/1.1\r\nHost: 127.0.0.1:" + std::to_string(port) +
                      "\r\nConnection: Upgrade\r\nUpgrade: " ACD_PROTO "\r\n\r\n";
    std::string in;
    bool up = false;
    int quiet = 0;
    std::vector<char> b(65536);
    while (!net.stop) {
        if (up && out.empty()) {
            Hold h(net.lock);
            out.swap(net.out);
        }
        int r = wait_sock(s, true, !out.empty(), 50);
        if (r & 4) break;
        if (r & 2) {
            int n = put(s, out.data(), out.size());
            if (n > 0) out.erase(0, (size_t)n);
            else if (!would_block()) break;
        }
        if (r & 1) {
            int n = (int)recv(s, b.data(), (int)b.size(), 0);
            if (n == 0 || (n < 0 && !would_block())) {
                if (!up) net.state = LINK_OLD;
                break;
            }
            if (n > 0) in.append(b.data(), (size_t)n);
            if (in.size() > IN_MAX) break;
        }
        if (!up) {
            size_t e = in.find("\r\n\r\n");
            if (e == std::string::npos) {
                if (++quiet > 200) break;                     // about 10 s without an answer
                continue;
            }
            int code = in.size() > 12 ? atoi(in.c_str() + 9) : 0;
            if (code != 101) {
                net.state = code == 403 ? LINK_OFF : LINK_OLD;
                return;
            }
            in.erase(0, e + 4);
            up = true;
            {
                Hold h(net.lock);
                net.out.clear();
                net.in.clear();
                net.session++;                                // in one step with the queues: see on_loop
                net.state = LINK_UP;
            }
        }
        size_t a = 0, e;
        std::vector<std::string> lines;
        while ((e = in.find('\n', a)) != std::string::npos) {
            lines.push_back(in.substr(a, e - a));
            a = e + 1;
        }
        if (a) {
            in.erase(0, a);
            Hold h(net.lock);
            for (auto &l : lines)
                if (net.in.size() < 5000) net.in.push_back(std::move(l));
        }
    }
    if (up) net.state = LINK_DOWN;
}

static void net_run() {
    while (!net.stop) {
        int port = read_launch().port;
        sock_t s = dial(port);
        if (s == SOCK_BAD) net.state = LINK_DOWN;
        else {
            try { talk(s, port); } catch (...) { net.state = LINK_DOWN; }
            sock_close(s);
        }
        net.now = false;
        for (int i = 0; i < 30 && !net.stop && !net.now; i++) nap(100);
    }
}
#if IBM
static unsigned __stdcall net_main(void *) { try { net_run(); } catch (...) {} return 0; }
#else
static void *net_main(void *) { try { net_run(); } catch (...) {} return nullptr; }
#endif

static bool net_start() {
    if (net.running) return true;
    net.stop = false;
    net.state = LINK_DOWN;
#if IBM
    WSADATA d;
    if (WSAStartup(MAKEWORD(2, 2), &d) != 0) return false;
    net.thread = (HANDLE)_beginthreadex(nullptr, 0, net_main, nullptr, 0, nullptr);
    net.running = net.thread != nullptr;
    if (!net.running) WSACleanup();
#else
    net.running = pthread_create(&net.thread, nullptr, net_main, nullptr) == 0;
#endif
    return net.running;
}

static void net_stop() {               // at most one 100 ms step; the thread must be gone before X-Plane unloads this file
    if (!net.running) return;
    net.stop = true;
#if IBM
    WaitForSingleObject(net.thread, INFINITE);
    CloseHandle(net.thread);
    net.thread = nullptr;
    WSACleanup();
#else
    pthread_join(net.thread, nullptr);
#endif
    net.running = false;
    net.state = LINK_DOWN;
}

static void send_line(const std::string &s) {
    Hold h(net.lock);
    if (net.out.size() < OUT_MAX) net.out += s + "\n";
}

// ── datarefs (main thread) ──────────────────────────────────────────────────
struct Ref {
    XPLMDataRef r = nullptr;
    XPLMDataTypeID types = 0;
    float look = -1e9f;                 // when it was last looked up
    bool told = false;                  // "not there" was sent
    std::string last;
};
static std::map<std::string, Ref> refs;
static bool flight_loaded = false;
static std::vector<float> fbuf;
static std::vector<int> ibuf;
static std::vector<unsigned char> bbuf;

static bool single(XPLMDataTypeID t) { return (t & (xplmType_Int | xplmType_Float | xplmType_Double)) != 0; }

static std::string read_ref(const Ref &q) {
    if (q.types & xplmType_Double) return num(XPLMGetDatad(q.r));
    if (q.types & xplmType_Float) return num(XPLMGetDataf(q.r), "%.9g");
    if (q.types & xplmType_Int) return std::to_string(XPLMGetDatai(q.r));
    std::string o;
    if (q.types & xplmType_FloatArray) {
        int n = XPLMGetDatavf(q.r, nullptr, 0, 0);
        n = n < 0 ? 0 : n > 8192 ? 8192 : n;
        fbuf.assign((size_t)n + 1, 0.f);
        n = n ? XPLMGetDatavf(q.r, fbuf.data(), 0, n) : 0;
        for (int i = 0; i < n; i++) { o += i ? "," : "["; o += num(fbuf[(size_t)i], "%.9g"); }
        return n > 0 ? o + "]" : "[]";
    }
    if (q.types & xplmType_IntArray) {
        int n = XPLMGetDatavi(q.r, nullptr, 0, 0);
        n = n < 0 ? 0 : n > 8192 ? 8192 : n;
        ibuf.assign((size_t)n + 1, 0);
        n = n ? XPLMGetDatavi(q.r, ibuf.data(), 0, n) : 0;
        for (int i = 0; i < n; i++) { o += i ? "," : "["; o += std::to_string(ibuf[(size_t)i]); }
        return n > 0 ? o + "]" : "[]";
    }
    if (q.types & xplmType_Data) {
        int n = XPLMGetDatab(q.r, nullptr, 0, 0);
        n = n < 0 ? 0 : n > 262144 ? 262144 : n;
        bbuf.assign((size_t)n + 1, 0);
        n = n ? XPLMGetDatab(q.r, bbuf.data(), 0, n) : 0;
        return "\"" + b64(bbuf.data(), n > 0 ? (size_t)n : 0) + "\"";
    }
    return "null";
}

static void sample(float now, bool big) {
    {
        Hold h(net.lock);
        if (net.out.size() > OUT_MAX / 2) return;       // the program is not keeping up: skip, send the newest later
    }
    std::string v, miss;
    for (auto &q : refs) {
        Ref &d = q.second;
        if (d.r && big && !XPLMIsDataRefGood(d.r)) d.r = nullptr, d.look = -1e9f;   // its plugin went away
        if (!d.r && now - d.look >= LOOK_AGAIN_S) {
            d.look = now;
            d.r = XPLMFindDataRef(q.first.c_str());
            d.types = d.r ? XPLMGetDataRefTypes(d.r) : 0;
            if (d.r) d.told = false, d.last.clear();
        }
        if (!d.r) {
            if (!d.told) {
                d.told = true;
                d.last.clear();
                miss += (miss.empty() ? "" : ",") + jstr(q.first);
            }
            continue;
        }
        if (!single(d.types) && !big && !d.last.empty()) continue;
        std::string x = read_ref(d);
        if (x != d.last) {
            v += (v.empty() ? "" : ",") + jstr(q.first) + ":" + x;
            d.last = std::move(x);
        }
    }
    send_line("{\"t\":" + std::to_string((long long)(now * 1000)) + ",\"flight\":" + (flight_loaded ? "1" : "0") +
              ",\"v\":{" + v + "}" + (miss.empty() ? "" : ",\"miss\":[" + miss + "]") + "}");
}

// ── landings: the same method and the same file as the FlyWithLua script ACD_touchdown.lua ──────────────────
static struct Touch {
    XPLMDataRef agl, gnd, g, t, paused, replay, vy, ias, gs, pitch, roll, hdg, lat, lon, icao, tail;
    enum { IDLE, ARMED, LANDED } st = IDLE;
    struct F { double t, agl, vy; };
    std::vector<F> buf;
    double last = -1;
    bool was_replay = false;
    struct R {
        long long wall; double t; std::string icao, tail; long fpm, fpm_vy; const char *how; int n; double g;
        int bounces; double air; bool counted, ok; double ias, gs, pitch, roll, hdg, lat, lon;
    } r{};
    bool have = false;
} td;
static const double ARM_AGL_M = 15.24, WINDOW_S = 0.25, KEEP_S = 1.0, G_WINDOW_S = 1.0, BOUNCE_AIR_S = 0.5, SETTLE_S = 8.0,
                    MAX_FPM = 5000, MS_TO_FPM = 196.850394, MS_TO_KT = 1.943844;
static const int MIN_SAMPLES = 3;
static std::string xp_dir;

static std::string plain(XPLMDataRef r) {
    char b[41] = {};
    if (r) XPLMGetDatab(r, b, 0, 40);
    std::string o;
    for (char *p = b; *p && o.size() < 12; p++)
        if ((*p >= '0' && *p <= '9') || (*p >= 'A' && *p <= 'Z') || (*p >= 'a' && *p <= 'z') || *p == '-') o += *p;
    return o;
}

static bool lua_records() {            // the FlyWithLua script is there and running: one of the two is enough
    std::string sep = XPLMGetDirectorySeparator();
    FILE *f = open_utf8(xp_dir + "Resources" + sep + "plugins" + sep + "FlyWithLua" + sep + "Scripts" + sep + "ACD_touchdown.lua", "rb");
    if (!f) return false;
    char b[16384];
    size_t n = fread(b, 1, sizeof b - 1, f);
    fclose(f);
    b[n] = 0;
    const char *e = strstr(b, "local ENABLED");            // its own off switch
    if (e && strstr(std::string(e, strcspn(e, "\r\n")).c_str(), "false")) return false;
    for (int i = 0; i < XPLMCountPlugins(); i++) {
        char name[257] = {}, path[1025] = {};
        XPLMPluginID id = XPLMGetNthPlugin(i);
        XPLMGetPluginInfo(id, name, path, nullptr, nullptr);
        if (strstr(name, "FlyWithLua") && XPLMIsPluginEnabled(id)) return true;
    }
    return false;
}

static void td_write(bool around) {
    if (!td.have) return;
    td.have = false;
    if (lua_records()) { say("landing recorded by ACD_touchdown.lua"); return; }
    const Touch::R &r = td.r;
    std::string s = "{\"v\":1,\"src\":\"plugin\",\"wall\":" + std::to_string(r.wall) + ",\"icao\":" + jstr(r.icao) + ",\"tail\":" + jstr(r.tail) +
        ",\"fpm\":" + std::to_string(r.fpm) + ",\"fpmVy\":" + std::to_string(r.fpm_vy) + ",\"method\":\"" + r.how + "\",\"samples\":" + std::to_string(r.n) +
        ",\"g\":" + num(r.g, "%.2f") + ",\"bounces\":" + std::to_string(r.bounces) + ",\"goAround\":" + (around ? "true" : "false") +
        ",\"ok\":" + (r.ok ? "true" : "false") + ",\"ias\":" + num(r.ias, "%.1f") + ",\"gsKt\":" + num(r.gs, "%.1f") + ",\"pitch\":" + num(r.pitch, "%.1f") +
        ",\"roll\":" + num(r.roll, "%.1f") + ",\"hdg\":" + num(r.hdg, "%.1f") + ",\"lat\":" + num(r.lat, "%.6f") + ",\"lon\":" + num(r.lon, "%.6f") + "}";
    FILE *f = open_utf8(xp_dir + "Output" + XPLMGetDirectorySeparator() + "acd_touchdowns.jsonl", "ab");
    bool ok = f && fputs((s + "\n").c_str(), f) >= 0;
    if (f && fclose(f) != 0) ok = false;
    say(std::string(ok ? "landing " : "landing NOT written ") + s);
}

static void td_reset() {
    if (td.have) td_write(false);      // a landing already measured is never lost
    td.st = Touch::IDLE;
    td.buf.clear();
}

static void td_init() {
    td.agl = XPLMFindDataRef("sim/flightmodel/position/y_agl");
    td.gnd = XPLMFindDataRef("sim/flightmodel/failures/onground_any");
    td.g = XPLMFindDataRef("sim/flightmodel2/misc/gforce_normal");
    td.t = XPLMFindDataRef("sim/time/total_flight_time_sec");
    td.paused = XPLMFindDataRef("sim/time/paused");
    td.replay = XPLMFindDataRef("sim/time/is_in_replay");
    td.vy = XPLMFindDataRef("sim/flightmodel/position/local_vy");
    td.ias = XPLMFindDataRef("sim/flightmodel/position/indicated_airspeed");
    td.gs = XPLMFindDataRef("sim/flightmodel/position/groundspeed");
    td.pitch = XPLMFindDataRef("sim/flightmodel/position/theta");
    td.roll = XPLMFindDataRef("sim/flightmodel/position/phi");
    td.hdg = XPLMFindDataRef("sim/flightmodel/position/true_psi");
    td.lat = XPLMFindDataRef("sim/flightmodel/position/latitude");
    td.lon = XPLMFindDataRef("sim/flightmodel/position/longitude");
    td.icao = XPLMFindDataRef("sim/aircraft/view/acf_ICAO");
    td.tail = XPLMFindDataRef("sim/aircraft/view/acf_tailnum");
}

static void td_frame() {
    if (!td.agl || !td.gnd || !td.t || !td.vy) return;
    if (td.replay && XPLMGetDatai(td.replay)) {
        if (!td.was_replay) td_reset();
        td.was_replay = true;
        td.last = -1;
        return;
    }
    td.was_replay = false;
    if (td.paused && XPLMGetDatai(td.paused)) return;
    double t = XPLMGetDataf(td.t);
    if (td.last >= 0 && t < td.last) td_reset();
    if (t == td.last) return;                              // sim time did not move: no new frame
    td.last = t;
    double agl = XPLMGetDataf(td.agl);
    bool gnd = XPLMGetDatai(td.gnd) != 0;
    if (td.st == Touch::IDLE) {
        if (!gnd && agl > ARM_AGL_M) td.st = Touch::ARMED, td.buf.clear();
        return;
    }
    if (td.st == Touch::ARMED) {
        if (!gnd) {
            td.buf.push_back({t, agl, XPLMGetDataf(td.vy)});
            size_t k = 0;
            while (k < td.buf.size() && td.buf[k].t < t - KEEP_S) k++;
            if (k) td.buf.erase(td.buf.begin(), td.buf.begin() + (long)k);
            return;
        }
        // first wheel contact: least-squares slope of the height over the last quarter second
        double n = 0, st = 0, sa = 0, stt = 0, sta = 0;
        for (auto &f : td.buf)
            if (f.t >= t - WINDOW_S) {
                double x = f.t - t;
                n++; st += x; sa += f.agl; stt += x * x; sta += x * f.agl;
            }
        double den = n * stt - st * st, vy = td.buf.empty() ? XPLMGetDataf(td.vy) : td.buf.back().vy;
        bool ok = n >= MIN_SAMPLES && den > 1e-12;
        double fpm = (ok ? (n * sta - st * sa) / den : vy) * MS_TO_FPM;
        Touch::R &r = td.r;
        r.wall = (long long)time(nullptr); r.t = t; r.icao = plain(td.icao); r.tail = plain(td.tail);
        r.fpm = lround(fpm); r.fpm_vy = lround(vy * MS_TO_FPM); r.how = ok ? "agl" : "vy"; r.n = (int)n;
        r.g = td.g ? XPLMGetDataf(td.g) : 0; r.bounces = 0; r.air = -1; r.counted = false; r.ok = fabs(fpm) <= MAX_FPM;
        r.ias = td.ias ? XPLMGetDataf(td.ias) : 0; r.gs = td.gs ? XPLMGetDataf(td.gs) * MS_TO_KT : 0;
        r.pitch = td.pitch ? XPLMGetDataf(td.pitch) : 0; r.roll = td.roll ? XPLMGetDataf(td.roll) : 0;
        r.hdg = td.hdg ? XPLMGetDataf(td.hdg) : 0;
        r.lat = td.lat ? XPLMGetDatad(td.lat) : 0; r.lon = td.lon ? XPLMGetDatad(td.lon) : 0;
        td.have = true;
        td.st = Touch::LANDED;
        td.buf.clear();
        return;
    }
    double dt = t - td.r.t;
    if (td.g && dt <= G_WINDOW_S && XPLMGetDataf(td.g) > td.r.g) td.r.g = XPLMGetDataf(td.g);
    if (!gnd) {
        if (td.r.air < 0) td.r.air = t, td.r.counted = false;
        if (!td.r.counted && dt <= SETTLE_S && t - td.r.air >= BOUNCE_AIR_S) td.r.bounces++, td.r.counted = true;
        if (agl > ARM_AGL_M) {                             // climbing away: go-around or touch-and-go
            td_write(true);
            td.st = Touch::ARMED;
            td.buf.clear();
            return;
        }
    } else td.r.air = -1, td.r.counted = false;
    if (dt >= SETTLE_S) td_write(false), td.st = Touch::IDLE;
}

// ── the window ──────────────────────────────────────────────────────────────
static std::map<std::string, std::string> ui;              // what the program sent (U lines)
static std::string answer;
static XPLMWindowID win = nullptr;
static XPLMCommandRef cmds[5];
static XPLMMenuID menu = nullptr;
static int menu_item = -1;
static bool in_vr = false;
static int dly = 20, scroll = 0, rows_total = 0;
static const int ROWS = 12, W_W = 400, W_H = 372;
struct Btn { std::string text, what; int l, t, r, b; bool on; };
static std::vector<Btn> btns;
static std::string pressed;

static std::string field(const char *k) {
    auto i = ui.find(k);
    return i == ui.end() ? "" : i->second;
}

static void do_ask(const std::string &code) {
    if (net.state != LINK_UP) { answer = "Dispatcher is not connected"; return; }
    answer.clear();
    send_line("{\"ask\":" + jstr(code) + "}");
}

// ── datarefs for other plugins ──────────────────────────────────────────────
// Read only, from what the program last sent (U lines); empty while the program is not connected.
struct Pub { const char *name, *field; XPLMDataRef ref; };
static Pub pubs[] = {{"dispatcher/flight/number", "d_flt", nullptr}, {"dispatcher/flight/callsign", "d_cs", nullptr},
                     {"dispatcher/flight/origin", "d_dep", nullptr}, {"dispatcher/flight/destination", "d_dest", nullptr},
                     {"dispatcher/flight/alternate", "d_alt", nullptr}, {"dispatcher/flight/aircraft", "d_ac", nullptr},
                     {"dispatcher/flight/stand", "d_stand", nullptr}, {"dispatcher/flight/phase", "d_phase", nullptr},
                     {"dispatcher/message/text", "msg", nullptr}, {"dispatcher/message/header", "msgt", nullptr}};
static XPLMDataRef pub_conn = nullptr, pub_inbox = nullptr;
static std::string inbox_text;
static float inbox_at = -1e9f;

static int pub_read(void *refcon, void *out, int off, int max) {
    std::string v = field((const char *)refcon);
    int n = (int)v.size();
    if (!out) return n;
    if (off < 0 || off >= n || max <= 0) return 0;
    int k = n - off < max ? n - off : max;
    memcpy(out, v.data() + off, (size_t)k);
    return k;
}
static int pub_connected(void *) { return net.state == LINK_UP ? 1 : 0; }
static int inbox_read(void *, void *out, int off, int max) {
    int n = (int)inbox_text.size();
    if (!out) return n;
    if (off < 0 || off >= n || max <= 0) return 0;
    int k = n - off < max ? n - off : max;
    memcpy(out, inbox_text.data() + off, (size_t)k);
    return k;
}
// A write of the whole text (offset 0) is one message. At most one a second, 400 bytes, printable ASCII kept.
static void inbox_write(void *, void *in, int off, int n) {
    if (!in || off != 0 || n <= 0) return;
    std::string s;
    const char *c = (const char *)in;
    for (int i = 0; i < n && i < 400 && c[i]; i++) s += (c[i] >= 32 && c[i] < 127) ? c[i] : ' ';
    inbox_text = s;
    float now = XPLMGetElapsedTime();
    if (s.find_first_not_of(' ') == std::string::npos || now - inbox_at < 1.f || net.state != LINK_UP) return;
    inbox_at = now;
    send_line("{\"inbox\":" + jstr(s) + "}");
}
static void pub_start() {
    for (auto &p : pubs)
        p.ref = XPLMRegisterDataAccessor(p.name, xplmType_Data, 0, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr,
                                         nullptr, nullptr, nullptr, pub_read, nullptr, (void *)p.field, nullptr);
    pub_conn = XPLMRegisterDataAccessor("dispatcher/connected", xplmType_Int, 0, pub_connected, nullptr, nullptr, nullptr, nullptr,
                                        nullptr, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr);
    pub_inbox = XPLMRegisterDataAccessor("dispatcher/inbox", xplmType_Data, 1, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr,
                                         nullptr, nullptr, nullptr, nullptr, inbox_read, inbox_write, nullptr, nullptr);
}
static void pub_stop() {
    for (auto &p : pubs)
        if (p.ref) XPLMUnregisterDataAccessor(p.ref), p.ref = nullptr;
    if (pub_conn) XPLMUnregisterDataAccessor(pub_conn), pub_conn = nullptr;
    if (pub_inbox) XPLMUnregisterDataAccessor(pub_inbox), pub_inbox = nullptr;
}

static void do_open() {
    std::string why;
    answer = start_program(why) ? "Starting Dispatcher" : why.empty() ? "Dispatcher did not start" : why;
    net.now = true;
}

static void text(int x, int y, const std::string &s, float r, float g, float b, XPLMFontID f = xplmFont_Proportional) {
    float c[3] = {r, g, b};
    XPLMDrawString(c, x, y, s.c_str(), nullptr, f);
}

static void button(int x, int top, int w, const std::string &t, const std::string &what, bool on) {
    btns.push_back({t, what, x, top, x + w, top - 22, on});
    XPLMDrawTranslucentDarkBox(x, top, x + w, top - 22);
    float tw = XPLMMeasureString(xplmFont_Proportional, t.c_str(), (int)t.size());
    float v = !on ? 0.45f : pressed == what ? 0.7f : 1.f;
    text(x + (int)((w - tw) / 2), top - 15, t, v, v, v);
}

static void draw(XPLMWindowID id, void *) {
    try {
        int l, t, r, b;
        XPLMGetWindowGeometry(id, &l, &t, &r, &b);
        btns.clear();
        int x = l + 12, y = t - 20, st = net.state;
        bool up = st == LINK_UP;
        if (!up) {
            text(x, y, st == LINK_OFF ? "The plugin is switched off in Dispatcher's settings" :
                       st == LINK_OLD ? "This Dispatcher has no plugin link. Restart or update it." : "Dispatcher is not running", 1.f, .75f, .3f);
        } else {
            std::string f = field("flt");
            text(x, y, f.empty() ? "Dispatcher" : f, 1, 1, 1);
            y -= 22;
            static const char *const H[] = {"OUT", "OFF", "ON", "IN"};
            std::vector<std::string> v = split(field("times"), '\t');
            for (int i = 0; i < 4; i++) {
                std::string z = (size_t)i < v.size() && !v[(size_t)i].empty() ? v[(size_t)i] : "--:--";
                text(x + i * 94, y, std::string(H[i]) + " " + z, z[0] == '-' ? .6f : .45f, z[0] == '-' ? .6f : .9f, z[0] == '-' ? .6f : .5f, xplmFont_Basic);
            }
            y -= 18;
            text(x, y, field("note"), .8f, .8f, .8f);
            std::string g = field("gate");
            if (!g.empty()) text(x, y -= 16, g, .45f, .9f, .5f);
            y -= 20;
            text(x, y, field("msgt").empty() ? "No company message yet" : "Company message  " + field("msgt"), .7f, .85f, 1.f);
            std::vector<std::string> m = field("msg").empty() ? std::vector<std::string>() : split(field("msg"), '\n');
            rows_total = (int)m.size();
            int most = rows_total > ROWS ? rows_total - ROWS : 0;
            if (scroll > most) scroll = most;
            for (int i = 0; i < ROWS && scroll + i < rows_total; i++) text(x, y - 15 - i * 13, m[(size_t)(scroll + i)], .45f, 1.f, .55f, xplmFont_Basic);
            if (most) text(r - 92, y, std::to_string(scroll + 1) + " to " + std::to_string(scroll + ROWS < rows_total ? scroll + ROWS : rows_total) + " of " + std::to_string(rows_total), .6f, .6f, .6f);
        }
        int by = b + 60;
        if (!answer.empty()) text(x, by + 8, answer, 1.f, .9f, .5f);
        bool ask = up && field("ask") == "1";
        button(x, by, 68, "Weather", "WX", ask);
        button(x + 74, by, 58, "Stand", "GATE", ask);
        button(x + 138, by, 82, "Next flight", "NEXT", ask);
        button(x + 226, by, 22, "-", "less", ask);
        button(x + 250, by, 98, "Delay " + std::to_string(dly) + " min", "DLY", ask);
        button(x + 350, by, 22, "+", "more", ask);
        button(x, by - 28, 180, up ? "Show Dispatcher" : "Start Dispatcher", "open", true);
        if (!field("plan").empty()) button(x + 192, by - 28, 180, "Load flight plan into FMS", "plan", up);
    } catch (...) {}
}

static int click(XPLMWindowID, int x, int y, XPLMMouseStatus s, void *) {
    try {
        std::string hit;
        for (auto &q : btns)
            if (q.on && x >= q.l && x <= q.r && y <= q.t && y >= q.b) hit = q.what;
        if (s == xplm_MouseDown) pressed = hit;
        if (s != xplm_MouseUp) return 1;
        std::string p = pressed;
        pressed.clear();
        if (p.empty() || p != hit) return 1;
        if (p == "less") dly = dly > 5 ? dly - 5 : 5;
        else if (p == "more") dly = dly < 180 ? dly + 5 : 180;
        else if (p == "DLY") do_ask("DLY" + std::to_string(dly));
        else if (p == "open") do_open();
        else if (p == "plan") answer = "Asking for the plan", send_line("{\"plan\":1}");
        else do_ask(p);
    } catch (...) {}
    return 1;
}

static int wheel(XPLMWindowID, int, int, int, int n, void *) {
    scroll -= n;
    if (scroll < 0) scroll = 0;
    return 1;
}
static int click_none(XPLMWindowID, int, int, XPLMMouseStatus, void *) { return 1; }
static void key_none(XPLMWindowID, char, XPLMKeyFlags, char, void *, int) {}
static XPLMCursorStatus cursor(XPLMWindowID, int, int, void *) { return xplm_CursorDefault; }

static void place_window() {
    if (!win) return;
    if (in_vr) { XPLMSetWindowPositioningMode(win, xplm_WindowVR, -1); return; }
    int l, t, r, b;
    XPLMGetScreenBoundsGlobal(&l, &t, &r, &b);
    XPLMSetWindowPositioningMode(win, xplm_WindowPositionFree, -1);
    XPLMSetWindowGeometry(win, l + 60, t - 100, l + 60 + W_W, t - 100 - W_H);
}

static void toggle_window() {
    if (win) {
        bool vis = !XPLMGetWindowIsVisible(win);
        XPLMSetWindowIsVisible(win, vis);
        if (vis) XPLMBringWindowToFront(win);
        return;
    }
    XPLMCreateWindow_t p = {};
    p.structSize = sizeof p;
    p.left = 100; p.top = 600; p.right = 100 + W_W; p.bottom = 600 - W_H;
    p.visible = 1;
    p.drawWindowFunc = draw;
    p.handleMouseClickFunc = click;
    p.handleRightClickFunc = click_none;
    p.handleKeyFunc = key_none;
    p.handleCursorFunc = cursor;
    p.handleMouseWheelFunc = wheel;
    p.layer = xplm_WindowLayerFloatingWindows;
    p.decorateAsFloatingWindow = xplm_WindowDecorationRoundRectangle;
    win = XPLMCreateWindowEx(&p);
    if (!win) return;
    XPLMSetWindowTitle(win, "Dispatcher");
    XPLMSetWindowResizingLimits(win, W_W, W_H, W_W, W_H);
    place_window();
}

// ── what the program asks for ───────────────────────────────────────────────
static void write_ref(const std::string &id, const std::string &name, const std::string &data) {
    bool ok = false;
    std::string raw;
    for (const char *w : WRITABLE) ok = ok || name == w;
    if (ok && unb64(data, raw) && raw.size() < 4096) {
        XPLMDataRef r = XPLMFindDataRef(name.c_str());
        ok = r && (XPLMGetDataRefTypes(r) & xplmType_Data) && XPLMCanWriteDataRef(r);
        if (ok) XPLMSetDatab(r, (void *)raw.data(), 0, (int)raw.size());
    } else ok = false;
    send_line("{\"done\":{\"id\":" + std::to_string(atoi(id.c_str())) + ",\"ok\":" + (ok ? "1" : "0") + "}}");
}

static void load_plan(const std::string &name, const std::string &data) {
    typedef void (*load_f)(int, const char *, unsigned int);
    typedef int (*count_f)(int);
    load_f load = (load_f)XPLMFindSymbol("XPLMLoadFMSFlightPlan");           // XPLM 4.1
    count_f count = (count_f)XPLMFindSymbol("XPLMCountFMSFlightPlanEntries");
    std::string raw, route = name.substr(0, name.find_last_of('.'));
    if (!load || !count) answer = "Needs X-Plane 12.1. In the MCDU: INIT, CO RTE " + route;
    else if (td.gnd && !XPLMGetDatai(td.gnd)) answer = "The plan is loaded on the ground only";
    else if (!unb64(data, raw) || raw.empty()) answer = "The plan did not arrive whole";
    else {
        load(0, raw.data(), (unsigned int)raw.size());
        int n = count(0);                                                    // 0: the pilot's active plan
        answer = n > 0 ? route + " sent to the FMS: " + std::to_string(n) + " entries. Check the F-PLN page" : "Not taken. In the MCDU: INIT, CO RTE " + route;
    }
    say("flight plan: " + answer);
    send_line("{\"note\":" + jstr("flight plan " + name + ": " + answer) + "}");
}

static void take(const std::string &line) {
    std::vector<std::string> p = split(line, '\t');
    if (p[0] == "W") {
        std::map<std::string, Ref> keep;
        for (size_t i = 1; i < p.size() && keep.size() < WANT_MAX; i++)
            if (p[i].size() >= 3 && p[i].size() <= 200) {
                auto it = refs.find(p[i]);
                if (it != refs.end()) keep[p[i]] = std::move(it->second);
                else keep[p[i]];
            }
        refs.swap(keep);
    } else if (p[0] == "U" && p.size() == 3) {
        std::string v = unesc(p[2]);
        if (p[1] == "answer") { if (!v.empty()) answer = v; }
        else {
            if (p[1] == "msg" && field("msg") != v) scroll = 0;
            ui[p[1]] = v;
        }
    } else if (p[0] == "S" && p.size() == 4) write_ref(p[1], p[2], p[3]);
    else if (p[0] == "F" && p.size() == 3) load_plan(unesc(p[1]), p[2]);
}

// ── X-Plane's callbacks ─────────────────────────────────────────────────────
static XPLMFlightLoopID loop_id = nullptr;
static int seen_session = 0;
static float next_small = 0, next_big = 0;

static float on_loop(float, float, int, void *) {
    try {
        td_frame();
        if (net.state != LINK_UP) return -1.f;
        std::vector<std::string> in;
        int session;
        {
            Hold h(net.lock);                               // lines and the connection they came on belong together
            session = net.session;
            in.swap(net.in);
        }
        if (seen_session != session) {                      // a new connection: say hello, send everything again
            seen_session = session;
            refs.clear();
            ui.clear();
            next_small = next_big = 0;
            int xp = 0, sdk = 0;
            XPLMHostApplicationID h;
            XPLMGetVersions(&xp, &sdk, &h);
            send_line("{\"hello\":{\"ver\":\"" ACD_VERSION "\",\"xp\":" + std::to_string(xp) + ",\"sdk\":" + std::to_string(sdk) +
                      ",\"os\":\"" + (IBM ? "win" : "linux") + "\"}}");
        }
        for (auto &l : in) take(l);
        float now = XPLMGetElapsedTime();
        if (now >= next_small) {
            bool big = now >= next_big;
            next_small = now + SAMPLE_S;
            if (big) next_big = now + SAMPLE_BIG_S;
            sample(now, big);
        } else if (!in.empty()) sample(now, false);         // newly wanted datarefs are answered at once
    } catch (...) {}
    return -1.f;
}

static int on_command(XPLMCommandRef c, XPLMCommandPhase ph, void *) {
    if (ph != xplm_CommandBegin) return 1;
    try {
        if (c == cmds[0]) toggle_window();
        else if (c == cmds[1]) do_open();
        else if (c == cmds[2]) do_ask("WX");
        else if (c == cmds[3]) do_ask("GATE");
        else if (c == cmds[4]) do_ask("NEXT");
    } catch (...) {}
    return 1;
}

PLUGIN_API int XPluginStart(char *name, char *sig, char *desc) {
    strcpy(name, "Dispatcher");
    strcpy(sig, "dispatcher.link");
    strcpy(desc, "Flight following, company messages and landing rate for Dispatcher. Version " ACD_VERSION ".");
    try {
        if (XPLMHasFeature("XPLM_USE_NATIVE_PATHS")) XPLMEnableFeature("XPLM_USE_NATIVE_PATHS", 1);
        if (XPLMHasFeature("XPLM_WANTS_DATAREF_NOTIFICATIONS")) XPLMEnableFeature("XPLM_WANTS_DATAREF_NOTIFICATIONS", 1);
        char b[1024] = {};
        XPLMGetSystemPath(b);
        xp_dir = b;
        static const char *const N[5][2] = {{"dispatcher/window", "Show or hide the Dispatcher window"}, {"dispatcher/open", "Start or show Dispatcher"},
            {"dispatcher/ask_weather", "Ask operations: weather"}, {"dispatcher/ask_stand", "Ask operations: stand"}, {"dispatcher/ask_next", "Ask operations: next flight"}};
        for (int i = 0; i < 5; i++) {
            cmds[i] = XPLMCreateCommand(N[i][0], N[i][1]);
            XPLMRegisterCommandHandler(cmds[i], on_command, 1, nullptr);
        }
        menu_item = XPLMAppendMenuItem(XPLMFindPluginsMenu(), "Dispatcher", nullptr, 0);
        menu = XPLMCreateMenu("Dispatcher", XPLMFindPluginsMenu(), menu_item, nullptr, nullptr);
        XPLMAppendMenuItemWithCommand(menu, "Show or hide the window", cmds[0]);
        XPLMAppendMenuItemWithCommand(menu, "Start or show Dispatcher", cmds[1]);
        td_init();
        pub_start();
    } catch (...) { return 0; }
    return 1;
}

PLUGIN_API void XPluginStop(void) {
    net_stop();
    pub_stop();
    for (auto &c : cmds)
        if (c) XPLMUnregisterCommandHandler(c, on_command, 1, nullptr);
    if (win) XPLMDestroyWindow(win), win = nullptr;
    if (menu) XPLMDestroyMenu(menu), menu = nullptr;
    if (menu_item >= 0) XPLMRemoveMenuItem(XPLMFindPluginsMenu(), menu_item), menu_item = -1;
}

PLUGIN_API int XPluginEnable(void) {
    // Switched on again in the middle of a flight: no "aircraft loaded" message will come
    if (td.t && XPLMGetDataf(td.t) > 1.f) flight_loaded = true;
    XPLMCreateFlightLoop_t p = {};
    p.structSize = sizeof p;
    p.phase = xplm_FlightLoop_Phase_AfterFlightModel;
    p.callbackFunc = on_loop;
    loop_id = XPLMCreateFlightLoop(&p);
    if (!loop_id || !net_start()) return 0;
    XPLMScheduleFlightLoop(loop_id, -1.f, 1);
    say("version " ACD_VERSION " ready");
    return 1;
}

PLUGIN_API void XPluginDisable(void) {
    if (loop_id) XPLMDestroyFlightLoop(loop_id), loop_id = nullptr;
    net_stop();
    try { td_reset(); } catch (...) {}
    if (win) XPLMSetWindowIsVisible(win, 0);
}

PLUGIN_API void XPluginReceiveMessage(XPLMPluginID, int msg, void *param) {
    if (msg == XPLM_MSG_PLANE_LOADED && param == nullptr) {     // 0: the user's aircraft
        flight_loaded = true;
        for (auto &q : refs) q.second.look = -1e9f;             // a new aircraft brings its own datarefs
    } else if (msg == XPLM_MSG_AIRPORT_LOADED) flight_loaded = true;
    else if (msg == XPLM_MSG_DATAREFS_ADDED) {
        for (auto &q : refs)
            if (!q.second.r) q.second.look = -1e9f;
    } else if (msg == XPLM_MSG_ENTERED_VR) in_vr = true, place_window();
    else if (msg == XPLM_MSG_EXITING_VR) in_vr = false, place_window();
}

#if IBM
BOOL APIENTRY DllMain(HMODULE, DWORD, LPVOID) { return TRUE; }
#endif
