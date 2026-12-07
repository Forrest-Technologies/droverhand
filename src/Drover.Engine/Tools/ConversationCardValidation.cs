namespace Drover.Engine.Tools;

internal static partial class ConversationCardValidation
{
    #region Private Fields

    private const int BlackFlag = 0x1F3F4;

    private const int CancelTag = 0xE007F;

    private const int MaxFlagTagCharacters = 6;

    private static readonly JsonSerializerOptions cardJson = new() { AllowOutOfOrderMetadataProperties = true };

    private static readonly string[] credentialWords = ["password", "token", "secret", "key"];

    #endregion

    #region Public Methods

    public static CardSpec Read(JsonElement input, CardCeilings limits)
    {
        if (input.ValueKind is not JsonValueKind.Object || !input.TryGetProperty("kind", out var discriminator)
            || discriminator.ValueKind is not JsonValueKind.String
            || discriminator.GetString() is not (CardKinds.Replies or CardKinds.Choices or CardKinds.Form or CardKinds.Checklist
                or CardKinds.Table or CardKinds.Board))
        {
            throw new BuiltinToolException("A card is one of replies, choices, form, checklist, table or board.");
        }

        var card = Decode(input);
        Label(card.Title, "The title", CardLimits.MinTitleCharacters, CardLimits.MaxTitleCharacters);
        if (card.Text is { } text)
        {
            Label(text, "Card text", CardLimits.MinTextCharacters, CardLimits.MaxTextCharacters, multiline: true);
        }

        switch (card)
        {
            case RepliesSpec replies:
                Replies(replies, limits);
                break;
            case ChoicesSpec choices:
                card = Choices(choices, limits);
                break;
            case FormSpec form:
                card = Form(form, limits);
                break;
            case ChecklistSpec checklist:
                Checklist(checklist, limits);
                break;
            case TableSpec table:
                Table(table, limits);
                break;
            case BoardSpec board:
                card = Board(board, limits);
                break;
        }

        return card;
    }

    #endregion

    #region Private Methods

    private static CardSpec Decode(JsonElement input)
    {
        try
        {
            var document = JsonObject.Create(input)!;
            document["fallback"] = string.Empty;
            return document.Deserialize<CardSpec>(cardJson)!;
        }
        catch (JsonException)
        {
            throw new BuiltinToolException("Use the fields and value types for this kind of card.");
        }
    }

    private static void Replies(RepliesSpec card, CardCeilings limits)
    {
        if (!Within(card.Replies, CardLimits.MinReplies, limits.MaxCardReplies)
            || card.Replies.Any(reply => reply is null || reply.Length > CardLimits.MaxReplyCharacters))
        {
            throw new BuiltinToolException(
                $"Quick replies need {Range(CardLimits.MinReplies, limits.MaxCardReplies)} replies of at most {CardLimits.MaxReplyCharacters} characters.");
        }

        Options(card.Replies, "A quick reply", CardLimits.MinReplyCharacters, CardLimits.MaxReplyCharacters);
    }

    private static ChoicesSpec Choices(ChoicesSpec card, CardCeilings limits)
    {
        Count(card.Choices, CardLimits.MinChoices, limits.MaxCardChoices, "A choices card needs", "choices");
        Options(card.Choices, "A choice", CardLimits.MinChoiceCharacters, CardLimits.MaxChoiceCharacters);
        return card with { Multiple = card.Multiple ?? false };
    }

    private static FormSpec Form(FormSpec card, CardCeilings limits)
    {
        if (!Within(card.Fields, CardLimits.MinFields, limits.MaxCardFormFields)
            || card.Fields.Any(field => field is null || field.Name is null || !FieldName().IsMatch(field.Name))
            || card.Fields.Select(field => field.Name).Distinct(StringComparer.Ordinal).Count() != card.Fields.Count)
        {
            throw new BuiltinToolException(
                $"A form needs {Range(CardLimits.MinFields, limits.MaxCardFormFields)} fields, each with its own name.");
        }

        foreach (var field in card.Fields)
        {
            Label(field.Label, "A field label", CardLimits.MinFieldLabelCharacters, CardLimits.MaxFieldLabelCharacters);
            if (credentialWords.Any(word => field.Label.Contains(word, StringComparison.OrdinalIgnoreCase)))
            {
                throw new BuiltinToolException("A form cannot ask for a credential. Use credential.request.");
            }

            Field(field, limits);
        }

        return card with
        {
            Fields = [.. card.Fields.Select(field => field with
            {
                Required = field.Required ?? false,
                Options = field.Type is "choice" ? field.Options : null,
            })],
        };
    }

