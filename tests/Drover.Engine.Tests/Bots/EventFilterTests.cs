namespace Drover.Engine.Tests.Bots;

public sealed class EventFilterTests
{
    #region Public Methods

    [Fact]
    public void Every_named_condition_must_hold_exactly()
    {
        var filter = new RoutineEventFilter(
            Kinds: ["issues"],
            Repositories: ["acme/api"],
            Labels: ["bug"],
            Fields: [new RoutineFieldCondition("/action", ["opened"])],
            Contains: ["needs triage"]);
        var body = Body("""
            {"action":"opened","repository":{"full_name":"acme/api"},
             "labels":[{"name":"bug"}],"title":"Needs TRIAGE now"}
            """);

        EventFilter.Matches(filter, "issues", "/repository/full_name", "/labels", body).Should().BeTrue();
        EventFilter.Matches(filter, "Issues", "/repository/full_name", "/labels", body)
            .Should().BeFalse("event kinds compare exactly");
        EventFilter.Matches(
            filter with { Repositories = ["acme/other"] },
            "issues",
            "/repository/full_name",
            "/labels",
            body).Should().BeFalse();
        EventFilter.Matches(
            filter with { Labels = ["help wanted"] },
            "issues",
            "/repository/full_name",
            "/labels",
            body).Should().BeFalse();
        EventFilter.Matches(
            filter with { Fields = [new RoutineFieldCondition("/action", ["closed"])] },
            "issues",
            "/repository/full_name",
            "/labels",
            body).Should().BeFalse();
    }

    [Fact]
    public void An_array_matches_a_scalar_element_or_the_name_of_an_object_element()
    {
        var body = Body("""{"values":["first",{"name":"second"}]}""");

        EventFilter.Matches(Field("/values", "first"), null, null, null, body).Should().BeTrue();
        EventFilter.Matches(Field("/values", "second"), null, null, null, body).Should().BeTrue();
        EventFilter.Matches(Field("/values", "third"), null, null, null, body).Should().BeFalse();
    }

    [Fact]
    public void Pointers_follow_escaped_object_names_and_canonical_array_indexes()
    {
        var body = Body("""{"a/b":{"~key":["zero","one"]}}""");

        EventFilter.Matches(Field("/a~1b/~0key/1", "one"), null, null, null, body).Should().BeTrue();
        EventFilter.Matches(Field("/a~1b/~0key/01", "one"), null, null, null, body).Should().BeFalse();
    }

    [Theory]
    [InlineData("")]
    [InlineData("/action")]
    [InlineData("/a~0b~1c")]
    public void Rfc_6901_pointers_are_accepted(string jsonPointer) =>
        EventFilter.IsPointer(jsonPointer).Should().BeTrue();

    [Theory]
    [InlineData(null)]
    [InlineData("action")]
    [InlineData("/a~")]
    [InlineData("/a~2b")]
    public void Anything_that_is_not_an_rfc_6901_pointer_is_refused(string? jsonPointer) =>
        EventFilter.IsPointer(jsonPointer).Should().BeFalse();

    [Fact]
    public void A_non_json_body_matches_no_structured_condition()
    {
        var body = Body("action=opened");

        EventFilter.Matches(Field("/action", "opened"), null, null, null, body).Should().BeFalse();
        EventFilter.Matches(new RoutineEventFilter(Contains: ["OPENED"]), null, null, null, body).Should().BeTrue();
    }

    [Fact]
    public void A_contains_search_that_cannot_fit_in_the_rule_budget_does_not_match()
    {
        var body = Body(new string('a', RuleBudget.MaxCharacters + 1));

        EventFilter.Matches(new RoutineEventFilter(Contains: ["a"]), null, null, null, body).Should().BeFalse();
    }

    [Fact]
    public void No_filter_or_an_empty_filter_matches()
    {
        var body = Body("anything");

        EventFilter.Matches(null, null, null, null, body).Should().BeTrue();
        EventFilter.Matches(new RoutineEventFilter(), null, null, null, body).Should().BeTrue();
    }

    #endregion

    #region Private Methods

    private static RoutineEventFilter Field(string jsonPointer, string value) =>
        new(Fields: [new RoutineFieldCondition(jsonPointer, [value])]);

    private static ReadOnlyMemory<byte> Body(string body) => Encoding.UTF8.GetBytes(body);

    #endregion
}
