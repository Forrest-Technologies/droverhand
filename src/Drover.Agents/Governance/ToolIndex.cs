namespace Drover.Agents.Governance;

/// <summary>
/// The search behind <c>tools_find</c>: the run's unlisted tools, grouped by the tool connection they come from, and
/// ranked for a query with BM25 over the tool's name, its group, its description and its argument names. Matching is
/// by crude stems (case, plurals and word endings are ignored), with no model call, so it is cheap and the same for
/// every provider.
/// </summary>
public sealed class ToolIndex
{
    #region Private Fields

    private static readonly HashSet<string> fillerWords =
        new(["the", "an", "and", "or", "of", "to", "in", "on", "for", "with", "by", "is", "it", "this", "that", "be", "as", "at", "from", "my", "me", "a"], StringComparer.Ordinal);

    private readonly List<Entry> entries;

    private readonly Dictionary<string, double> documentFrequency = [];

    private readonly double averageLength;

    #endregion

    #region Constants

    private const double NameWeight = 3;

    private const double GroupWeight = 2;

    private const double DescriptionWeight = 1;

    private const double ArgumentWeight = 0.5;

    private const double K1 = 1.2;

    private const double B = 0.75;

    private const int StemLength = 5;

    private const int SampleSize = 6;

    #endregion

    #region Constructors

    public ToolIndex(IEnumerable<AIFunction> tools)
    {
        entries = [.. tools.Select(ToEntry)];

        foreach (var term in entries.SelectMany(entry => entry.Terms.Keys))
        {
            documentFrequency[term] = documentFrequency.GetValueOrDefault(term) + 1;
        }

        averageLength = entries.Count == 0 ? 1 : Math.Max(1, entries.Average(entry => entry.Length));
        Groups =
        [
            .. entries
                .GroupBy(entry => entry.Group, StringComparer.Ordinal)
                .OrderBy(group => group.Key, StringComparer.Ordinal)
                .Select(group => new ToolGroup(group.Key, group.Count(), [.. group.Take(SampleSize).Select(entry => ShortName(entry.Tool.Name))])),
        ];
    }

    #endregion

    #region Properties

    /// <summary>The tool connections the unlisted tools come from, by name, with how many tools each holds.</summary>
    public IReadOnlyList<ToolGroup> Groups { get; }

    #endregion

    #region Public Methods

    /// <summary>The group of this name, ignoring case, or null.</summary>
    public string? FindGroup(string name) =>
        Groups.FirstOrDefault(group => string.Equals(group.Name, name.Trim(), StringComparison.OrdinalIgnoreCase))?.Name;

    /// <summary>Every tool of one group, in name order.</summary>
    public IReadOnlyList<AIFunction> InGroup(string group) =>
        [.. entries.Where(entry => entry.Group == group).Select(entry => entry.Tool).OrderBy(tool => tool.Name, StringComparer.Ordinal)];

    /// <summary>
    /// The best matches for a query, best first, within one group when one is given. A query that is a tool's whole
    /// name, with or without its connection's prefix, puts that tool first. A tool matching no word is left out.
    /// </summary>
    public IReadOnlyList<AIFunction> Search(string query, string? group, int count)
    {
        var words = Terms(query).Distinct(StringComparer.Ordinal).ToList();
        var exact = query.Trim();

        return
        [
            .. entries
                .Where(entry => group is null || entry.Group == group)
                .Select(entry => (Entry: entry, Score: Score(entry, words) + (IsNamed(entry, exact) ? 1000 : 0)))
                .Where(match => match.Score > 0)
                .OrderByDescending(match => match.Score)
                .ThenBy(match => match.Entry.Tool.Name, StringComparer.Ordinal)
                .Take(count)
                .Select(match => match.Entry.Tool),
        ];
    }

    /// <summary>The group a tool belongs to: its connection's name, or the prefix of its model name.</summary>
    public static string GroupOf(AIFunction tool) =>
        tool.GetService<GovernedToolFunction>()?.Definition.Group is { Length: > 0 } group
            ? group
            : tool.Name.IndexOf("__", StringComparison.Ordinal) is > 0 and var separator ? tool.Name[..separator] : "other";

