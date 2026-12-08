namespace Drover.Engine.Tests.Mail;

/// <summary>A logger that keeps every line, for the tests that check what a warning says and does not say.</summary>
public sealed class RecordingLogger<T> : ILogger<T>
{
    #region Properties

    public List<string> Lines { get; } = [];

    #endregion

    #region Public Methods

    public IDisposable? BeginScope<TState>(TState state)
        where TState : notnull => null;

    public bool IsEnabled(LogLevel logLevel) => true;

    public void Log<TState>(
        LogLevel logLevel,
        EventId eventId,
        TState state,
        Exception? exception,
        Func<TState, Exception?, string> formatter)
    {
        lock (Lines)
        {
            Lines.Add(formatter(state, exception));
        }
    }

    #endregion
}
