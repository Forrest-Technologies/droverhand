namespace Drover.Connector.Tests;

/// <summary>Keeps every line logged, with its exception's text, so a test can say what never reached a log.</summary>
public sealed class RecordingLogger : ILogger
{
    #region Properties

    public ConcurrentQueue<string> Lines { get; } = new();

    #endregion

    #region Interface Implementations

    public IDisposable? BeginScope<TState>(TState state)
        where TState : notnull => null;

    public bool IsEnabled(LogLevel logLevel) => true;

    public void Log<TState>(LogLevel logLevel, EventId eventId, TState state, Exception? exception, Func<TState, Exception?, string> formatter) =>
        Lines.Enqueue($"{formatter(state, exception)} {exception}");

    #endregion
}
