namespace Drover.Adapters.Tests.Agents;

/// <summary>Which tools a run lists, and how tools_find and tools_use reach the rest.</summary>
public sealed class ToolLookupTests
{
    #region Listing

    [Fact]
    public void A_run_within_the_limit_lists_every_tool()
    {
        var tools = Definitions(("thread_show", false), ("crm__find", true));

        var split = ListedTools.Split(tools, 30);

        split.Direct.Should().Equal(tools);
        split.Lookup.Should().BeEmpty();
    }

    [Fact]
    public void Past_the_limit_every_built_in_stays_listed_and_server_tools_fill_what_is_left()
    {
        var tools = Definitions(("a_builtin", false), ("b_builtin", false), ("crm__find", true), ("crm__update", true), ("mail__send", true));

        var split = ListedTools.Split(tools, 3);

        split.Direct.Select(tool => tool.Name).Should().Equal("a_builtin", "b_builtin", "crm__find");
        split.Lookup.Select(tool => tool.Name).Should().Equal("crm__update", "mail__send");
    }

    [Fact]
    public void Built_ins_past_the_limit_are_all_listed_and_every_server_tool_is_looked_up()
    {
        var tools = Definitions(("a_builtin", false), ("b_builtin", false), ("crm__find", true));

        var split = ListedTools.Split(tools, 1);

        split.Direct.Select(tool => tool.Name).Should().Equal("a_builtin", "b_builtin");
        split.Lookup.Select(tool => tool.Name).Should().Equal("crm__find");
    }

    [Fact]
    public void Likely_tools_stay_listed_even_when_built_ins_fill_the_limit()
    {
        var tools = Definitions(("a_builtin", false), ("b_builtin", false), ("crm__find", true), ("crm__update", true), ("mail__send", true));

        var split = ListedTools.Split(tools, 1, likely: 2);

        split.Direct.Select(tool => tool.Name).Should().Equal("a_builtin", "b_builtin", "crm__find", "crm__update");
        split.Lookup.Select(tool => tool.Name).Should().Equal("mail__send");
    }

    [Fact]
    public void Preferred_tools_are_listed_first_and_the_list_keeps_the_run_order()
    {
        var tools = Definitions(("a_builtin", false), ("crm__find", true), ("crm__update", true), ("mail__send", true), ("notes__add", true));
        var mail = tools[3].ToolId;
        var notes = tools[4].ToolId;

        var split = ListedTools.Split(tools, 3, likely: 2, preferred: [notes, tools[0].ToolId, mail, notes]);

        split.Direct.Select(tool => tool.Name).Should().Equal("a_builtin", "mail__send", "notes__add");
        split.Lookup.Select(tool => tool.Name).Should().Equal("crm__find", "crm__update");
    }

    [Fact]
    public void A_limit_of_zero_lists_every_tool()
    {
        var tools = Definitions(("a_builtin", false), ("crm__find", true), ("crm__update", true));

        ListedTools.Split(tools, 0).Lookup.Should().BeEmpty();
    }

    #endregion

    #region Use

    [Fact]
    public void A_valid_tools_use_call_becomes_the_real_call_with_the_same_id()
    {
        var lookup = Lookup();

        var real = lookup.Resolve(Use("c1", "crm__update", """{"id":"42","stage":"won"}"""));

        real.Should().NotBeNull();
        real!.CallId.Should().Be("c1");
        real.Name.Should().Be("crm__update");
        real.Arguments!.Keys.Should().Equal("id", "stage");
        real.Arguments["stage"].Should().BeOfType<JsonElement>().Which.GetString().Should().Be("won");
    }

    [Fact]
    public void Arguments_sent_as_a_json_string_are_read_as_the_object()
    {
        var call = new FunctionCallContent("c1", ToolLookup.UseName, new Dictionary<string, object?>
        {
            ["name"] = "crm__update",
            ["arguments"] = """{"id":"42"}""",
        });

        Lookup().Resolve(call)!.Arguments!["id"].Should().BeOfType<JsonElement>().Which.GetString().Should().Be("42");
    }

    [Theory]
    [InlineData("crm__nothing", """{"id":"1"}""", "No tool is named crm__nothing.")]
    [InlineData("thread_show", "{}", "Call thread_show directly.")]
    [InlineData("crm__update", "{}", "crm__update: arguments needs id.")]
    [InlineData("crm__update", """{"id":"1","owner":"x"}""", "crm__update: arguments has no owner. It takes id, stage.")]
    [InlineData("crm__update", """{"id":1}""", "crm__update: arguments.id must be a string, not a number.")]
    [InlineData("crm__update", """{"id":"1","stage":"lost"}""", "crm__update: arguments.stage must be one of \"open\", \"won\".")]
    public async Task A_call_that_cannot_be_made_stays_a_tools_use_call_that_says_why(string name, string arguments, string reason)
    {
        var lookup = Lookup();
        var call = Use("c1", name, arguments);

        lookup.Resolve(call).Should().BeNull();
        var user = lookup.MetaTools.Single(tool => tool.Name == ToolLookup.UseName);
#pragma warning disable IDE0028 // The suggested collection expression does not compile for AIFunctionArguments.
        var outcome = (ToolOutcome)(await user.InvokeAsync(new AIFunctionArguments(call.Arguments), TestContext.Current.CancellationToken))!;
#pragma warning restore IDE0028

        outcome.IsError.Should().BeTrue();
        outcome.Result.GetProperty("error").GetString().Should().StartWith(reason);
    }

