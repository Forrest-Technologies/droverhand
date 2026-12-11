namespace Drover.Companion.Phone;

/// <summary>
/// Writes a window's accessibility tree as the text a bot reads: one line for each node that says something or can be
/// used, indented under the line it belongs to, and each with an element id. A pictured tree also has the point at
/// each element's middle in the picture's pixels. A bot can act on any line, even text an app draws with no button of
/// its own. What a password field holds is never written. What the tree says is the screen's own text: data for the
/// bot, and nothing here reads it.
/// </summary>
public static class PhoneTree
{
    #region Constants

    /// <summary>The most nodes read from one window; the rest is left out and the tree says so.</summary>
    public const int MaxNodes = 4000;

    /// <summary>The most characters of one node's words, so a paragraph of a message or a page is read whole.</summary>
    public const int MaxTextCharacters = 1000;

    /// <summary>How deep the tree is followed. A tree deeper than this is one no person could use either.</summary>
    public const int MaxDepth = 80;

    public const string HiddenWords = "(hidden)";

    private const PhoneTraits Usable = PhoneTraits.Clickable | PhoneTraits.LongClickable | PhoneTraits.Editable | PhoneTraits.Scrollable;

    #endregion

    #region Public Methods

    /// <summary>
    /// The tree of <paramref name="root"/> as text, and the node each element id stands for. <paramref name="area"/>
    /// is the part of the display the picture shows, and <paramref name="picture"/> the picture's size: each line's
    /// point is in that picture's pixels, as a click at x and y takes it. <paramref name="includePoints"/> is false
    /// when no picture accompanies the tree, so the tree cannot imply that point actions are valid.
    /// </summary>
    public static PhoneTreeText Write(
        PhoneNode root,
        PhoneBounds area,
        ScreenSize picture,
        bool includePoints = true,
        bool sourceTruncated = false)
    {
        var text = new StringBuilder();
        Dictionary<string, int> elements = [];
        var seen = 0;
        var complete = Write(root, new Placing(area, picture), includePoints, 0, 0, text, elements, ref seen);

        if (!complete || sourceTruncated)
        {
            text.Append(ScreenJobs.TreeCutLine).Append('\n');
        }

        return new PhoneTreeText(text.ToString().TrimEnd('\n'), elements);
    }

    #endregion

    #region Private Methods

    /// <summary>False when the limit of nodes was reached and something was left out.</summary>
    private static bool Write(
        PhoneNode node,
        Placing placing,
        bool includePoints,
        int depth,
        int indent,
        StringBuilder text,
        Dictionary<string, int> elements,
        ref int seen)
    {
        if (seen >= MaxNodes)
        {
            return false;
        }

        seen++;

        // A node with no area is not on the screen, and neither is anything inside it.
        if (node.Bounds.IsEmpty || depth > MaxDepth)
        {
            return true;
        }

        var words = Words(node);
        var usable = (node.Traits & Usable) != 0 && !node.Traits.HasFlag(PhoneTraits.Disabled);

        if (words is not null || usable)
        {
            var lineStart = text.Length;
            text.Append(' ', indent * 2).Append(Kind(node.Kind));

            if (words is not null)
            {
                text.Append(" \"").Append(words).Append('"');
            }

            if (States(node.Traits) is { Length: > 0 } states)
            {
                text.Append(" (").Append(states).Append(')');
            }

            var id = $"e{elements.Count + 1}";
            text.Append(" [").Append(id).Append(']');

            if (includePoints && placing.Middle(node.Bounds) is var (x, y))
            {
                text.Append(" at ").Append(x).Append(',').Append(y);
            }

            // Keep the final line whole. No element id should point beyond the connector's text budget.
            if (text.Length > ScreenJobs.MaxTreeCharacters - ScreenJobs.TreeCutLine.Length - 1)
            {
                text.Length = lineStart;
                return false;
            }

            elements[id] = node.Key;
            text.Append('\n');
            indent++;
        }

        foreach (var child in node.Children)
        {
            if (!Write(child, placing, includePoints, depth + 1, indent, text, elements, ref seen))
            {
                return false;
            }
        }

        return true;
    }

    /// <summary>
    /// What a node says: its text, else its description. A password field's text is never read, only its description,
    /// which is its label.
    /// </summary>
    private static string? Words(PhoneNode node)
    {
        if (node.Traits.HasFlag(PhoneTraits.Password))
        {
            return Plain(node.Description) ?? HiddenWords;
        }

        return Plain(node.Text) ?? Plain(node.Description);
    }

    /// <summary>One line of plain text: no control characters, no quotes that could end the words early, cut at the limit.</summary>
    private static string? Plain(string? words)
    {
        if (string.IsNullOrWhiteSpace(words))
        {
            return null;
        }

        var plain = new StringBuilder(Math.Min(words.Length, MaxTextCharacters));
        var spaced = false;

        foreach (var character in words.Trim())
        {
            if (plain.Length >= MaxTextCharacters)
            {
                plain.Append('…');
                break;
            }

            if (char.IsWhiteSpace(character) || char.IsControl(character))
            {
                spaced = plain.Length > 0;
                continue;
            }

            if (spaced)
            {
                plain.Append(' ');
                spaced = false;
            }

            plain.Append(character == '"' ? '\'' : character);
        }

        return plain.Length == 0 ? null : plain.ToString();
    }

    /// <summary>The last part of a class name, such as Button for android.widget.Button; "node" when there is none.</summary>
    private static string Kind(string? kind)
    {
        var name = kind is null ? string.Empty : kind[(kind.LastIndexOf('.') + 1)..];
        return name.Length is > 0 and <= 64 && name.All(character => char.IsAsciiLetterOrDigit(character) || character == '_') ? name : "node";
    }

    private static string States(PhoneTraits traits)
    {
        List<string> states = [];

        if (traits.HasFlag(PhoneTraits.Password))
        {
            states.Add("password field");
        }

        if (traits.HasFlag(PhoneTraits.Checkable))
        {
            states.Add(traits.HasFlag(PhoneTraits.Checked) ? "checked" : "not checked");
        }

        if (traits.HasFlag(PhoneTraits.Selected))
        {
            states.Add("selected");
        }

        if (traits.HasFlag(PhoneTraits.Focused))
        {
            states.Add("focused");
        }

        if (traits.HasFlag(PhoneTraits.Scrollable))
        {
            states.Add("scrolls");
        }

        if (traits.HasFlag(PhoneTraits.Disabled))
        {
            states.Add("off");
        }

        return string.Join(", ", states);
    }

    #endregion

    #region Nested Types

    /// <summary>Where on the display the picture was taken, and its size.</summary>
    private readonly record struct Placing(PhoneBounds Area, ScreenSize Picture)
    {
        /// <summary>The middle of the part of a node the picture shows, in its pixels; null when it shows none of it.</summary>
        public (int X, int Y)? Middle(PhoneBounds bounds) =>
            bounds.Within(Area) is { IsEmpty: false } shown
                ? PhonePicture.InPicture(Area, Picture, shown.Left + (shown.Width / 2), shown.Top + (shown.Height / 2))
                : null;
    }

    #endregion
}


/// <summary>A window's tree as text, and for each element id in it the <see cref="PhoneNode.Key"/> of its node.</summary>
public sealed record PhoneTreeText(string Text, IReadOnlyDictionary<string, int> Elements);
