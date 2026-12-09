namespace Drover.Adapters.Tests.Support;

/// <summary>
/// The raw stream of one started Docker exec, kept in a fixture. <see cref="Path"/> is the start call's path,
/// <see cref="Output"/> is every byte the engine sent after the headers (the framed standard output and error), and
/// <see cref="Input"/> is every byte the adapter wrote. A stream with <see cref="HoldsOpen"/> did not end by itself in
/// the capture: it ended when a later exec killed its process, so a replay keeps it open until another exec starts
/// or the caller stops reading.
/// </summary>
public sealed record RecordedExecOutput(string Path, byte[] Output, byte[] Input, bool HoldsOpen)
{
    #region Public Methods

    public static RecordedExecOutput Parse(JsonElement element) =>
        new(
            element.GetProperty("path").GetString()!,
            element.TryGetProperty("output_base64", out var output) ? output.GetBytesFromBase64() : [],
            element.TryGetProperty("input_base64", out var input) ? input.GetBytesFromBase64() : [],
            element.TryGetProperty("holds_open", out var holds) && holds.GetBoolean());

    #endregion
}
