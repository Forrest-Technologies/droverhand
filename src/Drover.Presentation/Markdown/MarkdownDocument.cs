namespace Drover.Ui.Markdown;

/// <summary>
/// Turns message text into nodes that are safe to render. Three layers, each enough on its own for the common
/// attacks: the parser has raw HTML switched off, its output passes through a sanitizer with a short allowlist,
/// and only the node kinds in this namespace come out, each built from validated values.
/// </summary>
public static class MarkdownDocument
{
    #region Private Fields

    private const string LanguagePrefix = "language-";

    private static readonly HashSet<string> allowedTags =
    [
        "p", "br", "hr", "h1", "h2", "h3", "h4", "h5", "h6", "strong", "em", "del", "blockquote", "ul", "ol", "li",
        "code", "pre", "a", "img", "input", "table", "thead", "tbody", "tr", "th", "td",
    ];

    private static readonly HashSet<string> allowedAttributes =
        ["href", "src", "alt", "class", "start", "type", "checked"];

    private static readonly HashSet<string> uriAttributes = ["href", "src"];

    private static readonly HashSet<string> linkSchemes = ["http", "https", "mailto"];

    private static readonly HashSet<string> imageSchemes = ["http", "https"];

    /// <summary>Elements passed through by name. The other allowed tags become their own node kinds.</summary>
    private static readonly HashSet<string> plainElements =
    [
        "p", "br", "hr", "h1", "h2", "h3", "h4", "h5", "h6", "strong", "em", "del", "blockquote", "ul", "li",
        "code", "table", "thead", "tbody", "tr", "th", "td",
    ];

    private static readonly MarkdownPipeline pipeline = new MarkdownPipelineBuilder()
        .DisableHtml()
        .UsePipeTables()
        .UseTaskLists()
        .UseAutoLinks()
        .UseEmphasisExtras(EmphasisExtraOptions.Strikethrough)
        .Build();

    private static readonly HtmlSanitizer sanitizer = new(new HtmlSanitizerOptions
    {
        AllowedTags = allowedTags,
        AllowedAttributes = allowedAttributes,
        AllowedSchemes = linkSchemes,
        UriAttributes = uriAttributes,
    });

    #endregion

    #region Public Methods

    public static IReadOnlyList<MarkdownNode> Parse(string text)
    {
        using var html = new StringWriter(System.Globalization.CultureInfo.InvariantCulture);
        var renderer = new HtmlRenderer(html);
        renderer.ObjectRenderers.Replace<LineBreakInlineRenderer>(new ProseBreakRenderer());
        pipeline.Setup(renderer);
        renderer.Render(Markdig.Markdown.Parse(text, pipeline));
        using var document = sanitizer.SanitizeDom(html.ToString());
        return document.Body is { } body ? ConvertChildren(body) : [];
    }

    /// <summary>
    /// Finds a safe block boundary in streaming markdown text so completed leading blocks can be parsed once and
    /// reused while only the trailing block changes. Returns 0 when no safe boundary exists yet.
    /// </summary>
    public static int StablePrefixEnd(string text)
    {
        var fenceChar = '\0';
        var fenceLength = 0;
        var sawBlankLine = false;
        var lastSafeSplit = 0;
        var index = 0;

        while (index < text.Length)
        {
            var lineStart = index;
            while (index < text.Length && text[index] is not ('\n' or '\r'))
            {
                index++;
            }

            var lineEnd = index;
            if (index < text.Length)
            {
                if (text[index] is '\r' && index + 1 < text.Length && text[index + 1] is '\n')
                {
                    index += 2;
                }
                else
                {
                    index++;
                }
            }

            var line = text.AsSpan(lineStart, lineEnd - lineStart);
            var trimmedStart = TrimUpToThreeSpaces(line);

            if (fenceChar is not '\0')
            {
                if (ClosesFence(trimmedStart, fenceChar, fenceLength))
                {
                    fenceChar = '\0';
                    fenceLength = 0;
                }

                continue;
            }

            if (IsBlank(line))
            {
                sawBlankLine = true;
                continue;
            }

            if (sawBlankLine)
            {
                sawBlankLine = false;
                if (lineStart > 0 && IsSafeBlockStart(line))
                {
                    lastSafeSplit = lineStart;
                }
            }

            if (TryOpenFence(trimmedStart, out var openedChar, out var openedLength))
            {
                fenceChar = openedChar;
                fenceLength = openedLength;
            }
        }

        return lastSafeSplit;
    }

    #endregion

    #region Conversion

    private static ReadOnlySpan<char> TrimUpToThreeSpaces(ReadOnlySpan<char> line)
    {
        var spaces = 0;
        while (spaces < 3 && spaces < line.Length && line[spaces] is ' ')
        {
            spaces++;
        }

        return line[spaces..];
    }

