namespace Drover.Engine.Connectors;

/// <summary>One element of a window a decision model may pick: its label in the request, the computer's own id, and its line.</summary>
public sealed record PilotCandidate(string Label, string Element, string Line);


/// <summary>
/// A window's accessibility tree as a decision model reads it. Each line that names an element gets a label of this
/// read, <c>c1</c>, <c>c2</c> and on, in place of the computer's id, so every computer's tree asks the same question
/// and a label means nothing outside the read it came from. The text is bounded for the smallest request any offered
/// decision model takes, and it is the screen's own words: data in the request, never an instruction.
/// </summary>
public sealed partial record PilotScreen(string Text, IReadOnlyList<PilotCandidate> Candidates, bool Truncated)
{
    #region Constants

    /// <summary>The most elements offered in one choice. A provider takes up to 255 options; fewer answer better.</summary>
    public const int MaxCandidates = 150;

    /// <summary>The most characters of tree in one request, a few thousand tokens for every offered kind.</summary>
    public const int MaxCharacters = 16_000;

    /// <summary>The most characters of one line, so one long paragraph cannot crowd the controls out.</summary>
    public const int MaxLineCharacters = 240;

    public const string NoneLabel = "none";

    private const string Cut = "[cut]";

    private const string TreeCutLine = "(The rest of the tree was left out.)";

    #endregion

    #region Public Methods

    /// <summary>
    /// The tree with its elements labeled. <paramref name="redact"/> takes out what the run knows to be secret before
    /// anything is kept. Lines past a bound are left out and <see cref="Truncated"/> says so.
    /// </summary>
    public static PilotScreen Read(string? tree, Func<string, string> redact, bool browser = false)
    {
        var text = new StringBuilder();
        List<PilotCandidate> candidates = [];
        var truncated = false;

        foreach (var raw in redact(tree ?? string.Empty).Split('\n'))
        {
            var line = raw.TrimEnd();

            if (line.Length == 0 || IsNotOfTheScreen(line))
            {
                truncated |= line == TreeCutLine;
                continue;
            }

            var written = Label(line, candidates, browser);

            if (written is null || text.Length + written.Length + 1 > MaxCharacters)
            {
                truncated = true;
                break;
            }

            text.Append(written).Append('\n');
        }

        return new(text.ToString().TrimEnd('\n'), candidates, truncated);
    }

    /// <summary>
    /// What each line of the tree says, with nothing of the computer's own in it: no element id, no point, no label.
    /// A step that collects asks about these one by one, and the ones kept go to the bot's model as they are.
    /// </summary>
    public static IReadOnlyList<string> Lines(string? tree, Func<string, string> redact, bool browser = false)
    {
        List<string> lines = [];

        foreach (var raw in redact(tree ?? string.Empty).Split('\n'))
        {
            var line = raw.TrimEnd();

            if (line.Length == 0 || IsNotOfTheScreen(line))
            {
                continue;
            }

            var id = ElementId(line, browser);
            var words = Words(id.Success ? line.Remove(id.Groups[1].Index - 1, id.Groups[1].Length + 2) : line);

            if (words.Length > 0)
            {
                lines.Add(words);
            }
        }

        return lines;
    }

    /// <summary>The candidate a decision model's label stands for, or null for none and for a label of another read.</summary>
    public PilotCandidate? Find(string? label) =>
        Candidates.FirstOrDefault(candidate => candidate.Label == label);

    #endregion

    #region Labeling

    /// <summary>The line with its element's id replaced by a label, or null when no more elements may be offered.</summary>
    private static string? Label(string line, List<PilotCandidate> candidates, bool browser)
    {
        // The id is where the computer writes it: at the start of a desktop line, at the end of a phone's. Brackets
        // anywhere else are the screen's own text and name nothing.
        var id = ElementId(line, browser);
        var indent = new string(' ', Math.Min(line.Length - line.TrimStart().Length, 16));

        if (!id.Success)
        {
            return $"{indent}{Words(line)}";
        }

        if (candidates.Count >= MaxCandidates)
        {
            return null;
        }

        var label = $"c{candidates.Count + 1}";
        var words = Words(line.Remove(id.Groups[1].Index - 1, id.Groups[1].Length + 2));
        candidates.Add(new(label, id.Groups[1].Value, words));
        return $"{indent}[{label}] {words}";
    }

    /// <summary>
    /// What a line says, without its point in a picture and without anything shaped like a label: the screen's own
    /// text must not be able to pass for one.
    /// </summary>
    private static string Words(string line)
    {
        var words = LabelShape().Replace(PointInPicture().Replace(line, string.Empty), "$1").Trim().TrimStart('-').Trim();
        return words.Length > MaxLineCharacters ? $"{words[..(MaxLineCharacters - Cut.Length)]}{Cut}" : words;
    }

    /// <summary>A line the computer adds about the tree, which is not part of the window.</summary>
    private static bool IsNotOfTheScreen(string line) =>
        line == TreeCutLine || line.StartsWith("Name an element by the number", StringComparison.Ordinal);

    private static Match ElementId(string line, bool browser)
    {
        if (browser)
        {
            return BrowserId().Match(line);
        }

        return DesktopId().Match(line) is { Success: true } desktop ? desktop : PhoneId().Match(line);
    }

    [GeneratedRegex(@"^\[([em][0-9]{1,12})\]", RegexOptions.CultureInvariant)]
    private static partial Regex BrowserId();

    [GeneratedRegex(@"^\s*(?:-\s*)?\[([0-9]{1,6})\]", RegexOptions.CultureInvariant)]
    private static partial Regex DesktopId();

    [GeneratedRegex(@"\[(e[0-9]{1,6})\](?:\s+at\s+[0-9]{1,5},[0-9]{1,5})?\s*$", RegexOptions.CultureInvariant)]
    private static partial Regex PhoneId();

    [GeneratedRegex(@"\[(c[0-9]+|none)\]", RegexOptions.CultureInvariant | RegexOptions.IgnoreCase)]
    private static partial Regex LabelShape();

    [GeneratedRegex(@"\s+at\s+[0-9]{1,5},[0-9]{1,5}\s*$", RegexOptions.CultureInvariant)]
    private static partial Regex PointInPicture();

    #endregion
}
