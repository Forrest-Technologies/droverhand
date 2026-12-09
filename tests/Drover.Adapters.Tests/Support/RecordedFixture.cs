namespace Drover.Adapters.Tests.Support;

/// <summary>
/// A set of canned HTTP exchanges kept as JSON under Fixtures. Each file says whether it was captured
/// from the live service or written by hand from documentation, and how.
/// </summary>
public sealed class RecordedFixture
{
    #region Properties

    public required string Provenance { get; init; }

    public required string Note { get; init; }

    public required IReadOnlyList<RecordedExchange> Exchanges { get; init; }

    /// <summary>
    /// The raw streams of started execs, for an adapter that holds a connection open after the HTTP headers (Docker).
    /// Empty for every other adapter.
    /// </summary>
    public IReadOnlyList<RecordedExecOutput> Streams { get; init; } = [];

    #endregion

    #region Public Methods

    /// <summary>Reads a fixture, swapping each key of <paramref name="replacements"/> in its text for the value.</summary>
    public static RecordedFixture Load(string folder, string name, IReadOnlyDictionary<string, string>? replacements = null)
    {
        var path = Path.Combine(AppContext.BaseDirectory, "Fixtures", folder, $"{name}.json");
        var text = File.ReadAllText(path);

        foreach (var (placeholder, value) in replacements ?? new Dictionary<string, string>())
        {
            text = text.Replace(placeholder, value, StringComparison.Ordinal);
        }

        return Parse(text);
    }

    public static IEnumerable<string> AllFixturePaths() =>
        Directory.GetFiles(Path.Combine(AppContext.BaseDirectory, "Fixtures"), "*.json", SearchOption.AllDirectories);

    public static RecordedFixture Parse(string json)
    {
        using var document = JsonDocument.Parse(json);
        var root = document.RootElement;

        return new RecordedFixture
        {
            Provenance = root.GetProperty("provenance").GetString()!,
            Note = root.GetProperty("note").GetString()!,
            Exchanges = [.. root.GetProperty("exchanges").EnumerateArray().Select(RecordedExchange.Parse)],
            Streams = root.TryGetProperty("streams", out var streams)
                ? [.. streams.EnumerateArray().Select(RecordedExecOutput.Parse)]
                : [],
        };
    }

    #endregion
}
