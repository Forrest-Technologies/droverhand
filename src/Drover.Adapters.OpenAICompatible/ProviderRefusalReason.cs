namespace Drover.Adapters.OpenAICompatible;

/// <summary>
/// Reads why a provider refused a request from its error body, keeping only what cannot repeat the person's input: an
/// error code, the parameter it names, the path of each field a request validator rejected, and the validator's words up
/// to the value it received. Two shapes are read: OpenAI's <c>{"error":{"code","type","param","message"}}</c> (the
/// message is left out, it can quote the input) and Venice's <c>{"error":"...","details":{...}}</c>, whose details
/// are a validator's field tree (<c>{"_errors":[],"field":{"_errors":["..."]}}</c>) or a list of issues.
/// </summary>
internal static class ProviderRefusalReason
{
    #region Private Fields

    private const int MaxBodyBytes = 65536;

    private const int MaxReasonLength = 400;

    private const int MaxSummaryLength = 120;

    private const int MaxIssueLength = 160;

    private const int MaxIssues = 3;

    private const int MaxDepth = 12;

    private const int MaxPathPartLength = 64;

    private static readonly string[] contextPhrases =
    [
        "context length",
        "context window",
        "maximum context",
        "too many tokens",
        "prompt is too long",
    ];

    #endregion

    #region Public Methods

    /// <summary>The refusal in a sentence a space admin can act on, or null when the body carries nothing safe to show.</summary>
    public static string? Read(BinaryData? body)
    {
        if (Parse(body) is not { } root)
        {
            return null;
        }

        using (root)
        {
            var reason = root.RootElement.TryGetProperty("error", out var error) ? error.ValueKind switch
            {
                JsonValueKind.Object => ReadCoded(error),
                JsonValueKind.String => ReadDetailed(error.GetString(), root.RootElement),
                _ => null,
            } : null;

            return string.IsNullOrWhiteSpace(reason) ? null : Bound(reason, MaxReasonLength);
        }
    }

    /// <summary>The body says the conversation is longer than the model reads, in either shape.</summary>
    public static bool IsContextTooLong(BinaryData? body)
    {
        if (Parse(body) is not { } root)
        {
            return false;
        }

        using (root)
        {
            if (!root.RootElement.TryGetProperty("error", out var error))
            {
                return false;
            }

            if (error.ValueKind is JsonValueKind.Object)
            {
                return Text(error, "code") is "context_length_exceeded";
            }

            return error.ValueKind is JsonValueKind.String
                && error.GetString() is { } said
                && contextPhrases.Any(phrase => said.Contains(phrase, StringComparison.OrdinalIgnoreCase));
        }
    }

    #endregion

    #region Private Methods

    private static JsonDocument? Parse(BinaryData? body)
    {
        if (body is null || body.ToMemory().Length is 0 or > MaxBodyBytes)
        {
            return null;
        }

        try
        {
            var document = JsonDocument.Parse(body.ToMemory(), new JsonDocumentOptions { MaxDepth = 64 });
            if (document.RootElement.ValueKind is JsonValueKind.Object)
            {
                return document;
            }

            document.Dispose();
            return null;
        }
        // A body that is not JSON says nothing Drover can show safely.
#pragma warning disable DRV0005
        catch (JsonException)
        {
            return null;
        }
#pragma warning restore DRV0005
    }

    private static string? ReadCoded(JsonElement error)
    {
        var code = Identifier(Text(error, "code")) ?? Identifier(Text(error, "type"));
        var param = Path(Text(error, "param"));

        return (code, param) switch
        {
            (null, null) => null,
            (_, null) => code,
            (null, _) => $"the provider objected to {param}",
            _ => $"{code} ({param})",
        };
    }

    private static string? ReadDetailed(string? summary, JsonElement root)
    {
        List<string> issues = [];
        if (root.TryGetProperty("details", out var details))
        {
            CollectIssues(details, [], issues);
        }

        var said = Clean(summary, MaxSummaryLength);
        return issues.Count == 0 ? said : said is null ? string.Join("; ", issues) : $"{said}: {string.Join("; ", issues)}";
    }

