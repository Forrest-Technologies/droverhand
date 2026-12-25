// Runs helper.py with the Python copied beside this program. DroverHand starts it with pipes.
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <windows.h>

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE previous, PWSTR command, int show) {
    // The helper starts this program again to draw a bot's pointer, while it holds the lock itself.
    if (__argc == 2 && wcscmp(__wargv[1], L"--overlay") == 0) {
        wchar_t *draw[] = {__wargv[0], L"-I", L"-B", L"-m", L"helper", L"--overlay", NULL};
        return Py_Main(6, draw);
    }
    // The name is shared with the earlier companion, which uses the same pairing.
    HANDLE lock = CreateMutexW(NULL, FALSE, L"Local\\DroverHandWindowsCompanion");
    // An earlier helper can need a moment to let go of the screen.
    DWORD held = lock ? WaitForSingleObject(lock, 5000) : WAIT_FAILED;
    if (held != WAIT_OBJECT_0 && held != WAIT_ABANDONED) return 3;
    SetProcessDPIAware();
    wchar_t *args[] = {__wargv[0], L"-I", L"-B", L"-m", L"helper", __argc > 1 ? __wargv[1] : L"0.0.0", NULL};
    int result = Py_Main(6, args);
    ReleaseMutex(lock);
    CloseHandle(lock);
    return result;
}
