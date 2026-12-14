namespace Drover.Adapters.OpenAICompatible;

/// <summary>
/// Rewrites a tool's JSON schema into the plain subset every OpenAI-compatible provider takes. Tool servers publish full
/// JSON Schema (draft 2020-12 from n8n's server, for one), and a provider with a stricter validator refuses the whole
/// request over one keyword, so a single tool can stop every run of a bot. The rewrite keeps what a model needs to
/// call the tool:
/// <list type="bullet">
/// <item><c>not</c>, <c>propertyNames</c>, <c>if</c>/<c>then</c>/<c>else</c>, <c>dependentRequired</c>,
/// <c>dependentSchemas</c> and <c>unevaluatedProperties</c> are dropped. They only narrow what is valid, and the tool
/// server still checks its own input.</item>
/// <item>A property whose schema is only <c>not</c> (n8n's way to forbid a field) is left out, and out of
/// <c>required</c>.</item>
/// <item>A <c>type</c> list loses <c>null</c>; one type left becomes that type, several are left out.</item>
/// <item>Every nested schema is rewritten the same way. Everything else (<c>$schema</c>, <c>const</c>, <c>anyOf</c>,
/// <c>oneOf</c>, <c>enum</c>, lengths, patterns) is kept as it is.</item>
/// </list>
/// </summary>
internal static class CompatibleToolSchema
{
    #region Private Fields

    private static readonly HashSet<string> droppedKeywords =
    [
        "not",
        "propertyNames",
        "if",
        "then",
        "else",
        "dependentRequired",
        "dependentSchemas",
        "unevaluatedProperties",
    ];

    private static readonly HashSet<string> schemaMaps = ["properties", "$defs", "definitions", "patternProperties"];

    private static readonly HashSet<string> schemaLists = ["anyOf", "oneOf", "allOf", "prefixItems"];

    private static readonly HashSet<string> nestedSchemas = ["items", "additionalProperties", "contains"];

    private const int MaxDepth = 64;

    #endregion

    #region Public Methods

    public static IReadOnlyList<ModelTool>? Simplify(IReadOnlyList<ModelTool>? tools) =>
        tools is { Count: > 0 } ? [.. tools.Select(tool => tool with { Schema = Simplify(tool.Schema) })] : tools;

    public static JsonElement Simplify(JsonElement schema)
    {
        if (schema.ValueKind is not JsonValueKind.Object)
        {
            return schema;
        }

        using var stream = new MemoryStream();
        using (var writer = new Utf8JsonWriter(stream))
        {
            WriteSchema(writer, schema, 0);
        }

        return JsonSerializer.Deserialize<JsonElement>(stream.ToArray());
    }

    #endregion

    #region Private Methods

    private static void WriteSchema(Utf8JsonWriter writer, JsonElement schema, int depth)
    {
        if (schema.ValueKind is not JsonValueKind.Object || depth > MaxDepth)
        {
            schema.WriteTo(writer);
            return;
        }

        writer.WriteStartObject();
        var forbidden = ForbiddenProperties(schema);

        foreach (var keyword in schema.EnumerateObject())
        {
            if (droppedKeywords.Contains(keyword.Name))
            {
                continue;
            }

            if (keyword.NameEquals("type") && keyword.Value.ValueKind is JsonValueKind.Array)
            {
                WriteTypeList(writer, keyword.Value);
                continue;
            }

            if (keyword.NameEquals("required") && keyword.Value.ValueKind is JsonValueKind.Array && forbidden.Count > 0)
            {
                writer.WritePropertyName(keyword.Name);
                writer.WriteStartArray();
                foreach (var name in keyword.Value.EnumerateArray().Where(name => !(name.ValueKind is JsonValueKind.String && forbidden.Contains(name.GetString()!))))
                {
                    name.WriteTo(writer);
                }

                writer.WriteEndArray();
                continue;
            }

            writer.WritePropertyName(keyword.Name);
            WriteKeywordValue(writer, keyword, depth, keyword.NameEquals("properties") ? forbidden : []);
        }

        writer.WriteEndObject();
    }

    private static void WriteKeywordValue(Utf8JsonWriter writer, JsonProperty keyword, int depth, HashSet<string> skipped)
    {
        if (schemaMaps.Contains(keyword.Name) && keyword.Value.ValueKind is JsonValueKind.Object)
        {
            writer.WriteStartObject();
            foreach (var entry in keyword.Value.EnumerateObject().Where(entry => !skipped.Contains(entry.Name)))
            {
                writer.WritePropertyName(entry.Name);
                WriteSchema(writer, entry.Value, depth + 1);
            }

            writer.WriteEndObject();
        }
        else if (schemaLists.Contains(keyword.Name) && keyword.Value.ValueKind is JsonValueKind.Array)
        {
            writer.WriteStartArray();
            foreach (var entry in keyword.Value.EnumerateArray())
            {
                WriteSchema(writer, entry, depth + 1);
            }

            writer.WriteEndArray();
        }
        else if (nestedSchemas.Contains(keyword.Name))
        {
            WriteSchema(writer, keyword.Value, depth + 1);
        }
        else
        {
            keyword.Value.WriteTo(writer);
        }
    }

    private static HashSet<string> ForbiddenProperties(JsonElement schema) =>
        schema.TryGetProperty("properties", out var properties) && properties.ValueKind is JsonValueKind.Object
            ? [.. properties.EnumerateObject()
                .Where(property => property.Value.ValueKind is JsonValueKind.Object
                    && property.Value.EnumerateObject().Select(keyword => keyword.Name).SequenceEqual(["not"]))
                .Select(property => property.Name)]
            : [];

    private static void WriteTypeList(Utf8JsonWriter writer, JsonElement types)
    {
        List<string> named = [.. types.EnumerateArray()
            .Where(type => type.ValueKind is JsonValueKind.String && !type.ValueEquals("null"))
            .Select(type => type.GetString()!)
            .Distinct()];

        if (named is [var only])
        {
            writer.WriteString("type", only);
        }
    }

    #endregion
}
