namespace Drover.Engine.Tools;

/// <summary>The same bounds used to check a stored card, presented to the model in its tool definition.</summary>
internal static class ConversationCardSchema
{
    #region Public Methods

    public static JsonElement Build(CardCeilings limits)
    {
        const string Kinds = """
            Required. replies needs replies; choices needs choices; form needs fields; checklist needs items;
            table needs columns and rows; board needs figures.
            """;
        var choice = Text(CardLimits.MinChoiceCharacters, CardLimits.MaxChoiceCharacters);
        var boardStates = new[] { CardKinds.BoardOk, CardKinds.BoardAttention, CardKinds.BoardFailed, CardKinds.BoardUnknown };
        var properties = new JsonObject
        {
            ["kind"] = Described(
                Words(CardKinds.Replies, CardKinds.Choices, CardKinds.Form, CardKinds.Checklist, CardKinds.Table, CardKinds.Board), Kinds),
            ["title"] = Described(Text(CardLimits.MinTitleCharacters, CardLimits.MaxTitleCharacters), "Required for every kind."),
            ["text"] = Described(Text(CardLimits.MinTextCharacters, CardLimits.MaxTextCharacters), "Optional for every kind."),
            ["replies"] = Described(
                List(Text(CardLimits.MinReplyCharacters, CardLimits.MaxReplyCharacters), CardLimits.MinReplies, limits.MaxCardReplies),
                "Required for replies."),
            ["choices"] = Described(List(choice, CardLimits.MinChoices, limits.MaxCardChoices), "Required for choices."),
            ["multiple"] = Described(Type("boolean"), "Optional for choices. True when more than one may be chosen."),
            ["fields"] = Described(List(Field(limits), CardLimits.MinFields, limits.MaxCardFormFields), "Required for form."),
            ["items"] = Described(
                List(Item(Text(CardLimits.MinChecklistItemCharacters, CardLimits.MaxChecklistItemCharacters),
                    CardKinds.ItemToDo, CardKinds.ItemDoing, CardKinds.ItemDone, CardKinds.ItemFailed),
                    CardLimits.MinChecklistItems, limits.MaxCardChecklistItems),
                "Required for checklist."),
            ["columns"] = Described(
                List(Text(CardLimits.MinColumnNameCharacters, CardLimits.MaxColumnNameCharacters),
                    CardLimits.MinTableColumns, limits.MaxCardTableColumns),
                "Required for table."),
            ["rows"] = Described(
                new JsonObject
                {
                    ["anyOf"] = new JsonArray(
                        List(List(Text(CardLimits.MinCellCharacters, CardLimits.MaxCellCharacters), 0, limits.MaxCardTableColumns),
                            CardLimits.MinTableRows, limits.MaxCardTableRows),
                        List(BoardRow(), CardLimits.MinBoardRows, limits.MaxCardBoardRows)),
                },
                "Required for table, optional for board."),
            ["figures"] = Described(
                List(Figure(boardStates), CardLimits.MinBoardFigures, limits.MaxCardBoardFigures), "Required for board."),
            ["states"] = Described(
                List(Item(Text(CardLimits.MinStateLabelCharacters, CardLimits.MaxStateLabelCharacters), boardStates),
                    CardLimits.MinBoardStates, limits.MaxCardBoardStates),
                "Optional for board. Omit it when there is no state row."),
        };

        var schema = Object(properties, "kind", "title");
        schema["oneOf"] = new JsonArray(
            Requirement(CardKinds.Replies, "replies"),
            Requirement(CardKinds.Choices, "choices"),
            Requirement(CardKinds.Form, "fields"),
            Requirement(CardKinds.Checklist, "items"),
            Requirement(CardKinds.Table, "columns", "rows"),
            Requirement(CardKinds.Board, "figures"));
        return JsonSerializer.SerializeToElement(schema);
    }

    #endregion

    #region Private Methods

    private static JsonObject Field(CardCeilings limits) =>
        Object(
            new JsonObject
            {
                ["name"] = new JsonObject { ["type"] = "string", ["pattern"] = CardLimits.FieldNamePattern },
                ["label"] = Text(CardLimits.MinFieldLabelCharacters, CardLimits.MaxFieldLabelCharacters),
                ["type"] = Words("text", "number", "date", "choice"),
                ["required"] = Type("boolean"),
                ["min"] = Type("number"),
                ["max"] = Type("number"),
                ["options"] = List(Text(CardLimits.MinChoiceCharacters, CardLimits.MaxChoiceCharacters),
                    CardLimits.MinChoiceOptions, limits.MaxCardChoices),
            },
            "name", "label", "type");

    private static JsonObject Item(JsonObject label, params string[] states) =>
        Object(new JsonObject { ["label"] = label, ["state"] = Words(states) }, "label", "state");

    private static JsonObject Figure(string[] states) =>
        Object(
            new JsonObject
            {
                ["value"] = Text(CardLimits.MinFigureValueCharacters, CardLimits.MaxFigureValueCharacters),
                ["label"] = Text(CardLimits.MinFigureLabelCharacters, CardLimits.MaxFigureLabelCharacters),
                ["state"] = Words(states),
            },
            "value", "label");

    private static JsonObject BoardRow() =>
        Object(
            new JsonObject
            {
                ["label"] = Text(CardLimits.MinRowLabelCharacters, CardLimits.MaxRowLabelCharacters),
                ["value"] = Text(CardLimits.MinRowValueCharacters, CardLimits.MaxRowValueCharacters),
                ["link"] = new JsonObject { ["type"] = "string", ["maxLength"] = CardLimits.MaxLinkCharacters, ["format"] = "uri" },
            },
            "label");

    private static JsonObject Requirement(string kind, params string[] required) =>
        new()
        {
            ["properties"] = new JsonObject { ["kind"] = new JsonObject { ["const"] = kind } },
            ["required"] = Strings(required),
        };

    private static JsonObject Described(JsonObject schema, string description)
    {
        schema["description"] = description;
        return schema;
    }

    private static JsonObject Object(JsonObject properties, params string[] required) =>
        new()
        {
            ["type"] = "object",
            ["properties"] = properties,
            ["required"] = Strings(required),
            ["additionalProperties"] = false,
        };

    private static JsonObject List(JsonObject item, int min, int max)
    {
        var list = new JsonObject { ["type"] = "array", ["items"] = item, ["minItems"] = min };
        if (max < int.MaxValue)
        {
            list["maxItems"] = max;
        }

        return list;
    }

    private static JsonObject Text(int min, int max) =>
        new() { ["type"] = "string", ["minLength"] = min, ["maxLength"] = max };

    private static JsonObject Type(string type) => new() { ["type"] = type };

    private static JsonObject Words(params string[] names) => new() { ["type"] = "string", ["enum"] = Strings(names) };

    private static JsonArray Strings(string[] names) => [.. names.Select(name => JsonValue.Create(name))];

    #endregion
}
