/* Dispatcher.exe: starts Dispatcher with the Python in .\runtime, in this process, so Windows shows
   Dispatcher's own name and icon. Without arguments it runs Dispatcher.pyw next to it; with arguments it
   behaves like pythonw.exe (the X-Plane plugin starts "Dispatcher.exe Dispatcher.pyw").
   runtime\python313._pth fixes where Python looks for modules (it sits beside python313.dll). */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#include <wchar.h>

typedef int (*py_main_fn)(int, wchar_t **);
#define MAXP 32768

static int fail(const wchar_t *what) {
    wchar_t text[1024];
    swprintf(text, 1024, L"Dispatcher cannot start: %ls\n\nExtract the whole zip file again and start Install.", what);
    MessageBoxW(NULL, text, L"Dispatcher", MB_OK | MB_ICONERROR | MB_SETFOREGROUND);
    return 1;
}

int WINAPI wWinMain(HINSTANCE inst, HINSTANCE prev, PWSTR cmd, int show) {
    static wchar_t exe[MAXP], dir[MAXP], rt[MAXP], dll[MAXP], script[MAXP];
    (void)inst; (void)prev; (void)cmd; (void)show;
    DWORD n = GetModuleFileNameW(NULL, exe, MAXP);
    if (n == 0 || n >= MAXP) return fail(L"its own folder is not known.");
    wcscpy(dir, exe);
    wchar_t *slash = wcsrchr(dir, L'\\');
    if (!slash) return fail(L"its own folder is not known.");
    *slash = 0;
    if (swprintf(rt, MAXP, L"%ls\\runtime", dir) < 0 || swprintf(dll, MAXP, L"%ls\\python313.dll", rt) < 0 ||
        swprintf(script, MAXP, L"%ls\\Dispatcher.pyw", dir) < 0)
        return fail(L"the folder path is too long.");
    SetDllDirectoryW(rt);                               /* vcruntime140 and the rest come from runtime */
    HMODULE py = LoadLibraryExW(dll, NULL, LOAD_WITH_ALTERED_SEARCH_PATH);
    if (!py) return fail(L"runtime\\python313.dll is missing or damaged.");
    py_main_fn py_main = (py_main_fn)(void *)GetProcAddress(py, "Py_Main");
    if (!py_main) return fail(L"runtime\\python313.dll is not the right one.");
    int argc = 0;
    wchar_t **argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (!argv || argc < 1) return fail(L"Windows gave no command line.");
    argv[0] = exe;
    if (argc == 1) {
        static wchar_t *two[3];
        if (GetFileAttributesW(script) == INVALID_FILE_ATTRIBUTES) return fail(L"Dispatcher.pyw is missing.");
        two[0] = exe; two[1] = script; two[2] = NULL;
        return py_main(2, two);
    }
    return py_main(argc, argv);
}