    private static void CollectIssues(JsonElement node, List<string> path, List<string> issues)
    {
        if (issues.Count >= MaxIssues || path.Count > MaxDepth)
        {
            return;
        }

        if (node.ValueKind is JsonValueKind.Array)
        {
            foreach (var issue in node.EnumerateArray().TakeWhile(_ => issues.Count < MaxIssues))
            {
                CollectListedIssue(issue, issues);
            }

            return;
        }

        if (node.ValueKind is not JsonValueKind.Object)
        {
            return;
        }

        if (node.TryGetProperty("issues", out var listed) && listed.ValueKind is JsonValueKind.Array)
        {
            CollectIssues(listed, path, issues);
            return;
        }

        if (node.TryGetProperty("_errors", out var errors) && errors.ValueKind is JsonValueKind.Array)
        {
            foreach (var error in errors.EnumerateArray().TakeWhile(_ => issues.Count < MaxIssues))
            {
                AddIssue(path, error.ValueKind is JsonValueKind.String ? error.GetString() : null, issues);
            }
        }

        foreach (var child in node.EnumerateObject().Where(child => child.Name != "_errors"))
        {
            if (issues.Count >= MaxIssues)
            {
                return;
            }

            CollectIssues(child.Value, [.. path, PathPart(child.Name)], issues);
        }
    }

    private static void CollectListedIssue(JsonElement issue, List<string> issues)
    {
        if (issue.ValueKind is not JsonValueKind.Object)
        {
            return;
        }

        List<string> path = issue.TryGetProperty("path", out var parts) && parts.ValueKind is JsonValueKind.Array
            ? [.. parts.EnumerateArray().Take(MaxDepth).Select(part => PathPart(part.ToString()))]
            : [];
        AddIssue(path, Text(issue, "message"), issues);
    }

    private static void AddIssue(List<string> path, string? message, List<string> issues)
    {
        var where = path.Count == 0 ? null : string.Join('.', path);
        var said = Clean(message, MaxIssueLength);
        var issue = (where, said) switch
        {
            (null, null) => null,
            (_, null) => $"{where} was not accepted",
            (null, _) => said,
            _ => $"{where}: {said}",
        };

        if (issue is not null && !issues.Contains(issue))
        {
            issues.Add(issue);
        }
    }

    /// <summary>
    /// A validator's words end where it repeats the value it received ("Expected 'a' | 'b', received 'secret'"), so the
    /// rest is dropped. Only the first line is kept.
    /// </summary>
    private static string? Clean(string? text, int limit)
    {
        if (string.IsNullOrWhiteSpace(text))
        {
            return null;
        }

        var line = text.Split('\n', 2)[0];
        var received = line.IndexOf("received", StringComparison.OrdinalIgnoreCase);
        if (received >= 0)
        {
            line = line[..received].TrimEnd(' ', ',', ':', ';');
        }

        var printable = new string([.. line.Where(character => !char.IsControl(character))]).Trim();
        return printable.Length == 0 ? null : Bound(printable, limit);
    }

    private static string? Identifier(string? value) =>
        value is { Length: > 0 and <= MaxPathPartLength } && value.All(IsPathCharacter) ? value : null;

    private static string? Path(string? value) =>
        value is { Length: > 0 and <= MaxReasonLength } && value.All(character => IsPathCharacter(character) || character is '[' or ']' or '\'')
            ? value
            : null;

    private static string PathPart(string name) =>
        name.Length is > 0 and <= MaxPathPartLength && name.All(IsPathCharacter) ? name : "?";

    private static bool IsPathCharacter(char character) =>
        char.IsAsciiLetterOrDigit(character) || character is '_' or '-' or '.' or '$';

    private static string Bound(string text, int limit) =>
        text.Length <= limit ? text : $"{text[..(limit - 1)].TrimEnd()}…";

    private static string? Text(JsonElement element, string name) =>
        element.TryGetProperty(name, out var value) && value.ValueKind is JsonValueKind.String ? value.GetString() : null;

    #endregion
}
