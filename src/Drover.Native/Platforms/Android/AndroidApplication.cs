namespace Drover.Native.Droid;

/// <summary>The Android process's entry: it hosts the one app every platform shares.</summary>
[Android.App.Application(
    Label = "@string/ApplicationName",
    Icon = "@mipmap/ic_launcher",
    RoundIcon = "@mipmap/ic_launcher_round",
    LargeHeap = true,
    HardwareAccelerated = true,
    AllowBackup = false,
    Theme = "@style/Theme.App.Starting")]
public sealed class AndroidApplication(nint javaReference, Android.Runtime.JniHandleOwnership transfer)
    : Uno.UI.Runtime.Android.NativeApplication(javaReference, transfer)
{
    protected override UnoPlatformHost CreateHost()
    {
        // The Vulkan swapchain can leave the surface black after rotation. Use Android's accelerated GLES path
        // until the upstream Vulkan resize and surface recovery fixes reach the supported release.
        Uno.UI.FeatureConfiguration.Rendering.UseVulkanOnSkiaAndroid = false;

        // OpenGL ES can also leave the app surface black on this model after scrolling and rotating a long chat.
        if (Android.OS.Build.Model is "CPH2749")
        {
            Uno.UI.FeatureConfiguration.Rendering.UseOpenGLOnSkiaAndroid = false;
        }

        return UnoPlatformHostBuilder.Create()
            .App(() => new App())
            .UseAndroid()
            .Build();
    }
}
