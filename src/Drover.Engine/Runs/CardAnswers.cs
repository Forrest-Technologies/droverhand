namespace Drover.Engine.Runs;

/// <summary>
/// Validates the person's intent against a card in the visible conversation. Called with the thread locked by
/// the normal send transaction, so a concurrent answer or message cannot slip between the check and the write.
/// </summary>
public sealed class CardAnswers(
    ToolCallRepository toolCalls,
    RunRepository runs,
    MessageRepository messages,
    AccountRepository accounts,
    ILogger<CardAnswers> logger)
{
    #region Private Fields

    private static readonly JsonSerializerOptions cardJson = new() { AllowOutOfOrderMetadataProperties = true };

    private const string Closed = "This card has already been answered, or the conversation has moved on.";

    #endregion

    #region Public Methods

    public async Task<(PostProblem Problem, string? Words, string? Detail)> Check(
        Guid threadId, Guid userId, CardAnswer answer, CancellationToken cancellationToken)
    {
        var call = await toolCalls.GetToolCall(answer.ToolCallId, cancellationToken);

        if (call is null || call.ThreadId != threadId || !IsCardTool(call.ToolName))
        {
            return Invalid("This card does not belong to this conversation.");
        }

        if (await runs.FindRun(call.RunId, cancellationToken) is not { } run)
        {
            return Invalid("This card does not belong to this conversation.");
        }

        if (run.PrincipalUserId != userId)
        {
            var name = await accounts.FindDisplayName(run.PrincipalUserId, cancellationToken) ?? "the person this card was sent to";
            return (PostProblem.NotPrincipal, null, $"Only {name} can answer this.");
        }

        if (call is not { Status: ToolCallStatus.Completed, IsError: false, Result: { } result }
            || await messages.FindCardMessage(threadId, run.Id, call.Id, cancellationToken) is not { } source
            || await messages.HasMessageAfterCard(source, call.Id, cancellationToken))
        {
            return (PostProblem.Closed, null, Closed);
        }

        var card = Read(result);
        var refusal = card switch
        {
            RepliesSpec replies => CheckOptions(answer, replies.Replies, multiple: false, other: false),
            ChoicesSpec choices => CheckOptions(answer, choices.Choices, choices.Multiple is true, other: true),
            FormSpec form => CheckForm(answer, form),
            _ => "This kind of card does not accept an answer.",
        };

        return refusal is null ? (PostProblem.None, CardText.Words(card!, answer), null) : Invalid(refusal);
    }

    #endregion

    #region Private Methods

    private static bool IsCardTool(string name) =>
        name == ConversationCards.ShowName || name == BuiltinTool.ModelName(ConversationCards.ShowName);

    private static (PostProblem, string?, string?) Invalid(string reason) => (PostProblem.Invalid, null, reason);

    private CardSpec? Read(JsonElement result)
    {
        try
        {
            return result.Deserialize<CardSpec>(cardJson);
        }
        catch (JsonException exception)
        {
            logger.LogWarning(exception, "A stored conversation card could not be read");
            return null;
        }
    }

    private static string? CheckOptions(CardAnswer answer, IReadOnlyList<string> options, bool multiple, bool other)
    {
        if (answer.Values is not null || answer.OtherFields is not null || (!other && answer.Text is not null))
        {
            return "Only answer the fields shown on this card.";
        }

        if (answer.Text is { } text && (!Plain(text, multiline: true) || string.IsNullOrWhiteSpace(text)))
        {
            return "Write your answer as plain text.";
        }

        var choices = answer.Choices ?? [];
        var count = choices.Count + (answer.Text is null ? 0 : 1);
        if (count == 0 || (!multiple && count != 1) || choices.Any(index => index < 0 || index >= options.Count)
            || choices.Distinct().Count() != choices.Count)
        {
            return multiple ? "Choose one or more distinct options shown on this card." : "Choose one option shown on this card.";
        }

        return null;
    }

    private static string? CheckForm(CardAnswer answer, FormSpec form)
    {
        if (answer.Choices is not null || answer.Text is not null)
        {
            return "Only answer the fields shown on this card.";
        }

        var values = answer.Values ?? ImmutableDictionary<string, string>.Empty;
        var other = answer.OtherFields ?? [];
        var fields = form.Fields.ToDictionary(field => field.Name, StringComparer.Ordinal);
        if (values.Keys.Any(key => !fields.ContainsKey(key))
            || other.Distinct(StringComparer.Ordinal).Count() != other.Count
            || other.Any(key => key is null || !values.ContainsKey(key) || fields.GetValueOrDefault(key)?.Type != "choice"))
        {
            return "Only answer the fields shown on this card.";
        }

        foreach (var field in form.Fields)
        {
            if (!values.TryGetValue(field.Name, out var value))
            {
                if (field.Required is true)
                {
                    return $"Fill in {field.Label}.";
                }

                continue;
            }

            if (value is null || !Plain(value, multiline: false) || !Valid(field, value, other.Contains(field.Name, StringComparer.Ordinal)))
            {
                return $"Check the answer for {field.Label}.";
            }
        }

        return null;
    }

    private static bool Valid(CardField field, string value, bool other) => field.Type switch
    {
        "text" => field.Required is not true || !string.IsNullOrWhiteSpace(value),
        "number" => double.TryParse(value, NumberStyles.Float, CultureInfo.InvariantCulture, out var number)
            && double.IsFinite(number) && (field.Min is null || number >= field.Min) && (field.Max is null || number <= field.Max),
        "date" => DateOnly.TryParseExact(value, "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out _),
        "choice" when other => !string.IsNullOrWhiteSpace(value),
        "choice" => field.Options?.Contains(value, StringComparer.Ordinal) is true,
        _ => false,
    };

    private static bool Plain(string value, bool multiline) =>
        !value.Any(character => char.IsControl(character) && !(multiline && character is '\r' or '\n'));

    #endregion
}
