namespace Drover.Engine.Bots;

/// <summary>Decides whether a verified signed delivery starts its routine.</summary>
public static class EventFilter
{
    #region Public Methods

    /// <summary>
    /// Whether every condition in <paramref name="filter"/> holds. Exact conditions compare ordinally. Text search
    /// uses the rule engine's bounded contains scanner. Anything that cannot be parsed or checked does not match.
    /// </summary>
    public static bool Matches(
        RoutineEventFilter? filter,
        string? kind,
        string? repositoryPointer,
        string? labelPointer,
        ReadOnlyMemory<byte> body)
    {
        if (filter is null)
        {
            return true;
        }

        var budget = new RuleBudget(RuleBudget.MaxWork);

        if (!IsOneOf(kind, filter.Kinds, budget))
        {
            return false;
        }

        var needsJson = HasValues(filter.Repositories) || HasValues(filter.Labels) || filter.Fields is { Count: > 0 };

        if (needsJson && (!budget.TrySpend(body.Length) || !Utf8.IsValid(body.Span)))
        {
            return false;
        }

        try
        {
            using var document = needsJson ? JsonDocument.Parse(body) : null;

            if (!MatchesPointer(document, repositoryPointer, filter.Repositories, budget)
                || !MatchesPointer(document, labelPointer, filter.Labels, budget)
                || !MatchesFields(document, filter.Fields, budget))
            {
                return false;
            }

            if (!HasValues(filter.Contains))
            {
                return true;
            }

            var text = Encoding.UTF8.GetString(body.Span);

            if (text.Length > RuleBudget.MaxCharacters)
            {
                return false;
            }

            return ContainsAny(filter.Contains, text, budget);
        }
        // Malformed input cannot satisfy a JSON condition. Do not log or expose its content.
#pragma warning disable DRV0005
        catch (Exception failure) when (failure is JsonException or InvalidOperationException)
        {
            return false;
        }
#pragma warning restore DRV0005
    }

    /// <summary>Whether <paramref name="jsonPointer"/> is an RFC 6901 JSON pointer.</summary>
    public static bool IsPointer(string? jsonPointer)
    {
        if (jsonPointer is null || (jsonPointer.Length > 0 && jsonPointer[0] != '/'))
        {
            return false;
        }

        for (var index = 0; index < jsonPointer.Length; index++)
        {
            if (jsonPointer[index] != '~')
            {
                continue;
            }

            if (++index >= jsonPointer.Length || jsonPointer[index] is not ('0' or '1'))
            {
                return false;
            }
        }

        return true;
    }

    #endregion

    #region Private Methods

    private static bool HasValues(IReadOnlyList<string>? values) => values is { Count: > 0 };

    private static bool IsOneOf(string? value, IReadOnlyList<string>? expected, RuleBudget budget)
    {
        if (!HasValues(expected))
        {
            return true;
        }

        foreach (var item in expected!)
        {
            if (!budget.TrySpend(item.Length + (value?.Length ?? 0) + 1))
            {
                return false;
            }

            if (string.Equals(value, item, StringComparison.Ordinal))
            {
                return true;
            }
        }

        return false;
    }

    private static bool MatchesPointer(
        JsonDocument? document,
        string? jsonPointer,
        IReadOnlyList<string>? expected,
        RuleBudget budget)
    {
        if (!HasValues(expected))
        {
            return true;
        }

        return document is not null
            && jsonPointer is not null
            && TryAt(document.RootElement, jsonPointer, budget, out var value)
            && MatchesValue(value, expected!, budget);
    }

    private static bool MatchesFields(
        JsonDocument? document,
        IReadOnlyList<RoutineFieldCondition>? fields,
        RuleBudget budget)
    {
        if (fields is not { Count: > 0 })
        {
            return true;
        }

        if (document is null)
        {
            return false;
        }

        foreach (var field in fields)
        {
            if (!TryAt(document.RootElement, field.JsonPointer, budget, out var value)
                || !MatchesValue(value, field.Matches, budget))
            {
                return false;
            }
        }

        return true;
    }

