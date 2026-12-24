// A window with common controls, which writes down what reached it. check.py uses it by the screen.
// "Fixture.exe LOG" shows it, and "Fixture.exe plain LOG" shows it without the password field.
// "Fixture.exe other" opens a second program's window and takes the keyboard, as a person would.
#ifndef UNICODE
#define UNICODE
#endif
#include <windows.h>
#include <commctrl.h>
#include <shellapi.h>
#include <windowsx.h>

#include <string>
#include <vector>

namespace {

enum Id { kName = 100, kSecret, kPress, kColor, kLevel, kRows, kMenu = 200 };
constexpr const wchar_t *kItems[] = {L"Export Report\u2026", L"Save Copy", L"Empty Recycle Bin", L"Copy Link"};
constexpr UINT_PTR kWatch = 1;
constexpr int kBox = 40;

std::wstring logFile;
HWND level;
LRESULT lastLevel = 10;
POINT box{20, 20};
bool holds = false;

void Say(const std::wstring &text) {
    const HANDLE file = CreateFileW(logFile.c_str(), FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                                    nullptr, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (file == INVALID_HANDLE_VALUE) return;
    char line[2048];
    const int length = WideCharToMultiByte(CP_UTF8, 0, (text + L"\n").c_str(), -1, line, sizeof(line), nullptr, nullptr);
    DWORD written = 0;
    if (length > 1) WriteFile(file, line, static_cast<DWORD>(length - 1), &written, nullptr);
    CloseHandle(file);
}

std::wstring TextOf(HWND window) {
    std::wstring text(static_cast<size_t>(GetWindowTextLengthW(window)) + 1, L'\0');
    text.resize(static_cast<size_t>(GetWindowTextW(window, text.data(), static_cast<int>(text.size()))));
    return text;
}

LRESULT CALLBACK Pad(HWND window, UINT message, WPARAM word, LPARAM data) {
    const POINT at{GET_X_LPARAM(data), GET_Y_LPARAM(data)};
    switch (message) {
    case WM_LBUTTONDOWN:
        holds = at.x >= box.x && at.x < box.x + kBox && at.y >= box.y && at.y < box.y + kBox;
        SetCapture(window);
        return 0;
    case WM_MOUSEMOVE:
        if (!holds) return 0;
        box = {at.x - kBox / 2, at.y - kBox / 2};
        InvalidateRect(window, nullptr, TRUE);
        return 0;
    case WM_LBUTTONUP:
        holds = false;
        ReleaseCapture();
        Say(L"box " + std::to_wstring(box.x) + L"," + std::to_wstring(box.y));
        return 0;
    case WM_PAINT: {
        PAINTSTRUCT paint;
        const HDC dc = BeginPaint(window, &paint);
        const RECT shape{box.x, box.y, box.x + kBox, box.y + kBox};
        FillRect(dc, &shape, static_cast<HBRUSH>(GetStockObject(BLACK_BRUSH)));
        EndPaint(window, &paint);
        return 0;
    }
    default:
        return DefWindowProcW(window, message, word, data);
    }
}

void Command(int id, int code, HWND control) {
    if (id >= kMenu && id < kMenu + static_cast<int>(ARRAYSIZE(kItems))) return Say(std::wstring(L"menu ") + kItems[id - kMenu]);
    if (id == kPress) return Say(std::wstring(L"Press me ") + (GetKeyState(VK_SHIFT) < 0 ? L"with Shift" : L"alone"));
    if (id == kName && code == EN_CHANGE) return Say(L"Name " + TextOf(control));
    if (id == kSecret && code == EN_CHANGE) return Say(L"Secret");
    if (id == kColor && code == CBN_SELCHANGE) {
        wchar_t name[32]{};
        SendMessageW(control, CB_GETLBTEXT, static_cast<WPARAM>(SendMessageW(control, CB_GETCURSEL, 0, 0)), reinterpret_cast<LPARAM>(name));
        return Say(std::wstring(L"Color ") + name);
    }
    if (id == kRows && code == LBN_DBLCLK) return Say(L"opened " + std::to_wstring(SendMessageW(control, LB_GETCARETINDEX, 0, 0)));
    if (id == kRows && code == LBN_SELCHANGE) {
        std::vector<int> rows(static_cast<size_t>(SendMessageW(control, LB_GETSELCOUNT, 0, 0)));
        SendMessageW(control, LB_GETSELITEMS, rows.size(), reinterpret_cast<LPARAM>(rows.data()));
        std::wstring text = L"rows ";
        for (const int row : rows) text += (text.back() == L' ' ? L"" : L",") + std::to_wstring(row);
        Say(text);
    }
}

LRESULT CALLBACK Main(HWND window, UINT message, WPARAM word, LPARAM data) {
    switch (message) {
    case WM_COMMAND:
        Command(LOWORD(word), HIWORD(word), reinterpret_cast<HWND>(data));
        return 0;
    case WM_TIMER:
        // A slider that a program sets does not tell its window.
        if (const LRESULT now = SendMessageW(level, TBM_GETPOS, 0, 0); now != lastLevel) Say(L"Level " + std::to_wstring(lastLevel = now));
        return 0;
    case WM_DESTROY:
        PostQuitMessage(0);
        return 0;
    default:
        return DefWindowProcW(window, message, word, data);
    }
}

HWND Put(HWND parent, const wchar_t *kind, const wchar_t *text, DWORD style, int id, RECT place) {
    const HWND made = CreateWindowExW(0, kind, text, WS_CHILD | WS_VISIBLE | style, place.left, place.top, place.right, place.bottom,
                                      parent, reinterpret_cast<HMENU>(static_cast<INT_PTR>(id)), GetModuleHandleW(nullptr), nullptr);
    SendMessageW(made, WM_SETFONT, reinterpret_cast<WPARAM>(GetStockObject(DEFAULT_GUI_FONT)), TRUE);
    return made;
}

HMENU Bar() {
    const HMENU share = CreatePopupMenu();
    AppendMenuW(share, MF_STRING, kMenu + 3, kItems[3]);
    const HMENU file = CreatePopupMenu();
    AppendMenuW(file, MF_STRING, kMenu, L"&Export Report\u2026\tCtrl+E");
    AppendMenuW(file, MF_STRING, kMenu + 1, L"&Save Copy");
    AppendMenuW(file, MF_STRING, kMenu + 2, kItems[2]);
    AppendMenuW(file, MF_POPUP, reinterpret_cast<UINT_PTR>(share), L"S&hare");
    const HMENU bar = CreateMenu();
    AppendMenuW(bar, MF_POPUP, reinterpret_cast<UINT_PTR>(file), L"&File");
    return bar;
}

void Fill(HWND window, bool plain) {
    // Windows names a field after the label in front of it.
    Put(window, L"STATIC", L"Name", 0, 0, {20, 12, 60, 18});
    Put(window, L"EDIT", L"", WS_BORDER | WS_TABSTOP | ES_AUTOHSCROLL, kName, {90, 10, 150, 22});
    if (!plain) {
        Put(window, L"STATIC", L"Secret", 0, 0, {260, 12, 50, 18});
        Put(window, L"EDIT", L"", WS_BORDER | WS_TABSTOP | ES_PASSWORD, kSecret, {320, 10, 120, 22});
    }
    Put(window, L"BUTTON", L"Press me", WS_TABSTOP, kPress, {470, 8, 110, 28});
    Put(window, L"STATIC", L"Color", 0, 0, {20, 52, 60, 18});
    const HWND color = Put(window, L"COMBOBOX", L"", WS_TABSTOP | WS_VSCROLL | CBS_DROPDOWNLIST, kColor, {90, 48, 150, 200});
    for (const auto name : {L"Red", L"Green", L"Blue"}) SendMessageW(color, CB_ADDSTRING, 0, reinterpret_cast<LPARAM>(name));
    SendMessageW(color, CB_SETCURSEL, 0, 0);
    Put(window, L"STATIC", L"Level", 0, 0, {260, 52, 50, 18});
    level = Put(window, TRACKBAR_CLASSW, L"", WS_TABSTOP, kLevel, {320, 46, 260, 32});
    SendMessageW(level, TBM_SETPOS, TRUE, lastLevel);
    Put(window, L"FixturePad", L"Pad", WS_BORDER, 0, {20, 100, 300, 300});
    const HWND rows = Put(window, L"LISTBOX", L"Rows", WS_BORDER | WS_TABSTOP | WS_VSCROLL | LBS_NOTIFY | LBS_EXTENDEDSEL, kRows, {340, 100, 240, 300});
    for (int row = 0; row < 300; ++row) SendMessageW(rows, LB_ADDSTRING, 0, reinterpret_cast<LPARAM>((L"Row " + std::to_wstring(row)).c_str()));
}

} // namespace

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE, PWSTR, int) {
    const INITCOMMONCONTROLSEX controls{sizeof(controls), ICC_BAR_CLASSES | ICC_STANDARD_CLASSES};
    InitCommonControlsEx(&controls);
    int count = 0;
    const PWSTR *words = CommandLineToArgvW(GetCommandLineW(), &count);
    if (!words || count < 2) return 1;
    const bool other = std::wstring(words[1]) == L"other";
    logFile = words[count - 1];
    WNDCLASSW kind{};
    kind.hInstance = instance;
    kind.hCursor = LoadCursorW(nullptr, IDC_ARROW);
    kind.hbrBackground = reinterpret_cast<HBRUSH>(COLOR_WINDOW + 1);
    kind.lpszClassName = L"FixturePad";
    kind.lpfnWndProc = Pad;
    RegisterClassW(&kind);
    kind.lpszClassName = L"Fixture";
    kind.lpfnWndProc = Main;
    RegisterClassW(&kind);
    const RECT place = other ? RECT{720, 60, 260, 200} : RECT{60, 60, 620, 480};
    const HWND window = CreateWindowExW(0, L"Fixture", other ? L"Another program" : L"Screen fixture", WS_OVERLAPPEDWINDOW, place.left,
                                        place.top, place.right, place.bottom, nullptr, other ? nullptr : Bar(), instance, nullptr);
    if (!window) return 1;
    if (!other) {
        Fill(window, count > 2);
        SetTimer(window, kWatch, 50, nullptr);
    }
    ShowWindow(window, SW_SHOWNORMAL);
    // Windows lets the program that had the last key come to the front. This key means nothing.
    INPUT key[2]{};
    key[0].type = key[1].type = INPUT_KEYBOARD;
    key[0].ki.wVk = key[1].ki.wVk = VK_NONAME;
    key[1].ki.dwFlags = KEYEVENTF_KEYUP;
    SendInput(2, key, sizeof(INPUT));
    SetForegroundWindow(window);
    if (!other) Say(L"ready");
    MSG message;
    while (GetMessageW(&message, nullptr, 0, 0) > 0) {
        TranslateMessage(&message);
        DispatchMessageW(&message);
    }
    return 0;
}
