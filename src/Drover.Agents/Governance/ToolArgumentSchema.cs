namespace Drover.Agents.Governance;

/// <summary>
/// Checks a tool call's arguments against the tool's JSON Schema before the gate, and names the first problem in words
/// a model can act on. It covers what tool servers put in their schemas: <c>type</c>, <c>enum</c>, <c>const</c>,
/// <c>properties</c>, <c>required</c>, <c>additionalProperties</c>, <c>items</c>, <c>prefixItems</c>, the length,
/// size and range bounds, <c>pattern</c>, <c>allOf</c>, <c>anyOf</c>, <c>oneOf</c>, <c>not</c> and local
/// <c>$ref</c>s. A keyword it does not know, such as <c>format</c>, never refuses a call: the tool server still checks
/// it, as for a direct call.
/// </summary>
public static class ToolArgumentSchema
{
    #region Constants

    private const int MaxDepth = 32;

    private const int MaxPatternMilliseconds = 50;

    #endregion

    #region Public Methods

    /// <summary>The first problem with <paramref name="value"/> against <paramref name="schema"/>, or null when it fits.</summary>
    public static string? Problem(JsonElement schema, JsonElement value) => Check(schema, schema, value, "arguments", 0);

    #endregion

    #region Private Methods

    private static string? Check(JsonElement root, JsonElement schema, JsonElement value, string path, int depth)
    {
        if (depth > MaxDepth || schema.ValueKind is JsonValueKind.True or JsonValueKind.Undefined)
        {
            return null;
        }

        if (schema.ValueKind is JsonValueKind.False)
        {
            return $"{path} is not allowed.";
        }

        if (schema.ValueKind is not JsonValueKind.Object)
        {
            return null;
        }

        if (schema.TryGetProperty("$ref", out var reference) && Resolve(root, reference.GetString()) is { } target
            && Check(root, target, value, path, depth + 1) is { } referenced)
        {
            return referenced;
        }

        return TypeProblem(schema, value, path)
            ?? ValueProblem(schema, value, path)
            ?? CombinedProblem(root, schema, value, path, depth)
            ?? value.ValueKind switch
            {
                JsonValueKind.Object => ObjectProblem(root, schema, value, path, depth),
                JsonValueKind.Array => ArrayProblem(root, schema, value, path, depth),
                JsonValueKind.String => StringProblem(schema, value.GetString()!, path),
                JsonValueKind.Number => NumberProblem(schema, value.GetDouble(), path),
                _ => null,
            };
    }

    private static string? TypeProblem(JsonElement schema, JsonElement value, string path)
    {
        if (!schema.TryGetProperty("type", out var type))
        {
            return null;
        }

        List<string> allowed = type.ValueKind switch
        {
            JsonValueKind.String => [type.GetString()!],
            JsonValueKind.Array => [.. type.EnumerateArray().Where(item => item.ValueKind is JsonValueKind.String).Select(item => item.GetString()!)],
            _ => [],
        };

        return allowed.Count == 0 || allowed.Any(name => Is(name, value))
            ? null
            : $"{path} must be {string.Join(" or ", allowed.Select(Article))}, not {Describe(value)}.";
    }

    private static bool Is(string type, JsonElement value) => type switch
    {
        "object" => value.ValueKind is JsonValueKind.Object,
        "array" => value.ValueKind is JsonValueKind.Array,
        "string" => value.ValueKind is JsonValueKind.String,
        "number" => value.ValueKind is JsonValueKind.Number,
        "integer" => value.ValueKind is JsonValueKind.Number && Math.Floor(value.GetDouble()) == value.GetDouble(),
        "boolean" => value.ValueKind is JsonValueKind.True or JsonValueKind.False,
        "null" => value.ValueKind is JsonValueKind.Null,
        _ => true,
    };

    private static string? ValueProblem(JsonElement schema, JsonElement value, string path)
    {
        if (schema.TryGetProperty("const", out var constant) && !JsonElement.DeepEquals(constant, value))
        {
            return $"{path} must be {constant.GetRawText()}.";
        }

        if (schema.TryGetProperty("enum", out var choices) && choices.ValueKind is JsonValueKind.Array
            && !choices.EnumerateArray().Any(choice => JsonElement.DeepEquals(choice, value)))
        {
            return $"{path} must be one of {string.Join(", ", choices.EnumerateArray().Take(20).Select(choice => choice.GetRawText()))}.";
        }

        return null;
    }

