namespace Drover.ClaudeRunner;

/// <summary>Reads lines from a child's output, refusing a line or a whole output longer than the runner allows.</summary>
public sealed class BoundedLines(StreamReader reader, int mostLineChars, long mostChars)
{
    #region Private Fields

    private readonly char[] one = new char[1];

    private long read;

    #endregion

    #region Public Methods

    /// <summary>The next line without its line break, or null at the end. Throws <see cref="OutputTooLargeException"/> past a limit.</summary>
    public async Task<string?> Next(CancellationToken cancellation)
    {
        var line = new StringBuilder();

        while (true)
        {
            if (await reader.ReadAsync(one.AsMemory(), cancellation) == 0)
            {
                return line.Length > 0 ? line.ToString() : null;
            }

            read++;

            if (read > mostChars || line.Length >= mostLineChars)
            {
                throw new OutputTooLargeException();
            }

            if (one[0] == '\n')
            {
                return line.ToString().TrimEnd('\r');
            }

            line.Append(one[0]);
        }
    }

    #endregion
}


/// <summary>A child wrote more than the runner allows. Nothing of what it wrote is in the message.</summary>
public sealed class OutputTooLargeException() : Exception("The command line tool wrote more than the runner allows.");
