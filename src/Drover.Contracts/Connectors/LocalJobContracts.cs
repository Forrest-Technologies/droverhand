namespace Drover.Contracts.Connectors;

/// <summary>
/// Limits the server and the connector on a person's computer both apply to the four <c>local.*</c> jobs. The
/// connector checks them again on its side, so the server cannot widen them.
/// </summary>
public static class ConnectorLimits
{
    #region Constants

    /// <summary>The most bytes <c>local.read_file</c> reads and <c>local.write_file</c> writes: one mebibyte.</summary>
    public const int MaxFileBytes = 1024 * 1024;

    /// <summary>The most entries <c>local.list_files</c> returns for one folder.</summary>
    public const int MaxListEntries = 1000;

    /// <summary>The most characters of a <c>local.run</c> command line.</summary>
    public const int MaxCommandCharacters = 16 * 1024;

    /// <summary>The most characters of a path a job names.</summary>
    public const int MaxPathCharacters = 1024;

    /// <summary>The most characters of a <c>local.agent</c> prompt.</summary>
    public const int MaxPromptCharacters = 64 * 1024;

    #endregion
}


/// <summary>The wire names of the job kinds the connector runs.</summary>
public static class ConnectorJobKinds
{
    #region Constants

    public const string Run = "run";

    public const string ReadFile = "read_file";

    public const string WriteFile = "write_file";

    public const string ListFiles = "list_files";

    public const string Agent = "agent";

    #endregion
}


/// <summary>
/// The request of a <c>run</c> job: a command line, the offered folder to run it in (by name or path, null for the
/// first offered folder), and the seconds after which the connector stops it with its whole process tree.
/// </summary>
public sealed record LocalRunJob(
    [property: JsonPropertyName("command")] string Command,
    [property: JsonPropertyName("folder")] string? Folder,
    [property: JsonPropertyName("timeoutSeconds")] int TimeoutSeconds);


/// <summary>
/// The request of an <c>agent</c> job: a prompt for an agent program installed on the computer, by the name the
/// connector reported (null for its first), the offered folder it works in, the conversation it belongs to, and the
/// seconds after which the connector stops it. The server never sends a command line.
/// </summary>
public sealed record LocalAgentJob(
    [property: JsonPropertyName("prompt")] string Prompt,
    [property: JsonPropertyName("agent")] string? Agent,
    [property: JsonPropertyName("folder")] string? Folder,
    [property: JsonPropertyName("conversation")] string Conversation,
    [property: JsonPropertyName("timeoutSeconds")] int TimeoutSeconds);


/// <summary>
/// The result of an <c>agent</c> job: why the agent stopped (<c>end_turn</c>, <c>max_tokens</c>,
/// <c>max_turn_requests</c>, <c>refusal</c> or <c>cancelled</c>) and its whole answer. Its message and activity arrived
/// as output chunks before it.
/// </summary>
public sealed record LocalAgentResult(
    [property: JsonPropertyName("agent")] string Agent,
    [property: JsonPropertyName("stopReason")] string StopReason,
    [property: JsonPropertyName("message")] string Message,
    [property: JsonPropertyName("error")] string? Error = null);


/// <summary>The request of a <c>read_file</c> or <c>list_files</c> job. A relative path is relative to the first offered folder.</summary>
public sealed record LocalPathJob([property: JsonPropertyName("path")] string? Path);


/// <summary>The request of a <c>write_file</c> job.</summary>
public sealed record LocalWriteFileJob(
    [property: JsonPropertyName("path")] string Path,
    [property: JsonPropertyName("content")] string Content);


/// <summary>The result of a <c>run</c> job. Its output arrived as output chunks before it.</summary>
public sealed record LocalRunResult(
    [property: JsonPropertyName("exitCode")] int? ExitStatus,
    [property: JsonPropertyName("timedOut")] bool TimedOut,
    [property: JsonPropertyName("platform")] string? Platform = null);


/// <summary>The result of a <c>read_file</c> job. <see cref="Content"/> is null for a binary file.</summary>
public sealed record LocalReadFileResult(
    [property: JsonPropertyName("path")] string Path,
    [property: JsonPropertyName("content")] string? Content,
    [property: JsonPropertyName("size")] long Size,
    [property: JsonPropertyName("binary")] bool Binary);


/// <summary>The result of a <c>write_file</c> job.</summary>
public sealed record LocalWriteFileResult(
    [property: JsonPropertyName("path")] string Path,
    [property: JsonPropertyName("bytes")] long Bytes);


/// <summary>One entry of a <c>list_files</c> result. <see cref="Kind"/> is <c>file</c>, <c>folder</c> or <c>link</c>.</summary>
public sealed record LocalFileEntry(
    [property: JsonPropertyName("name")] string Name,
    [property: JsonPropertyName("kind")] string Kind,
    [property: JsonPropertyName("size")] long? Size);


/// <summary>The result of a <c>list_files</c> job. With no path, the entries are the offered folders.</summary>
public sealed record LocalListFilesResult(
    [property: JsonPropertyName("path")] string? Path,
    [property: JsonPropertyName("entries")] IReadOnlyList<LocalFileEntry> Entries,
    [property: JsonPropertyName("truncated")] bool Truncated);


/// <summary>An error result of any job: the connector's own sentence for the model.</summary>
public sealed record LocalJobError([property: JsonPropertyName("error")] string Error);