    [Fact]
    public void A_tool_can_be_used_by_the_short_name_its_group_lists_without_a_search()
    {
        var real = Lookup().Resolve(Use("c1", "update_deal", """{"stage":"won"}"""));

        real!.Name.Should().Be("crm__update_deal");
    }

    [Fact]
    public async Task A_short_name_two_groups_share_asks_for_the_full_name()
    {
        var lookup = new ToolLookup([Function("crm__search", "Finds deals."), Function("mail__search", "Finds mail.")], [], 10);
        var call = Use("c1", "search", "{}");

        lookup.Resolve(call).Should().BeNull();

        (await Refusal(lookup, call)).GetProperty("error").GetString()
            .Should().Be("More than one tool is named search: crm__search, mail__search. Pass the full name.");
    }

    [Fact]
    public async Task A_refused_call_to_a_real_tool_carries_its_schema_so_the_next_call_can_be_right()
    {
        var refusal = await Refusal(Lookup(), Use("c1", "crm__update", "{}"));

        refusal.GetProperty("name").GetString().Should().Be("crm__update");
        refusal.GetProperty("input_schema").GetProperty("required")[0].GetString().Should().Be("id");
    }

    [Fact]
    public async Task An_unknown_name_is_answered_with_the_closest_names()
    {
        var refusal = await Refusal(Lookup(), Use("c1", "crm__move_deal", "{}"));

        refusal.GetProperty("error").GetString().Should().Contain("The closest are crm__update_deal");
        refusal.TryGetProperty("input_schema", out var _).Should().BeFalse();
    }

    [Fact]
    public void A_stored_call_to_a_looked_up_tool_goes_back_to_the_model_as_its_tools_use_call()
    {
        var lookup = Lookup();
        var real = lookup.Resolve(Use("c1", "crm__update", """{"id":"42"}"""))!;

        var shown = lookup.Disguise(real);

        shown.CallId.Should().Be("c1");
        shown.Name.Should().Be(ToolLookup.UseName);
        lookup.Resolve(shown)!.Name.Should().Be("crm__update");
    }

    #endregion

    #region Find

    [Fact]
    public async Task Find_puts_a_tool_named_for_the_task_first_and_says_which_ask()
    {
        var lookup = Lookup();
        var finder = lookup.MetaTools.Single(tool => tool.Name == ToolLookup.FindName);

        var outcome = (ToolOutcome)(await finder.InvokeAsync(new() { ["query"] = "send mail" }, TestContext.Current.CancellationToken))!;

        var found = outcome.Result.EnumerateArray().ToList();
        found.Select(tool => tool.GetProperty("name").GetString()).Should().Equal("mail__send", "crm__update");
        found[0].GetProperty("asks").GetBoolean().Should().BeTrue();
        found[0].GetProperty("input_schema").GetProperty("type").GetString().Should().Be("object");
    }

    [Fact]
    public async Task Find_returns_no_more_than_the_limit_and_refuses_an_empty_query()
    {
        var lookup = new ToolLookup([.. Enumerable.Range(1, 20).Select(index => Function($"crm__record_{index:00}", "Reads a record."))], [], 3);
        var finder = lookup.MetaTools.Single(tool => tool.Name == ToolLookup.FindName);

        var many = (ToolOutcome)(await finder.InvokeAsync(new() { ["query"] = "record", ["limit"] = 9 }, TestContext.Current.CancellationToken))!;
        var empty = (ToolOutcome)(await finder.InvokeAsync(new() { ["query"] = " " }, TestContext.Current.CancellationToken))!;

        many.Result.GetArrayLength().Should().Be(3);
        empty.IsError.Should().BeTrue();
        finder.Description.Should().StartWith("You have 20 more tools that are not listed here, in these groups: crm (20: record_01");
    }

    [Fact]
    public async Task Only_the_two_best_matches_carry_their_schema()
    {
        var lookup = new ToolLookup([.. Enumerable.Range(1, 6).Select(index => Function($"crm__record_{index:00}", "Reads a record."))], [], 10);
        var finder = lookup.MetaTools.Single(tool => tool.Name == ToolLookup.FindName);

        var found = (ToolOutcome)(await finder.InvokeAsync(new() { ["query"] = "record", ["limit"] = 5 }, TestContext.Current.CancellationToken))!;

        found.Result.EnumerateArray().Select(tool => tool.TryGetProperty("input_schema", out var _)).Should().Equal(true, true, false, false, false);
    }

    [Fact]
    public void Find_names_each_group_with_its_count_and_a_few_of_its_tools()
    {
        var finder = Lookup().MetaTools.Single(tool => tool.Name == ToolLookup.FindName);

        finder.Description.Should().Contain("crm (2: update, update_deal)").And.Contain("files (1: read)").And.Contain("mail (1: send)");
    }

