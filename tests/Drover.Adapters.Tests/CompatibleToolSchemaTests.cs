namespace Drover.Adapters.Tests;

/// <summary>A tool server's full JSON Schema reaches every OpenAI-compatible provider as the plain subset they all take.</summary>
public sealed class CompatibleToolSchemaTests
{
    #region Private Fields

    // Shaped like n8n's create_skill tool (draft 2020-12, forbidden fields as {"not":{}}, const, a nullable type list).
    private const string ToolServerSchema = """
        {
          "type": "object",
          "$schema": "https://json-schema.org/draft/2020-12/schema",
          "required": ["scope", "skill"],
          "properties": {
            "scope": { "enum": ["project", "instance"], "type": "string" },
            "skill": {
              "type": "object",
              "required": ["name", "other"],
              "properties": {
                "name": { "type": "string", "maxLength": 128, "minLength": 1 },
                "other": { "not": {} },
                "value": { "type": ["string", "number", "boolean", "null"] },
                "label": { "type": ["string", "null"] },
                "references": {
                  "type": "array",
                  "items": {
                    "type": "object",
                    "properties": { "isBinary": { "type": "boolean", "const": true } },
                    "additionalProperties": false
                  }
                },
                "headers": { "type": "object", "propertyNames": { "pattern": "^[a-z]+$" } },
                "choice": { "anyOf": [{ "const": "a" }, { "type": "string", "not": { "const": "b" } }] }
              }
            }
          }
        }
        """;

    #endregion

    #region Simplify

    [Fact]
    public void Drops_the_keywords_strict_providers_refuse_and_keeps_what_a_model_needs()
    {
        var simplified = Simplify(ToolServerSchema);
        var text = simplified.GetRawText();

        text.Should().NotContain("\"not\"").And.NotContain("propertyNames");
        simplified.GetProperty("type").GetString().Should().Be("object");
        simplified.GetProperty("required").EnumerateArray().Select(name => name.GetString()).Should().Equal("scope", "skill");
        simplified.GetProperty("properties").GetProperty("scope").GetProperty("enum").GetArrayLength().Should().Be(2);

        var skill = simplified.GetProperty("properties").GetProperty("skill");
        skill.GetProperty("properties").GetProperty("name").GetProperty("maxLength").GetInt32().Should().Be(128);
        skill.GetProperty("properties").GetProperty("references").GetProperty("items")
            .GetProperty("additionalProperties").ValueKind.Should().Be(JsonValueKind.False);
    }

    [Fact]
    public void Leaves_a_forbidden_property_out_of_properties_and_required()
    {
        var skill = Simplify(ToolServerSchema).GetProperty("properties").GetProperty("skill");

        skill.GetProperty("properties").TryGetProperty("other", out _).Should().BeFalse();
        skill.GetProperty("required").EnumerateArray().Select(name => name.GetString()).Should().Equal("name");
    }

    [Fact]
    public void Keeps_the_keywords_providers_take_and_rewrites_inside_combinators()
    {
        var simplified = Simplify(ToolServerSchema);
        var skill = simplified.GetProperty("properties").GetProperty("skill").GetProperty("properties");

        simplified.GetProperty("$schema").GetString().Should().StartWith("https://json-schema.org/");
        skill.GetProperty("references").GetProperty("items").GetProperty("properties").GetProperty("isBinary")
            .GetProperty("const").ValueKind.Should().Be(JsonValueKind.True);
        var choice = skill.GetProperty("choice").GetProperty("anyOf");
        choice[0].GetProperty("const").GetString().Should().Be("a");
        choice[1].TryGetProperty("not", out _).Should().BeFalse();
    }

    [Fact]
    public void A_nullable_type_list_becomes_its_one_type_and_a_mixed_list_is_left_out()
    {
        var skill = Simplify(ToolServerSchema).GetProperty("properties").GetProperty("skill").GetProperty("properties");

        skill.GetProperty("label").GetProperty("type").GetString().Should().Be("string");
        skill.GetProperty("value").TryGetProperty("type", out _).Should().BeFalse();
    }

    [Fact]
    public void A_plain_schema_is_unchanged()
    {
        const string Plain = """{"type":"object","properties":{"city":{"type":"string","description":"City"}},"required":["city"]}""";

        Simplify(Plain).GetRawText().Should().Be(Plain);
    }

    #endregion

    #region Wire

    [Theory]
    [InlineData("venice")]
    [InlineData("openai-compatible")]
    public async Task Every_compatible_provider_sends_the_simplified_schema_on_the_wire(string provider)
    {
        var rig = provider == "venice" ? VeniceRig.Start(ConformanceScenarios.PlainReply) : CompatibleRig.Start(ConformanceScenarios.PlainReply);
        using var schema = JsonDocument.Parse(ToolServerSchema);
        var request = new ModelChatRequest(
            [new ModelChatMessage("user", [new ModelText("Make a skill.")])],
            new ModelChatOptions { Tools = [new ModelTool("n8n_tools__create_skill", "Makes a skill.", schema.RootElement.Clone())] });

        await rig.Subject.CreateChatClient().GetResponse(request, TestContext.Current.CancellationToken);

        var sent = rig.Handler.Requests.Single(item => item.Uri.AbsolutePath.EndsWith("/chat/completions", StringComparison.Ordinal))
            .Json.GetProperty("tools")[0].GetProperty("function").GetProperty("parameters");
        sent.GetRawText().Should().NotContain("\"not\"").And.NotContain("propertyNames");
        sent.GetProperty("properties").GetProperty("skill").GetProperty("properties").TryGetProperty("other", out _).Should().BeFalse();
    }

    #endregion

    #region Schema Parsing

    private static JsonElement Simplify(string schema)
    {
        using var document = JsonDocument.Parse(schema);
        return CompatibleToolSchema.Simplify(document.RootElement);
    }

    #endregion
}