    private static bool IsBlank(ReadOnlySpan<char> line)
    {
        foreach (var character in line)
        {
            if (character is not (' ' or '\t'))
            {
                return false;
            }
        }

        return true;
    }

    private static bool TryOpenFence(ReadOnlySpan<char> line, out char marker, out int length)
    {
        marker = '\0';
        length = 0;

        if (line.Length < 3 || line[0] is not ('`' or '~'))
        {
            return false;
        }

        var candidate = line[0];
        var count = 0;
        while (count < line.Length && line[count] == candidate)
        {
            count++;
        }

        if (count < 3)
        {
            return false;
        }

        if (candidate is '`' && line[count..].Contains('`'))
        {
            return false;
        }

        marker = candidate;
        length = count;
        return true;
    }

    private static bool ClosesFence(ReadOnlySpan<char> line, char marker, int minLength)
    {
        var count = 0;
        while (count < line.Length && line[count] == marker)
        {
            count++;
        }

        return count >= minLength && IsBlank(line[count..]);
    }

    private static bool IsSafeBlockStart(ReadOnlySpan<char> line)
    {
        var first = line[0];
        if (first is ' ' or '\t' or '-' or '*' or '+' or '>' or '[' or '=' or '|')
        {
            return false;
        }

        if (char.IsAsciiDigit(first))
        {
            var position = 1;
            while (position < line.Length && char.IsAsciiDigit(line[position]))
            {
                position++;
            }

            if (position < line.Length && line[position] is '.' or ')')
            {
                return false;
            }
        }

        return true;
    }

    private static List<MarkdownNode> ConvertChildren(INode parent) =>
        [.. parent.ChildNodes.SelectMany(Convert)];

    private static IEnumerable<MarkdownNode> Convert(INode node) => node switch
    {
        IText text => [new TextNode(text.Data)],
        IElement element => ConvertElement(element),
        _ => [],
    };

    private static IEnumerable<MarkdownNode> ConvertElement(IElement element) => element.LocalName switch
    {
        "pre" => [ConvertCode(element)],
        "img" => ConvertImage(element),
        "a" => ConvertLink(element),
        "input" => ConvertTask(element),
        "ol" => [new ElementNode("ol", ConvertChildren(element), ListStart(element))],
        var name when plainElements.Contains(name) => [new ElementNode(name, ConvertChildren(element))],
        _ => ConvertChildren(element),
    };

    private static CodeNode ConvertCode(IElement pre)
    {
        var language = pre.FirstElementChild?.ClassList
            .FirstOrDefault(name => name.StartsWith(LanguagePrefix, StringComparison.Ordinal))?[LanguagePrefix.Length..];
        var code = pre.TextContent;

        return new(code.EndsWith('\n') ? code[..^1] : code, string.IsNullOrWhiteSpace(language) ? null : language);
    }

    private static IEnumerable<MarkdownNode> ConvertImage(IElement image)
    {
        var alt = image.GetAttribute("alt") ?? string.Empty;

        if (AbsoluteAddress(image.GetAttribute("src"), imageSchemes) is { } source)
        {
            return [new ImageNode(source, alt)];
        }

        return alt.Length > 0 ? [new TextNode(alt)] : [];
    }

    /// <summary>
    /// A link around an image would put one control inside another, so the image stands alone and the address
    /// follows it as its own link.
    /// </summary>
    private static List<MarkdownNode> ConvertLink(IElement link)
    {
        var children = ConvertChildren(link);

        if (AbsoluteAddress(link.GetAttribute("href"), linkSchemes) is not { } address)
        {
            return children;
        }

        return link.QuerySelector("img") is null
            ? [new LinkNode(address.AbsoluteUri, children)]
            : [.. children, new TextNode(" "), new LinkNode(address.AbsoluteUri, [new TextNode(address.AbsoluteUri)])];
    }

    private static IEnumerable<MarkdownNode> ConvertTask(IElement input) =>
        input.GetAttribute("type") == "checkbox" ? [new TaskNode(input.HasAttribute("checked"))] : [];

    private static int? ListStart(IElement list) =>
        int.TryParse(list.GetAttribute("start"), NumberStyles.None, CultureInfo.InvariantCulture, out var start)
            ? start
            : null;

    private static Uri? AbsoluteAddress(string? value, HashSet<string> schemes) =>
        Uri.TryCreate(value, UriKind.Absolute, out var address) && schemes.Contains(address.Scheme) ? address : null;

    #endregion

    #region Line Breaks

    // A native text run draws HTML's formatting newline, so emit only the space or break the reader should see.
    private sealed class ProseBreakRenderer : HtmlObjectRenderer<LineBreakInline>
    {
        protected override void Write(HtmlRenderer renderer, LineBreakInline lineBreak) =>
            renderer.Write(lineBreak.IsHard && renderer.EnableHtmlForInline ? "<br />" : " ");
    }

    #endregion
}