    /// <summary>A tool's name without its connection's prefix, as the model reads it in a group's sample.</summary>
    public static string ShortName(string name) =>
        name.IndexOf("__", StringComparison.Ordinal) is > 0 and var separator ? name[(separator + 2)..] : name;

    #endregion

    #region Private Methods

    private static Entry ToEntry(AIFunction tool)
    {
        var group = GroupOf(tool);
        Dictionary<string, double> terms = [];
        Add(terms, Terms(tool.Name), NameWeight);
        Add(terms, Terms(group), GroupWeight);
        Add(terms, Terms(tool.Description), DescriptionWeight);
        Add(terms, Terms(ArgumentText(tool.JsonSchema)), ArgumentWeight);
        return new(tool, group, terms, terms.Values.Sum());
    }

    private static void Add(Dictionary<string, double> terms, IEnumerable<string> words, double weight)
    {
        foreach (var word in words)
        {
            terms[word] = terms.GetValueOrDefault(word) + weight;
        }
    }

    /// <summary>The top-level argument names and their descriptions.</summary>
    private static string ArgumentText(JsonElement schema)
    {
        if (schema.ValueKind is not JsonValueKind.Object
            || !schema.TryGetProperty("properties", out var properties)
            || properties.ValueKind is not JsonValueKind.Object)
        {
            return "";
        }

        return string.Join(' ', properties.EnumerateObject().Select(property =>
            property.Value.ValueKind is JsonValueKind.Object && property.Value.TryGetProperty("description", out var description)
                && description.ValueKind is JsonValueKind.String
                ? $"{property.Name} {description.GetString()}"
                : property.Name));
    }

    private double Score(Entry entry, IReadOnlyList<string> words)
    {
        var score = 0d;

        foreach (var word in words)
        {
            if (!entry.Terms.TryGetValue(word, out var frequency))
            {
                continue;
            }

            var df = documentFrequency.GetValueOrDefault(word);
            var idf = Math.Log(1 + ((entries.Count - df + 0.5) / (df + 0.5)));
            score += idf * frequency * (K1 + 1) / (frequency + (K1 * (1 - B + (B * entry.Length / averageLength))));
        }

        return score;
    }

    private static bool IsNamed(Entry entry, string name) =>
        string.Equals(entry.Tool.Name, name, StringComparison.OrdinalIgnoreCase)
        || string.Equals(ShortName(entry.Tool.Name), name, StringComparison.OrdinalIgnoreCase);

    /// <summary>
    /// Words as crude stems: camelCase and any separator split words, case is ignored, a plural "s" is dropped, and a
    /// longer word is cut to its first five letters, so "updates", "updated" and "update" match. One-letter words and
    /// common filler words are left out.
    /// </summary>
    private static IEnumerable<string> Terms(string text)
    {
        StringBuilder word = new();

        for (var index = 0; index <= text.Length; index++)
        {
            var character = index < text.Length ? text[index] : ' ';
            var startsWord = char.IsUpper(character) && index > 0 && char.IsLower(text[index - 1]);

            if (!char.IsLetterOrDigit(character) || startsWord)
            {
                if (Stem(word.ToString()) is { } stem)
                {
                    yield return stem;
                }

                word.Clear();
            }

            if (char.IsLetterOrDigit(character))
            {
                word.Append(char.ToLowerInvariant(character));
            }
        }
    }

    private static string? Stem(string word)
    {
        if (word.Length < 2 || fillerWords.Contains(word))
        {
            return null;
        }

        if (word.Length > 3 && word.EndsWith('s') && !word.EndsWith("ss", StringComparison.Ordinal))
        {
            word = word[..^1];
        }

        return word.Length > StemLength ? word[..StemLength] : word;
    }

    #endregion

    #region Nested Types

    private sealed record Entry(AIFunction Tool, string Group, Dictionary<string, double> Terms, double Length);

    #endregion
}

/// <summary>One tool connection's unlisted tools, as <c>tools_find</c> names them to the model.</summary>
public sealed record ToolGroup(string Name, int Count, IReadOnlyList<string> Sample);
