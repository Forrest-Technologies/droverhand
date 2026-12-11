namespace Drover.Companion;

/// <summary>
/// Writes the companion's log lines to Android's log. A line carries the kind of an exception and never its
/// message, which could quote what a screen showed or what was typed.
/// </summary>
public sealed class AndroidLog : ILogger
{
    #region Constants

    private const string Tag = "DroverCompanion";

    #endregion

    #region Interface Implementations

    public IDisposable? BeginScope<TState>(TState state)
        where TState : notnull => null;

    public bool IsEnabled(LogLevel logLevel) => logLevel >= LogLevel.Information;

    public void Log<TState>(LogLevel logLevel, EventId eventId, TState state, Exception? exception, Func<TState, Exception?, string> formatter)
    {
        if (!IsEnabled(logLevel))
        {
            return;
        }

        var line = exception is null ? formatter(state, null) : $"{formatter(state, null)} ({exception.GetType().Name})";
        var priority = logLevel switch
        {
            >= LogLevel.Error => Android.Util.LogPriority.Error,
            LogLevel.Warning => Android.Util.LogPriority.Warn,
            _ => Android.Util.LogPriority.Info,
        };
        Android.Util.Log.WriteLine(priority, Tag, line);
    }

    #endregion
}
