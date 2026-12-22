#include "pch.h"
#include "Desktop.h"
#include "Host.h"
#include "Storage.h"
#include "resource.h"

#include "NativeModules.h"

#include <fstream>

// Themed system dialogs.
#pragma comment(linker, "/manifestdependency:\"type='win32' name='Microsoft.Windows.Common-Controls' version='6.0.0.0' processorArchitecture='*' publicKeyToken='6595b64144ccf1df' language='*'\"")

namespace rn = winrt::Microsoft::ReactNative;

namespace {

constexpr wchar_t kProduct[] = L"DroverHand";

struct HostPackage : winrt::implements<HostPackage, rn::IReactPackageProvider> {
    void CreatePackage(rn::IReactPackageBuilder const &builder) noexcept { AddAttributedModules(builder, true); }
};

std::wstring LogFile() {
    std::wstring path(MAX_PATH, L'\0');
    path.resize(GetEnvironmentVariableW(L"DROVER_LOG", path.data(), MAX_PATH));
    return path;
}

void Configure(rn::ReactInstanceSettings const &settings) {
    settings.PackageProviders().Append(winrt::make<HostPackage>());
    settings.BundleRootPath(L"file://" + drover::ProgramFolder().wstring() + L"\\Bundle\\");
    settings.JavaScriptBundleFile(L"index.windows");
    settings.UseFastRefresh(false);
    settings.UseDirectDebugger(false);
    settings.UseDeveloperSupport(false);
    // Off unless a developer names a file. Error text can hold conversation content.
    if (const auto path = std::make_shared<std::wstring>(LogFile()); !path->empty()) {
        settings.NativeLogger([path](rn::LogLevel level, winrt::hstring const &message) {
            if (level < rn::LogLevel::Warning) return;
            std::ofstream(*path, std::ios::app) << winrt::to_string(message) << '\n';
        });
    }
}

void SetIcon(HWND hwnd, HINSTANCE instance) {
    for (const auto &[kind, metric] : {std::pair{ICON_BIG, SM_CXICON}, std::pair{ICON_SMALL, SM_CXSMICON}}) {
        const int size = GetSystemMetricsForDpi(metric, GetDpiForWindow(hwnd));
        const auto icon = LoadImageW(instance, MAKEINTRESOURCEW(IDI_APP), IMAGE_ICON, size, size, LR_SHARED);
        SendMessageW(hwnd, WM_SETICON, kind, reinterpret_cast<LPARAM>(icon));
    }
}

} // namespace

_Use_decl_annotations_ int CALLBACK wWinMain(HINSTANCE instance, HINSTANCE, PWSTR, int) {
    winrt::init_apartment(winrt::apartment_type::single_threaded);
    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    if (drover::Host::HandOver()) return 0;

    const auto app = rn::ReactNativeAppBuilder().Build();
    Configure(app.ReactNativeHost().InstanceSettings());

    const auto window = app.AppWindow();
    window.Title(kProduct);
    window.Resize({1180, 800});
    const HWND hwnd = winrt::Microsoft::UI::GetWindowFromWindowId(window.Id());
    SetIcon(hwnd, instance);
    drover::Host::Shared().Attach(hwnd);

    app.ReactViewOptions().ComponentName(L"Drover");
    app.Start();
    drover::DesktopHelper::Shared().Close();
    return 0;
}