    private static void Field(CardField field, CardCeilings limits)
    {
        switch (field.Type)
        {
            case "choice" when field.Min is null && field.Max is null:
                Count(field.Options, CardLimits.MinChoiceOptions, limits.MaxCardChoices, "A choice field needs", "options");
                Options(field.Options!, "An option", CardLimits.MinChoiceCharacters, CardLimits.MaxChoiceCharacters);
                break;
            case "number" when field.Options is not { Count: > 0 }:
                if (field.Min is { } min && !double.IsFinite(min) || field.Max is { } max && !double.IsFinite(max)
                    || field.Min > field.Max)
                {
                    throw new BuiltinToolException("A number field needs finite bounds with the minimum at or below the maximum.");
                }

                break;
            case "text" or "date" when field.Options is not { Count: > 0 } && field.Min is null && field.Max is null:
                break;
            default:
                throw new BuiltinToolException("A field is text, number, date or choice, with the settings for its type.");
        }
    }

    private static void Checklist(ChecklistSpec card, CardCeilings limits)
    {
        Count(card.Items, CardLimits.MinChecklistItems, limits.MaxCardChecklistItems, "A checklist needs", "items");
        foreach (var item in card.Items)
        {
            Label(item?.Label, "A checklist item", CardLimits.MinChecklistItemCharacters, CardLimits.MaxChecklistItemCharacters);
            if (item?.State is not (CardKinds.ItemToDo or CardKinds.ItemDoing or CardKinds.ItemDone or CardKinds.ItemFailed))
            {
                throw InvalidState();
            }
        }
    }

    private static void Table(TableSpec card, CardCeilings limits)
    {
        if (!Within(card.Columns, CardLimits.MinTableColumns, limits.MaxCardTableColumns)
            || !Within(card.Rows, CardLimits.MinTableRows, limits.MaxCardTableRows))
        {
            var columns = Range(CardLimits.MinTableColumns, limits.MaxCardTableColumns);
            var rows = Range(CardLimits.MinTableRows, limits.MaxCardTableRows);
            throw new BuiltinToolException($"A table needs {columns} columns and {rows} rows.");
        }

        foreach (var column in card.Columns)
        {
            Label(column, "A column name", CardLimits.MinColumnNameCharacters, CardLimits.MaxColumnNameCharacters);
        }

        foreach (var row in card.Rows)
        {
            if (row is null || row.Count > card.Columns.Count)
            {
                throw new BuiltinToolException("Each row can have at most one cell per column.");
            }

            foreach (var cell in row)
            {
                Label(cell, "A cell", CardLimits.MinCellCharacters, CardLimits.MaxCellCharacters);
            }
        }
    }

    private static BoardSpec Board(BoardSpec card, CardCeilings limits)
    {
        var states = card.States ?? [];
        var rows = card.Rows ?? [];
        if (!Within(card.Figures, CardLimits.MinBoardFigures, limits.MaxCardBoardFigures)
            || !Within(states, CardLimits.MinBoardStates, limits.MaxCardBoardStates)
            || !Within(rows, CardLimits.MinBoardRows, limits.MaxCardBoardRows))
        {
            var figures = Range(CardLimits.MinBoardFigures, limits.MaxCardBoardFigures);
            var mostStates = UpperLimit(limits.MaxCardBoardStates, "states");
            var mostRows = UpperLimit(limits.MaxCardBoardRows, "rows");
            throw new BuiltinToolException($"A board needs {figures} figures{mostStates}{mostRows}.");
        }

        foreach (var figure in card.Figures)
        {
            Label(figure?.Value, "A figure value", CardLimits.MinFigureValueCharacters, CardLimits.MaxFigureValueCharacters);
            Label(figure?.Label, "A figure label", CardLimits.MinFigureLabelCharacters, CardLimits.MaxFigureLabelCharacters);
            if (figure?.State is { } state)
            {
                BoardState(state);
            }
        }

        foreach (var state in states)
        {
            Label(state?.Label, "A state label", CardLimits.MinStateLabelCharacters, CardLimits.MaxStateLabelCharacters);
            BoardState(state?.State);
        }

        List<CardRow> normalizedRows = [];
        foreach (var row in rows)
        {
            if (row is null)
            {
                throw new BuiltinToolException($"A row label is at least {CardLimits.MinRowLabelCharacters} characters.");
            }

            Label(row.Label, "A row label", CardLimits.MinRowLabelCharacters, CardLimits.MaxRowLabelCharacters);
            if (row.Value is { } value)
            {
                Label(value, "A row value", CardLimits.MinRowValueCharacters, CardLimits.MaxRowValueCharacters);
            }

            normalizedRows.Add(row with { Link = row.Link is { } link ? NormalizeBoardLink(link) : null });
        }

        return card with { States = states, Rows = normalizedRows };
    }

