namespace Drover.Connector.Cli;

/// <summary>Writes one line per job, and each warning with its reason, to the terminal the connector runs in.</summary>
public sealed class TerminalLogger(TextWriter writer, TimeProvider time) : ILogger
{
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

        var because = logLevel >= LogLevel.Warning && exception is not null ? $" ({exception.Message})" : string.Empty;
        writer.WriteLine($"{time.GetLocalNow():HH:mm:ss} {formatter(state, exception)}{because}");
    }

    #endregion
}
