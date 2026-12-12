namespace Drover.Companion.Phone;

/// <summary>Identifies Android's actual Home window and reads through its short window-list transition.</summary>
public static class PhoneWindows
{
    #region Constants

    private const string AndroidPackage = "android";

    #endregion

    #region Public Methods

    /// <summary>Android's resolver package means the person has not selected one default Home app.</summary>
    public static string? ResolvedHome(string? package) =>
        string.Equals(package, AndroidPackage, StringComparison.Ordinal) ? null : package;

    public static bool IsHome(string? package, string? homePackage, bool isApplication) =>
        isApplication
        && homePackage is not null
        && string.Equals(package, homePackage, StringComparison.Ordinal);

    /// <summary>
    /// Reads immediately, then waits only while an expected window is missing. Each wait is cancellable and the
    /// retry count bounds the whole transition.
    /// </summary>
    public static async Task<IReadOnlyList<T>> WaitFor<T>(
        Func<IReadOnlyList<T>> read,
        Func<T, bool> expected,
        int retryCount,
        TimeSpan retryEvery,
        CancellationToken cancellationToken)
    {
        var windows = read();

        for (var retry = 0; retry < retryCount && !windows.Any(expected); retry++)
        {
            await Task.Delay(retryEvery, cancellationToken);
            windows = read();
        }

        return windows;
    }

    #endregion
}
