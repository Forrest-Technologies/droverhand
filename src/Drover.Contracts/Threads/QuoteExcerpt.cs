namespace Drover.Contracts.Threads;

/// <summary>A bounded preview of a message; its source remains available in full.</summary>
public static partial class QuoteExcerpt
{
    #region Constants

    public const int MaxCharacters = 280;

    #endregion

    #region Public Methods

    public static string Of(MessageResponse message, Func<string, string>? redact = null)
    {
        var words = string.Join(" ", message.Parts.Where(part => part.Kind is "text").Select(part => part.Text));
        if (string.IsNullOrWhiteSpace(words))
        {
            words = message.Parts.FirstOrDefault(part => part.File is not null)?.File?.Name ?? string.Empty;
        }

        return Of(redact?.Invoke(words) ?? words);
    }

    public static string Of(string text)
    {
        var words = Whitespace().Replace(text, " ").Trim();
        if (words.Length <= MaxCharacters)
        {
            return words;
        }

        var end = 0;
        var elements = StringInfo.GetTextElementEnumerator(words);
        while (elements.MoveNext() && elements.ElementIndex + elements.GetTextElement().Length < MaxCharacters)
        {
            end = elements.ElementIndex + elements.GetTextElement().Length;
        }

        return $"{words[..end]}…";
    }

    #endregion

    #region Private Methods

    [GeneratedRegex(@"\s+")]
    private static partial Regex Whitespace();

    #endregion
}
