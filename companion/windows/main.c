#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <windows.h>

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE previous, PWSTR command, int show) {
    HANDLE lock = CreateMutexW(NULL, FALSE, L"Local\\DroverHandWindowsCompanion");
    if (!lock || GetLastError() == ERROR_ALREADY_EXISTS) {
        MessageBoxW(NULL, L"Check the taskbar for the open companion.", L"DroverHand", MB_OK);
        return 1;
    }
    SetProcessDPIAware();
    wchar_t *args[] = {L"DroverHand.exe", L"-I", L"-B", L"-m", L"companion", NULL};
    int result = Py_Main(5, args);
    if (result) MessageBoxW(NULL, L"Extract the entire download before opening the companion.",
                            L"DroverHand could not start", MB_ICONERROR);
    CloseHandle(lock);
    return result;
}