    private static bool TryAt(JsonElement root, string jsonPointer, RuleBudget budget, out JsonElement value)
    {
        value = root;

        if (!IsPointer(jsonPointer))
        {
            return false;
        }

        if (jsonPointer.Length == 0)
        {
            return true;
        }

        foreach (var encoded in jsonPointer[1..].Split('/'))
        {
            if (!budget.TrySpend(encoded.Length + 1))
            {
                return false;
            }

            var token = encoded
                .Replace("~1", "/", StringComparison.Ordinal)
                .Replace("~0", "~", StringComparison.Ordinal);

            if (!TryStep(value, token, budget, out value))
            {
                return false;
            }
        }

        return true;
    }

    private static bool TryStep(JsonElement current, string token, RuleBudget budget, out JsonElement value)
    {
        value = default;

        if (current.ValueKind is JsonValueKind.Object)
        {
            foreach (var property in current.EnumerateObject())
            {
                if (!budget.TrySpend(property.Name.Length + token.Length + 1))
                {
                    return false;
                }

                if (string.Equals(property.Name, token, StringComparison.Ordinal))
                {
                    value = property.Value;
                    return true;
                }
            }

            return false;
        }

        if (current.ValueKind is not JsonValueKind.Array || !ArrayIndex(token, out var sought))
        {
            return false;
        }

        var index = 0;

        foreach (var item in current.EnumerateArray())
        {
            if (!budget.TrySpend(1))
            {
                return false;
            }

            if (index++ == sought)
            {
                value = item;
                return true;
            }
        }

        return false;
    }

    private static bool ArrayIndex(string token, out int index) =>
        int.TryParse(token, NumberStyles.None, CultureInfo.InvariantCulture, out index)
        && index >= 0
        && (token == "0" || token[0] != '0');

    private static bool MatchesValue(JsonElement value, IReadOnlyList<string> expected, RuleBudget budget)
    {
        if (value.ValueKind is not JsonValueKind.Array)
        {
            return MatchesScalar(value, expected, budget);
        }

        foreach (var item in value.EnumerateArray())
        {
            if (!budget.TrySpend(1))
            {
                return false;
            }

            if (MatchesArrayElement(item, expected, budget))
            {
                return true;
            }
        }

        return false;
    }

    private static bool MatchesArrayElement(JsonElement value, IReadOnlyList<string> expected, RuleBudget budget)
    {
        if (value.ValueKind is JsonValueKind.Object)
        {
            return TryAt(value, "/name", budget, out var name) && MatchesScalar(name, expected, budget);
        }

        return MatchesScalar(value, expected, budget);
    }

    private static bool MatchesScalar(JsonElement value, IReadOnlyList<string> expected, RuleBudget budget)
    {
        if (value.ValueKind is JsonValueKind.Object or JsonValueKind.Array)
        {
            return false;
        }

        var actual = value.ValueKind is JsonValueKind.String ? value.GetString() ?? string.Empty : value.GetRawText();
        return IsOneOf(actual, expected, budget);
    }

    private static bool ContainsAny(IReadOnlyList<string>? pieces, string body, RuleBudget budget)
    {
        if (!HasValues(pieces))
        {
            return true;
        }

        var condition = new RuleCondition { Kind = RuleConditionKind.TextContains, Entries = pieces! };
        var rule = new ActiveRule(
            Guid.Empty,
            string.Empty,
            RuleCheckpoint.MessageArrives,
            RuleEffect.Block,
            [condition]);
        var found = RuleEvaluator.Evaluate(
            [rule],
            new RuleSubject { Checkpoint = RuleCheckpoint.MessageArrives, Text = body },
            budget);
        return !budget.IsSpent && found is not null;
    }

    #endregion
}
