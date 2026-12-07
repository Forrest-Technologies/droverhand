namespace Drover.Engine.Sandboxes;

/// <summary>
/// A running command's output as text: decoded per stream (a character split across two pieces is kept whole),
/// scrubbed of the secrets the command was given, the sandbox's access token and any git credential (one split across
/// two pieces is caught too, because the tail that could start one is held back until more arrives), streamed to the
/// run as it comes, and kept up to a limit for the result.
/// </summary>
public sealed class CommandTranscript(IReadOnlyList<string> secrets, int keepPerStream, Func<ToolOutputChunk, Task> output)
{
    #region Private Fields

    private readonly StreamText stdout = new(ToolOutputChunk.Stdout, secrets, keepPerStream);

    private readonly StreamText stderr = new(ToolOutputChunk.Stderr, secrets, keepPerStream);

    #endregion

    #region Properties

    public string Stdout => stdout.Kept;

    public string Stderr => stderr.Kept;

    /// <summary>Some output was left out of <see cref="Stdout"/> or <see cref="Stderr"/>.</summary>
    public bool Truncated => stdout.Truncated || stderr.Truncated;

    /// <summary>Some output was handed on to the run, so it may already be stored as a <c>tool.output</c> event.</summary>
    public bool Streamed { get; private set; }

    #endregion

    #region Public Methods

    /// <summary>Takes one piece of output. Returns the exit code when the piece says the command ended.</summary>
    public async Task<int?> Take(CommandOutput piece)
    {
        switch (piece)
        {
            case CommandStdout data:
                await Emit(stdout, stdout.Add(data.Data.Span));
                return null;
            case CommandStderr data:
                await Emit(stderr, stderr.Add(data.Data.Span));
                return null;
            case CommandExited exited:
                return exited.ExitCode;
            default:
                return null;
        }
    }

    /// <summary>Writes what was held back. Call once, after the last piece.</summary>
    public async Task Finish()
    {
        await Emit(stdout, stdout.Flush());
        await Emit(stderr, stderr.Flush());
    }

    /// <summary>The text with every whole occurrence of the token replaced.</summary>
    public static string Scrub(string text, string token) =>
        string.IsNullOrEmpty(token) ? text : text.Replace(token, Redactor.Mark, StringComparison.Ordinal);

    /// <summary>The text with every whole occurrence of each secret replaced, the longest first.</summary>
    public static string Scrub(string text, IReadOnlyList<string> secrets) =>
        secrets.OrderByDescending(secret => secret.Length).Aggregate(text, Scrub);

    #endregion

    #region Private Methods

    private async Task Emit(StreamText stream, string text)
    {
        if (text.Length > 0)
        {
            Streamed = true;
            await output(new ToolOutputChunk(stream.Name, text));
        }
    }

    #endregion

    #region Nested Types

    private sealed class StreamText(string name, IReadOnlyList<string> secrets, int keep)
    {
        #region Private Fields

        private readonly Decoder decoder = new UTF8Encoding(false).GetDecoder();

        private readonly StringBuilder kept = new();

        private string held = string.Empty;

        #endregion

        #region Properties

        public string Name => name;

        public string Kept => kept.ToString();

        public bool Truncated { get; private set; }

        #endregion

        #region Public Methods

        /// <summary>The text that is safe to show now. The end that could be the start of the token waits.</summary>
        public string Add(ReadOnlySpan<byte> bytes)
        {
            var chars = new char[decoder.GetCharCount(bytes, flush: false)];
            decoder.GetChars(bytes, chars, flush: false);
            var text = Scrub($"{held}{new string(chars)}", secrets);
            var wait = Math.Min(text.Length, Math.Max(secrets.Select(secret => secret.Length).DefaultIfEmpty(0).Max() - 1, 0));
            held = text[^wait..];
            return Keep(text[..^wait]);
        }

        public string Flush()
        {
            var rest = new char[decoder.GetCharCount([], flush: true)];
            decoder.GetChars([], rest, flush: true);
            var text = Scrub($"{held}{new string(rest)}", secrets);
            held = string.Empty;
            return Keep(text);
        }

        #endregion

        #region Private Methods

        private string Keep(string text)
        {
            // PostgreSQL JSONB cannot store U+0000. Replace it in both the live output and the saved result.
            text = text.Replace('\0', '\uFFFD');
            var room = keep - kept.Length;

            if (text.Length > room)
            {
                Truncated = true;
            }

            kept.Append(text.AsSpan(0, Math.Min(text.Length, Math.Max(room, 0))));
            return text;
        }

        #endregion
    }

    #endregion
}
