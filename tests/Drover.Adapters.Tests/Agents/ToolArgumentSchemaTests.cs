namespace Drover.Adapters.Tests.Agents;

/// <summary>The check a tools_use call's arguments pass before the gate.</summary>
public sealed class ToolArgumentSchemaTests
{
    #region Fixtures

    private const string Schema = """
        {
          "type": "object",
          "$defs": { "tag": { "type": "string", "minLength": 2, "maxLength": 5 } },
          "properties": {
            "title": { "type": "string", "pattern": "^[A-Z]" },
            "count": { "type": "integer", "minimum": 1, "maximum": 10 },
            "ratio": { "type": "number", "exclusiveMaximum": 1 },
            "kind": { "enum": ["task", "bug"] },
            "tags": { "type": "array", "items": { "$ref": "#/$defs/tag" }, "maxItems": 3, "uniqueItems": true },
            "owner": { "type": ["string", "null"] },
            "due": { "type": "string", "format": "date" },
            "target": { "anyOf": [ { "type": "integer" }, { "type": "string", "minLength": 3 } ] },
            "nested": { "type": "object", "properties": { "on": { "type": "boolean" } }, "required": ["on"], "additionalProperties": false }
          },
          "required": ["title"],
          "additionalProperties": false
        }
        """;

    #endregion

    #region Tests

    [Theory]
    [InlineData("""{"title":"Ship"}""")]
    [InlineData("""{"title":"Ship","count":3,"ratio":0.5,"kind":"bug","tags":["ab","cde"],"owner":null,"due":"not-a-date","target":7}""")]
    [InlineData("""{"title":"Ship","target":"abc","nested":{"on":true}}""")]
    [InlineData("""{"title":"Ship","count":2.0}""")]
    [InlineData("""{"title":"Ship","ratio":null}""")]
    public void Arguments_that_fit_pass(string arguments) =>
        ToolArgumentSchema.Problem(JsonElement.Parse(Schema), JsonElement.Parse(arguments)).Should().BeNull();

    [Theory]
    [InlineData("""{}""", "arguments needs title.")]
    [InlineData("""{"title":"ship"}""", "arguments.title must match the pattern ^[A-Z].")]
    [InlineData("""{"title":"Ship","count":2.5}""", "arguments.count must be an integer, not a number.")]
    [InlineData("""{"title":"Ship","count":11}""", "arguments.count must be at most 10.")]
    [InlineData("""{"title":"Ship","ratio":1}""", "arguments.ratio must be less than 1.")]
    [InlineData("""{"title":"Ship","kind":"epic"}""", "arguments.kind must be one of \"task\", \"bug\".")]
    [InlineData("""{"title":"Ship","tags":["a"]}""", "arguments.tags[0] needs at least 2 characters.")]
    [InlineData("""{"title":"Ship","tags":["ab","ab"]}""", "arguments.tags has the same item twice, at 0 and 1.")]
    [InlineData("""{"title":"Ship","tags":["ab","cd","ef","gh"]}""", "arguments.tags takes at most 3 items.")]
    [InlineData("""{"title":"Ship","target":"ab"}""", "arguments.target must be an integer, not a string.")]
    [InlineData("""{"title":"Ship","nested":{}}""", "arguments.nested needs on.")]
    [InlineData("""{"title":"Ship","nested":{"on":"yes"}}""", "arguments.nested.on must be a boolean, not a string.")]
    [InlineData("""{"title":"Ship","colour":"red"}""", "arguments has no colour. It takes title, count, ratio, kind, tags, owner, due, target, nested.")]
    public void The_first_problem_is_named_with_where_it_is(string arguments, string problem) =>
        ToolArgumentSchema.Problem(JsonElement.Parse(Schema), JsonElement.Parse(arguments)).Should().Be(problem);

    [Fact]
    public void A_pattern_dotnet_cannot_read_is_left_to_the_tool_server()
    {
        var schema = JsonElement.Parse("""{"type":"object","properties":{"name":{"type":"string","pattern":"(?<"}}}""");

        ToolArgumentSchema.Problem(schema, JsonElement.Parse("""{"name":"x"}""")).Should().BeNull();
    }

    [Fact]
    public void A_schema_that_is_not_an_object_takes_anything() =>
        ToolArgumentSchema.Problem(JsonElement.Parse("true"), JsonElement.Parse("""{"a":1}""")).Should().BeNull();

    #endregion
}