    private static string? CombinedProblem(JsonElement root, JsonElement schema, JsonElement value, string path, int depth)
    {
        if (schema.TryGetProperty("allOf", out var all) && all.ValueKind is JsonValueKind.Array)
        {
            foreach (var part in all.EnumerateArray())
            {
                if (Check(root, part, value, path, depth + 1) is { } problem)
                {
                    return problem;
                }
            }
        }

        // oneOf is checked as anyOf: a call that fits two branches is still a call the tool server can read.
        foreach (var keyword in (string[])["anyOf", "oneOf"])
        {
            if (schema.TryGetProperty(keyword, out var any) && any.ValueKind is JsonValueKind.Array && any.GetArrayLength() > 0)
            {
                var problems = any.EnumerateArray().Select(part => Check(root, part, value, path, depth + 1)).ToList();

                if (problems.All(problem => problem is not null))
                {
                    return problems[0];
                }
            }
        }

        if (schema.TryGetProperty("not", out var not) && Check(root, not, value, path, depth + 1) is null)
        {
            return $"{path} has a value the tool does not allow.";
        }

        return null;
    }

    private static string? ObjectProblem(JsonElement root, JsonElement schema, JsonElement value, string path, int depth)
    {
        var properties = schema.TryGetProperty("properties", out var declared) && declared.ValueKind is JsonValueKind.Object
            ? declared
            : (JsonElement?)null;
        HashSet<string> required = schema.TryGetProperty("required", out var needed) && needed.ValueKind is JsonValueKind.Array
            ? [.. needed.EnumerateArray().Where(item => item.ValueKind is JsonValueKind.String).Select(item => item.GetString()!)]
            : [];

        foreach (var name in required)
        {
            if (!value.TryGetProperty(name, out _))
            {
                return $"{path} needs {name}.";
            }
        }

        var additional = schema.TryGetProperty("additionalProperties", out var extra) ? extra : (JsonElement?)null;

        foreach (var property in value.EnumerateObject())
        {
            var inner = $"{path}.{property.Name}";

            if (properties is { } known && known.TryGetProperty(property.Name, out var propertySchema))
            {
                // A model often sends null for an optional argument it means to leave out; the server treats it so.
                if (property.Value.ValueKind is JsonValueKind.Null && !required.Contains(property.Name))
                {
                    continue;
                }

                if (Check(root, propertySchema, property.Value, inner, depth + 1) is { } problem)
                {
                    return problem;
                }
            }
            else if (additional is { ValueKind: JsonValueKind.False })
            {
                return $"{path} has no {property.Name}. It takes {Names(properties)}.";
            }
            else if (additional is { ValueKind: JsonValueKind.Object } additionalSchema
                && Check(root, additionalSchema, property.Value, inner, depth + 1) is { } problem)
            {
                return problem;
            }
        }

        var count = value.EnumerateObject().Count();
        return Bound(schema, "minProperties") is { } least && count < least ? $"{path} needs at least {least} properties."
            : Bound(schema, "maxProperties") is { } most && count > most ? $"{path} takes at most {most} properties."
            : null;
    }

    private static string? ArrayProblem(JsonElement root, JsonElement schema, JsonElement value, string path, int depth)
    {
        var length = value.GetArrayLength();

        if (Bound(schema, "minItems") is { } least && length < least)
        {
            return $"{path} needs at least {least} items.";
        }

        if (Bound(schema, "maxItems") is { } most && length > most)
        {
            return $"{path} takes at most {most} items.";
        }

        var prefix = schema.TryGetProperty("prefixItems", out var prefixItems) && prefixItems.ValueKind is JsonValueKind.Array
            ? prefixItems.EnumerateArray().ToList()
            : [];
        var items = schema.TryGetProperty("items", out var itemSchema) ? itemSchema : (JsonElement?)null;
        var index = 0;

        foreach (var item in value.EnumerateArray())
        {
            var itemSchemaFor = index < prefix.Count ? prefix[index] : items;

            if (itemSchemaFor is { } found && Check(root, found, item, $"{path}[{index}]", depth + 1) is { } problem)
            {
                return problem;
            }

            index++;
        }

        if (schema.TryGetProperty("uniqueItems", out var unique) && unique.ValueKind is JsonValueKind.True)
        {
            var all = value.EnumerateArray().ToList();

            for (var first = 0; first < all.Count; first++)
            {
                for (var second = first + 1; second < all.Count; second++)
                {
                    if (JsonElement.DeepEquals(all[first], all[second]))
                    {
                        return $"{path} has the same item twice, at {first} and {second}.";
                    }
                }
            }
        }

        return null;
    }

