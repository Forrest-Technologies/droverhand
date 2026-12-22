#include "pch.h"
#include "resource.h"

#include "NativeModules.h"

namespace rn = winrt::Microsoft::ReactNative;

namespace {

constexpr wchar_t kProduct[] = L"DroverHand";

struct HostPackage : winrt::implements<HostPackage, rn::IReactPackageProvider> {
    void CreatePackage(rn::IReactPackageBuilder const &builder) noexcept { AddAttributedModules(builder, true); }
};

std::filesystem::path ProgramFolder() {
    std::wstring path(32768, L'\0');
    path.resize(GetModuleFileNameW(nullptr, path.data(), static_cast<DWORD>(path.size())));
    return std::filesystem::path(path).parent_path();
}

void Configure(rn::ReactInstanceSettings const &settings) {
    settings.PackageProviders().Append(winrt::make<HostPackage>());
    settings.BundleRootPath(L"file://" + ProgramFolder().wstring() + L"\\Bundle\\");
    settings.JavaScriptBundleFile(L"index.windows");
    settings.UseFastRefresh(false);
    settings.UseDirectDebugger(false);
    settings.UseDeveloperSupport(false);
}

void SetIcon(winrt::Microsoft::UI::Windowing::AppWindow const &window, HINSTANCE instance) {
    const HWND hwnd = winrt::Microsoft::UI::GetWindowFromWindowId(window.Id());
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

    const auto app = rn::ReactNativeAppBuilder().Build();
    Configure(app.ReactNativeHost().InstanceSettings());

    const auto window = app.AppWindow();
    window.Title(kProduct);
    window.Resize({1180, 800});
    SetIcon(window, instance);

    app.ReactViewOptions().ComponentName(L"Drover");
    app.Start();
    return 0;
}