    [Fact]
    public async Task A_group_alone_lists_every_tool_in_it_without_schemas()
    {
        var finder = Lookup().MetaTools.Single(tool => tool.Name == ToolLookup.FindName);

        var outcome = (ToolOutcome)(await finder.InvokeAsync(new() { ["group"] = "CRM" }, TestContext.Current.CancellationToken))!;

        outcome.Result.GetProperty("count").GetInt32().Should().Be(2);
        var listed = outcome.Result.GetProperty("tools").EnumerateArray().ToList();
        listed.Select(tool => tool.GetProperty("name").GetString()).Should().Equal("crm__update", "crm__update_deal");
        listed.Select(tool => tool.TryGetProperty("input_schema", out var _)).Should().OnlyContain(hasSchema => !hasSchema);
    }

    [Fact]
    public async Task An_unknown_group_is_refused_with_the_groups_there_are()
    {
        var finder = Lookup().MetaTools.Single(tool => tool.Name == ToolLookup.FindName);

        var outcome = (ToolOutcome)(await finder.InvokeAsync(new() { ["group"] = "billing" }, TestContext.Current.CancellationToken))!;

        outcome.IsError.Should().BeTrue();
        outcome.Result.GetProperty("error").GetString().Should().Be("There is no group billing. The groups are: crm, files, mail.");
    }

    [Theory]
    [InlineData("updates the deals stage", "crm__update_deal")]
    [InlineData("update_deal", "crm__update_deal")]
    [InlineData("crm__update", "crm__update")]
    [InlineData("reading files", "files__read")]
    [InlineData("pipeline", "crm__update_deal")]
    public async Task Search_ranks_by_name_group_description_and_arguments_with_word_endings_ignored(string query, string first)
    {
        var finder = Lookup().MetaTools.Single(tool => tool.Name == ToolLookup.FindName);

        var outcome = (ToolOutcome)(await finder.InvokeAsync(new() { ["query"] = query }, TestContext.Current.CancellationToken))!;

        outcome.Result.EnumerateArray().First().GetProperty("name").GetString().Should().Be(first);
    }

    [Fact]
    public async Task A_query_with_a_group_searches_only_that_group()
    {
        var finder = Lookup().MetaTools.Single(tool => tool.Name == ToolLookup.FindName);

        var outcome = (ToolOutcome)(await finder.InvokeAsync(new() { ["query"] = "send mail", ["group"] = "crm" }, TestContext.Current.CancellationToken))!;

        outcome.Result.EnumerateArray().Select(tool => tool.GetProperty("group").GetString()).Should().OnlyContain(group => group == "crm");
    }

    #endregion

    #region Test Tools

    private static List<ToolDefinition> Definitions(params (string Name, bool Server)[] tools) =>
    [
        .. tools.Select(tool => new ToolDefinition
        {
            ToolId = Guid.NewGuid(),
            Name = tool.Name,
            InputSchema = JsonElement.Parse("""{"type":"object"}"""),
            DefinedByServer = tool.Server,
        }),
    ];

    private static ToolLookup Lookup() => new(
        [
            Function("crm__update", "Changes a deal's stage. Can also send mail to the owner.", """{"type":"object","properties":{"id":{"type":"string"},"stage":{"type":"string","enum":["open","won"]}},"required":["id"],"additionalProperties":false}"""),
            new ApprovalRequiredAIFunction(Function("mail__send", "Sends an email.")),
            Function("crm__update_deal", "Moves a deal.", """{"type":"object","properties":{"pipeline":{"type":"string","description":"The sales pipeline."},"stage":{"type":"string"}}}"""),
            Function("files__read", "Reads a file."),
        ],
        ["thread_show"],
        10);

    private static async Task<JsonElement> Refusal(ToolLookup lookup, FunctionCallContent call)
    {
        var user = lookup.MetaTools.Single(tool => tool.Name == ToolLookup.UseName);
#pragma warning disable IDE0028 // The suggested collection expression does not compile for AIFunctionArguments.
        var outcome = (ToolOutcome)(await user.InvokeAsync(new AIFunctionArguments(call.Arguments), TestContext.Current.CancellationToken))!;
#pragma warning restore IDE0028
        outcome.IsError.Should().BeTrue();
        return outcome.Result;
    }

    private static FunctionCallContent Use(string callId, string name, string argumentsJson) =>
        new(callId, ToolLookup.UseName, new Dictionary<string, object?>
        {
            ["name"] = name,
            ["arguments"] = JsonElement.Parse(argumentsJson),
        });

    private static TestFunction Function(string name, string description, string schema = """{"type":"object"}""") =>
        new(name, description, JsonElement.Parse(schema));

    private sealed class TestFunction(string name, string description, JsonElement schema) : AIFunction
    {
        #region Overrides

        public override string Name => name;

        public override string Description => description;

        public override JsonElement JsonSchema => schema;

        protected override ValueTask<object?> InvokeCoreAsync(AIFunctionArguments arguments, CancellationToken cancellationToken) =>
            throw new InvalidOperationException("A looked-up tool is called through the gate, never by the lookup.");

        #endregion
    }

    #endregion
}