    private static string? StringProblem(JsonElement schema, string text, string path)
    {
        var length = text.EnumerateRunes().Count();

        if (Bound(schema, "minLength") is { } least && length < least)
        {
            return $"{path} needs at least {least} characters.";
        }

        if (Bound(schema, "maxLength") is { } most && length > most)
        {
            return $"{path} takes at most {most} characters.";
        }

        if (schema.TryGetProperty("pattern", out var pattern) && pattern.ValueKind is JsonValueKind.String
            && Matches(pattern.GetString()!, text) is false)
        {
            return $"{path} must match the pattern {pattern.GetString()}.";
        }

        return null;
    }

    /// <summary>Whether the text matches, or null when the pattern cannot be read or takes too long, so it is left to the server.</summary>
    private static bool? Matches(string pattern, string text)
    {
        try
        {
            return Regex.IsMatch(text, pattern, RegexOptions.ECMAScript, TimeSpan.FromMilliseconds(MaxPatternMilliseconds));
        }
#pragma warning disable DRV0005 // A pattern .NET cannot read, or one that runs too long, is the tool server's to check.
        catch (ArgumentException)
        {
            return null;
        }
        catch (RegexMatchTimeoutException)
        {
            return null;
        }
#pragma warning restore DRV0005
    }

    private static string? NumberProblem(JsonElement schema, double number, string path)
    {
        if (Number(schema, "minimum") is { } minimum && number < minimum)
        {
            return $"{path} must be at least {minimum}.";
        }

        if (Number(schema, "maximum") is { } maximum && number > maximum)
        {
            return $"{path} must be at most {maximum}.";
        }

        if (Number(schema, "exclusiveMinimum") is { } above && number <= above)
        {
            return $"{path} must be more than {above}.";
        }

        if (Number(schema, "exclusiveMaximum") is { } below && number >= below)
        {
            return $"{path} must be less than {below}.";
        }

        if (Number(schema, "multipleOf") is { } step and > 0 && Math.Abs(Math.IEEERemainder(number, step)) > 1e-9)
        {
            return $"{path} must be a multiple of {step}.";
        }

        return null;
    }

    private static int? Bound(JsonElement schema, string keyword) =>
        schema.TryGetProperty(keyword, out var bound) && bound.ValueKind is JsonValueKind.Number && bound.TryGetInt32(out var found)
            ? found
            : null;

    private static double? Number(JsonElement schema, string keyword) =>
        schema.TryGetProperty(keyword, out var bound) && bound.ValueKind is JsonValueKind.Number ? bound.GetDouble() : null;

    /// <summary>A local reference such as <c>#/$defs/address</c>. Anything else is left to the server.</summary>
    private static JsonElement? Resolve(JsonElement root, string? reference)
    {
        if (reference is null || !reference.StartsWith('#'))
        {
            return null;
        }

        var current = root;

        foreach (var part in reference[1..].Split('/', StringSplitOptions.RemoveEmptyEntries))
        {
            var name = Uri.UnescapeDataString(part).Replace("~1", "/", StringComparison.Ordinal).Replace("~0", "~", StringComparison.Ordinal);

            if (current.ValueKind is not JsonValueKind.Object || !current.TryGetProperty(name, out current))
            {
                return null;
            }
        }

        return current;
    }

    private static string Names(JsonElement? properties) =>
        properties is { } known && known.EnumerateObject().Any()
            ? string.Join(", ", known.EnumerateObject().Select(property => property.Name))
            : "no arguments";

    private static string Article(string type) => type switch
    {
        "object" or "array" or "integer" => $"an {type}",
        "null" => "null",
        _ => $"a {type}",
    };

    private static string Describe(JsonElement value) => value.ValueKind switch
    {
        JsonValueKind.Object => "an object",
        JsonValueKind.Array => "an array",
        JsonValueKind.String => "a string",
        JsonValueKind.Number => "a number",
        JsonValueKind.True or JsonValueKind.False => "a boolean",
        _ => "null",
    };

    #endregion
}
