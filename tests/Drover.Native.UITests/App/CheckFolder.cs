#if !__ANDROID__ && !__IOS__
namespace Drover.Native.Checks;

/// <summary>The folder a check offers to the bots from this computer, made once for the run, and the connector's client.</summary>
internal static class CheckFolder
{
    #region Private Fields

    private static readonly Lazy<string> path = new(() =>
        Directory.CreateDirectory(System.IO.Path.Combine(System.IO.Path.GetTempPath(), $"drover-ui-check-{Environment.ProcessId}")).FullName);

    #endregion

    #region Properties

    public static string Path => path.Value;

    #endregion

    #region Public Methods

    /// <summary>A client to the test server whose certificate only this run trusts.</summary>
    public static HttpClient Client(CheckSettings settings, Uri origin)
    {
        // The connector builds its own client; here it must accept the run's certificate as the app's requests do.
#pragma warning disable RS0030
        return new HttpClient(settings.Transport()) { BaseAddress = origin, Timeout = Timeout.InfiniteTimeSpan };
#pragma warning restore RS0030
    }

    #endregion
}
#endif