    private static string NormalizeBoardLink(string link)
    {
        Label(link, "A row link", 1, CardLimits.MaxLinkCharacters);

        if (link.Contains('\\') || !link.StartsWith("https://", StringComparison.OrdinalIgnoreCase))
        {
            throw new BuiltinToolException("A board row can link only to an https address.");
        }

        var authorityStart = "https://".Length;
        var authorityEnd = link.IndexOfAny(['/', '?', '#'], authorityStart);
        var authority = authorityEnd < 0 ? link[authorityStart..] : link[authorityStart..authorityEnd];
        if (authority.Length == 0 || authority.Contains('@') || authority.Contains('%')
            || authority.Any(character => character > 0x7f)
            || !Uri.TryCreate(link, UriKind.Absolute, out var address)
            || address.Scheme != Uri.UriSchemeHttps
            || address.Host.Length == 0
            || address.UserInfo.Length != 0)
        {
            throw new BuiltinToolException("A board row can link only to an https address.");
        }

        var normalized = address.AbsoluteUri;
        Label(normalized, "A row link", 1, CardLimits.MaxLinkCharacters);
        return normalized;
    }

    private static void BoardState(string? state)
    {
        if (state is not (CardKinds.BoardOk or CardKinds.BoardAttention or CardKinds.BoardFailed or CardKinds.BoardUnknown))
        {
            throw InvalidState();
        }
    }

    private static BuiltinToolException InvalidState() =>
        new("A state is one of to_do, doing, done, failed for a checklist, and ok, attention, failed, unknown for a board.");

    private static void Options(IReadOnlyList<string> list, string name, int min, int max)
    {
        if (list.Contains("Something else", StringComparer.OrdinalIgnoreCase))
        {
            throw new BuiltinToolException("Do not add \"Something else\". DroverHand adds it to every set of choices.");
        }

        if (list.Distinct(StringComparer.OrdinalIgnoreCase).Count() != list.Count)
        {
            throw new BuiltinToolException("Each choice must be different.");
        }

        foreach (var option in list)
        {
            Label(option, name, min, max);
        }
    }

    private static void Label(string? text, string name, int min, int max, bool multiline = false)
    {
        if (text is null || text.Length < min)
        {
            throw new BuiltinToolException($"{name} is at least {min} characters.");
        }

        if (text.Length > max)
        {
            throw new BuiltinToolException($"{name} is at most {max} characters.");
        }

        if (HasUnsafeCharacter(text, multiline))
        {
            throw new BuiltinToolException("Card text is plain text with no control or format characters.");
        }
    }

    /// <summary>
    /// A control character spoofs or breaks a line, and a direction changing or tag format character hides or reorders
    /// what a person reads. Joiners that emoji and scripts are made of (ZWJ, ZWNJ), tag sequences inside an emoji flag
    /// (U+1F3F4, subdivision tags, U+E007F), a tab, and in the text under the title a line break are plain text.
    /// </summary>
    private static bool HasUnsafeCharacter(string text, bool multiline)
    {
        var span = text.AsSpan();
        var index = 0;

        while (index < span.Length)
        {
            if (Rune.DecodeFromUtf16(span[index..], out var rune, out var consumed) is not OperationStatus.Done)
            {
                return true;
            }

            index += consumed;

            if (rune.Value == BlackFlag && TryConsumeFlagTags(span, ref index))
            {
                continue;
            }

            if (Rune.GetUnicodeCategory(rune) is UnicodeCategory.Format)
            {
                if (rune.Value is not (0x200C or 0x200D))
                {
                    return true;
                }

                continue;
            }

            if (Rune.IsControl(rune) && rune.Value is not 0x09 && !(multiline && rune.Value is 0x0D or 0x0A))
            {
                return true;
            }
        }

        return false;
    }

    // Subdivision flag emoji: U+1F3F4, then 1 to 6 lowercase/digit tag characters (ISO 3166-2 codes such as gbsct),
    // closed by U+E007F. Tag characters anywhere else stay refused so invisible ASCII cannot be smuggled into a card.
    private static bool TryConsumeFlagTags(ReadOnlySpan<char> span, ref int index)
    {
        var cursor = index;
        var tags = 0;

        while (cursor < span.Length
            && Rune.DecodeFromUtf16(span[cursor..], out var next, out var consumed) is OperationStatus.Done)
        {
            if (next.Value is (>= 0xE0030 and <= 0xE0039) or (>= 0xE0061 and <= 0xE007A))
            {
                tags++;
                if (tags > MaxFlagTagCharacters)
                {
                    return false;
                }

                cursor += consumed;
                continue;
            }

            if (next.Value == CancelTag && tags > 0)
            {
                index = cursor + consumed;
                return true;
            }

            return false;
        }

        return false;
    }

    private static bool Within<T>(IReadOnlyList<T>? items, int min, int max) =>
        items is not null && items.Count >= min && items.Count <= max;

    private static void Count<T>(IReadOnlyList<T>? items, int min, int max, string subject, string unit)
    {
        if (!Within(items, min, max))
        {
            throw new BuiltinToolException($"{subject} {Range(min, max)} {unit}.");
        }
    }

    private static string Range(int min, int max) => max == int.MaxValue ? $"at least {min}" : $"{min} to {max}";

    private static string UpperLimit(int max, string unit) => max == int.MaxValue ? string.Empty : $", at most {max} {unit}";

    [GeneratedRegex(CardLimits.FieldNamePattern)]
    private static partial Regex FieldName();

    #endregion
}
