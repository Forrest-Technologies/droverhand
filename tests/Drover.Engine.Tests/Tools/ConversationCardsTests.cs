namespace Drover.Engine.Tests.Tools;

public sealed class ConversationCardsTests(PostgresServer postgres)
{
    #region Private Fields

    private static readonly CardCeilings defaults = PolicyService.Cards(new DeploymentPolicy());

    #endregion

    #region Public Methods

    [Fact]
    public async Task Conversation_show_description_and_run_guidance_steer_to_inline_ui_cards_when_offered_and_omit_when_denied()
    {
        var description = ConversationCards.Show(defaults).Description;
        description.Should().Contain("inline UI card");
        description.Should().Contain(CardKinds.Board);
        description.Should().Contain(CardKinds.Table);
        description.Should().Contain(CardKinds.Checklist);
        description.Should().Contain(CardKinds.Form);
        description.Should().Contain(CardKinds.Choices);
        description.Should().Contain(CardKinds.Replies);
        description.Should().Contain("HTML");
        description.Should().Contain("screenshot");

        var script = new ScriptedModel([new TextOutput("Shown.")], [new TextOutput("Plain.")]);
        await using var world = await RunWorld.Create(postgres, script);
        world.StartHost();
        var thread = await world.NewThread();

        var first = await world.Post(thread, "Can you show MSFT as a UI?");
        (await world.WaitForStatus(first, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        world.Model.ToolsOffered[0].Should().Contain(BuiltinTool.ModelName(ConversationCards.ShowName));
        var offeredInstructions = world.Model.Requests[0].Options.Instructions ?? string.Empty;
        offeredInstructions.Should().Contain(ConversationCards.RunGuidance);
        offeredInstructions.Should().Contain(BuiltinTool.ModelName(ConversationCards.ShowName));
        offeredInstructions.Should().Contain(CardKinds.Board);
        offeredInstructions.Should().Contain("HTML");
        offeredInstructions.Should().Contain("screenshot");

        await world.Grant(ConversationCards.ShowName, GrantEffect.Deny);
        var second = await world.Post(thread, "Show another UI.");
        (await world.WaitForStatus(second, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        world.Model.ToolsOffered[1].Should().NotContain(BuiltinTool.ModelName(ConversationCards.ShowName));
        var deniedInstructions = world.Model.Requests[1].Options.Instructions ?? string.Empty;
        deniedInstructions.Should().NotContain(ConversationCards.RunGuidance);
        deniedInstructions.Should().NotContain(BuiltinTool.ModelName(ConversationCards.ShowName));
    }

    [Fact]
    public void Conversation_show_guidance_and_description_cover_live_snapshots_and_explicit_file_requests()
    {
        var description = ConversationCards.Show(defaults).Description;

        description.Should().Contain("snapshot");
        description.Should().Contain("live or refreshing");
        description.Should().Contain("refreshed on request");
        description.Should().Contain("unless the person explicitly asks for a file or a web page");

        ConversationCards.RunGuidance.Should().Contain("snapshot");
        ConversationCards.RunGuidance.Should().Contain("live or");
        ConversationCards.RunGuidance.Should().Contain("refreshing");
        ConversationCards.RunGuidance.Should().Contain("refreshed on request");
        ConversationCards.RunGuidance.Should().Contain("unless the person explicitly asks for a file");
        ConversationCards.RunGuidance.Should().Contain("web page");
        ConversationCards.VoiceCallGuidance.Should().Contain(BuiltinTool.ModelName(ConversationCards.ShowName));
    }

    [Theory]
    [InlineData("""{"kind":"replies","replies":["Yes","No"]}""", "1. Yes")]
    [InlineData("""{"kind":"choices","choices":["Morning","Evening","Tomorrow"]}""", "4. Something else")]
    [InlineData("""{"kind":"form","fields":[{"name":"day","label":"Date","type":"date"}]}""", "Date")]
    [InlineData("""{"kind":"checklist","items":[{"label":"First","state":"done"}]}""", "First (Done)")]
    [InlineData("""{"kind":"table","columns":["Name"],"rows":[["One"]]}""", "One")]
    [InlineData("""{"kind":"board","figures":[{"label":"Open","value":"1"}],"states":[],"rows":[]}""", "Open")]
    public async Task The_card_has_the_words_from_its_own_fields(string input, string words)
    {
        var result = await Show(input, defaults);
        result.GetProperty("fallback").GetString().Should().Contain(words).And.NotContain("Injected fallback");
        result.GetProperty("title").GetString().Should().Be("Sample card");
    }

    [Theory]
    [InlineData("""{"kind":"unknown"}""", "A card is one of")]
    [InlineData("""{"kind":"replies","replies":["Yes"]}""", "Quick replies need 2 to 4")]
    [InlineData("""{"kind":"choices","choices":["Morning"]}""", "A choices card needs 2 to 8")]
    [InlineData("""{"kind":"choices","choices":["Morning","MORNING"]}""", "Each choice must be different.")]
    [InlineData("""{"kind":"choices","choices":["Morning","Something Else"]}""", "DroverHand adds it")]
    [InlineData("""{"kind":"form","fields":[{"name":"x","label":"Password","type":"text"}]}""", "cannot ask for a credential")]
    [InlineData("""{"kind":"form","fields":[{"name":"x","label":"Date","type":"choice","options":["One"]}]}""", "A choice field needs")]
    [InlineData("""{"kind":"form","fields":[{"name":"x","label":"Day","type":"date"},{"name":"x","label":"Day","type":"date"}]}""", "each with its own name")]
    [InlineData("""{"kind":"form","fields":[{"name":"bad-name","label":"Day","type":"date"}]}""", "each with its own name")]
    [InlineData("""{"kind":"checklist","items":[]}""", "A checklist needs")]
    [InlineData("""{"kind":"checklist","items":[{"label":"First","state":"ok"}]}""", "A state is one of")]
    [InlineData("""{"kind":"table","columns":[],"rows":[["One"]]}""", "A table needs")]
    [InlineData("""{"kind":"table","columns":["Name"],"rows":[["One","Two"]]}""", "at most one cell per column")]
    [InlineData("""{"kind":"board","figures":[],"states":[],"rows":[]}""", "A board needs")]
    [InlineData("""{"kind":"board","figures":[{"label":"Open","value":"1","state":"done"}],"states":[],"rows":[]}""", "A state is one of")]
    [InlineData("""{"kind":"board","figures":[{"label":"Open","value":"1"}],"states":[],"rows":[{"label":"Document","link":"http://example.test"}]}""", "only to an https address")]
    [InlineData("""{"kind":"board","figures":[{"label":"Open","value":"1"}],"states":[],"rows":[{"label":"Document","link":"https://trusted.example@other.test"}]}""", "only to an https address")]
    [InlineData(
        """{"kind":"board","figures":[{"label":"A","value":"1"}],"states":[],"rows":[{"label":"\u202E"}]}""",
        "no control or format characters")]
    [InlineData(
        """
        {"kind":"board","figures":[{"label":"A","value":"1"}],"states":[],"rows":[{"label":"A",
        "link":"https://\u202E"}]}
        """,
        "no control or format characters")]
    [InlineData("""{"kind":"choices","choices":["Morn\u0000ing","Evening"]}""", "no control or format characters")]
    public async Task Invalid_cards_are_refused_with_a_reason(string input, string reason)
    {
        var show = () => Show(input, defaults);
        await show.Should().ThrowAsync<BuiltinToolException>().WithMessage($"*{reason}*");
    }

    [Theory]
    [InlineData("https://@other.test")]
    [InlineData("https://trusted.example%40other.test/report")]
    [InlineData("https://ex\u0430mple.test")]
    [InlineData("https://example\u3002test")]
    [InlineData("https://example\uFF0Etest")]
    [InlineData("https://trusted\uFF20example.test")]
    [InlineData("https://example\uFF0Fpath")]
    [InlineData("javascript:alert(1)")]
    [InlineData("data:text/html,hello")]
    [InlineData("report.pdf")]
    [InlineData("//other.test/report")]
    [InlineData("https://trusted.example\\@other.test")]
    [InlineData("https:\\\\trusted.example@other.test")]
    public async Task Unsafe_board_links_are_refused_before_storage(string link)
    {
        var linkJson = JsonSerializer.Serialize(link);
        var input = $$"""
            {"kind":"board","figures":[{"label":"Open","value":"1"}],"states":[],"rows":[{"label":"Document","link":{{linkJson}}}]}
            """;
        var show = () => Show(input, defaults);

        await show.Should().ThrowAsync<BuiltinToolException>().WithMessage("*only to an https address*");
    }

    [Fact]
    public async Task The_limits_apply_to_the_stored_bytes_and_card_position()
    {
        const string Input = """{"kind":"replies","replies":["Yes","No"]}""";
        var tooLarge = () => Show(Input, defaults with { MaxCardBytes = 50 });
        await tooLarge.Should().ThrowAsync<BuiltinToolException>().WithMessage("A card is at most 50 bytes.");

        var tooMany = () => Show(Input, defaults, earlier: 3);
        await tooMany.Should().ThrowAsync<BuiltinToolException>().WithMessage("A reply can show at most 3 cards.");

        var result = await Show(Input, defaults with { MaxCardsPerReply = int.MaxValue }, earlier: 3);
        result.GetProperty("kind").GetString().Should().Be("replies");
    }

    [Fact]
    public async Task Valid_https_board_links_are_stored_normalized()
    {
        const string Input = """
            {"kind":"board","figures":[{"label":"Open","value":"1"}],"states":[],"rows":[{"label":"Document","link":"HTTPS://EXAMPLE.TEST:443/a/../report"}]}
            """;

        var result = await Show(Input, defaults);

        result.GetProperty("rows")[0].GetProperty("link").GetString().Should().Be("https://example.test/report");
    }

    [Fact]
    public void An_option_has_one_string_and_no_hidden_value()
    {
        typeof(RepliesSpec).GetProperty(nameof(RepliesSpec.Replies))!.PropertyType
            .Should().Be<IReadOnlyList<string>>();
        typeof(ChoicesSpec).GetProperty(nameof(ChoicesSpec.Choices))!.PropertyType
            .Should().Be<IReadOnlyList<string>>();
        typeof(CardField).GetProperty(nameof(CardField.Options))!.PropertyType
            .Should().Be<IReadOnlyList<string>>();

        var properties = ConversationCards.Show(defaults).InputSchema.GetProperty("properties");
        JsonElement[] optionSchemas =
        [
            properties.GetProperty("replies").GetProperty("items"),
            properties.GetProperty("choices").GetProperty("items"),
            properties.GetProperty("fields").GetProperty("items").GetProperty("properties")
                .GetProperty("options").GetProperty("items"),
        ];
        foreach (var item in optionSchemas)
        {
            item.GetProperty("type").GetString().Should().Be("string");
            item.TryGetProperty("value", out _).Should().BeFalse();
            item.TryGetProperty("properties", out _).Should().BeFalse();
        }
    }

    [Fact]
    public void No_card_field_carries_a_hidden_value_address_or_action()
    {
        var unsafeProperties = CardTypes()
            .SelectMany(type => ReachableProperties(type))
            .Where(property => LooksLikeAHiddenValue(property.Name) && !IsAllowedDisplayValue(property))
            .Select(property => $"{property.DeclaringType!.Name}.{property.Name}")
            .Distinct()
            .Order()
            .ToArray();
        unsafeProperties.Should().BeEmpty();

        var schema = ConversationCards.Show(defaults).InputSchema;
        var schemaFields = SchemaFields(schema).ToArray();
        string[] allowedSchemaPaths =
        [
            "$.properties.figures.items.properties.value",
            "$.properties.rows.anyOf[1].items.properties.value",
            "$.properties.rows.anyOf[1].items.properties.link",
        ];
        foreach (var allowedPath in allowedSchemaPaths)
        {
            schemaFields.Select(field => field.Path).Should().Contain(allowedPath);
        }

        var unsafeSchemaFields = schemaFields
            .Where(field => LooksLikeAHiddenValue(field.Name) && !allowedSchemaPaths.Contains(field.Path))
            .Select(field => field.Path)
            .Order()
            .ToArray();
        unsafeSchemaFields.Should().BeEmpty();
    }

    [Fact]
    public async Task A_raised_count_is_used_for_both_the_schema_and_the_call()
    {
        const string Input = """{"kind":"choices","choices":["1","2","3","4","5","6","7","8","9"]}""";
        var tooMany = () => Show(Input, defaults);
        await tooMany.Should().ThrowAsync<BuiltinToolException>().WithMessage("A choices card needs 2 to 8 choices.");

        var limits = defaults with { MaxCardChoices = 9, MaxCardReplies = int.MaxValue };
        var result = await Show(Input, limits);
        result.GetProperty("choices").GetArrayLength().Should().Be(9);
        var properties = ConversationCards.Show(limits).InputSchema.GetProperty("properties");
        properties.GetProperty("choices").GetProperty("maxItems").GetInt32().Should().Be(9);
        properties.GetProperty("replies").TryGetProperty("maxItems", out _).Should().BeFalse();
    }

    [Fact]
    public async Task Board_card_without_states_or_rows_validates_and_renders()
    {
        const string Input = """{"kind":"board","figures":[{"label":"Open","value":"1"}]}""";

        var result = await Show(Input, defaults);

        result.GetProperty("kind").GetString().Should().Be(CardKinds.Board);
        result.GetProperty("states").GetArrayLength().Should().Be(0);
        result.GetProperty("rows").GetArrayLength().Should().Be(0);
        result.GetProperty("fallback").GetString().Should().Contain("Open");
    }

    [Fact]
    public async Task Card_with_null_optional_booleans_and_empty_options_on_text_field_validates()
    {
        const string Choices = """{"kind":"choices","title":"Pick one","choices":["One","Two"],"multiple":null}""";
        const string Form = """
            {"kind":"form","title":"Fill in","fields":[
                {"name":"note","label":"Note","type":"text","required":null,"options":[]},
                {"name":"date","label":"Date","type":"date","required":null},
                {"name":"count","label":"Count","type":"number","required":null,"options":[]}]}
            """;

        var choices = await Show(Choices, defaults);
        choices.GetProperty("multiple").GetBoolean().Should().BeFalse();

        var form = await Show(Form, defaults);
        form.GetProperty("fields").GetArrayLength().Should().Be(3);
        form.GetProperty("fields")[0].GetProperty("required").GetBoolean().Should().BeFalse();
        form.GetProperty("fields")[1].GetProperty("required").GetBoolean().Should().BeFalse();
        form.GetProperty("fields")[2].GetProperty("required").GetBoolean().Should().BeFalse();
    }

    [Theory]
    [InlineData("Family 👨‍👩‍👧‍👦")]
    [InlineData("Scotland 🏴󠁧󠁢󠁳󠁣󠁴󠁿")]
    [InlineData("Keycap 1️⃣")]
    [InlineData("Morning\tand evening")]
    public async Task Emoji_joiners_and_tabs_in_card_text_are_plain_text(string text)
    {
        var choices = JsonSerializer.Serialize(new[] { text, "Something" });
        var input = $$"""{"kind":"choices","title":"When","choices":{{choices}}}""";

        var result = await Show(input, defaults);

        result.GetProperty("choices")[0].GetString().Should().Be(text);
    }

    [Theory]
    [InlineData("Hello\U000E0061\U000E0062\U000E007F")]
    [InlineData("\U000E0068\U000E0069\U000E007F")]
    [InlineData("\U000E007F")]
    [InlineData("\U0001F3F4\U000E0067\U000E0062")]
    [InlineData("\U0001F3F4\U000E007F")]
    [InlineData("\U0001F3F4\U000E0061\U000E0062\U000E0063\U000E0064\U000E0065\U000E0066\U000E0067\U000E007F")]
    public async Task Tag_characters_outside_a_flag_sequence_are_refused(string text)
    {
        var choices = JsonSerializer.Serialize(new[] { text, "Something" });
        var input = $$"""{"kind":"choices","title":"When","choices":{{choices}}}""";
        var show = () => Show(input, defaults);

        await show.Should().ThrowAsync<BuiltinToolException>().WithMessage("*no control or format characters*");
    }

    [Fact]
    public void Schema_names_the_fields_each_kind_requires()
    {
        var schema = ConversationCards.Show(defaults).InputSchema;

        var required = schema.GetProperty("oneOf").EnumerateArray().ToDictionary(
            branch => branch.GetProperty("properties").GetProperty("kind").GetProperty("const").GetString()!,
            branch => branch.GetProperty("required").EnumerateArray().Select(name => name.GetString()!).ToArray());

        string[] kinds =
        [
            CardKinds.Replies, CardKinds.Choices, CardKinds.Form, CardKinds.Checklist, CardKinds.Table, CardKinds.Board,
        ];
        required.Keys.Should().BeEquivalentTo(kinds);
        required[CardKinds.Replies].Should().Equal("replies");
        required[CardKinds.Choices].Should().Equal("choices");
        required[CardKinds.Form].Should().Equal("fields");
        required[CardKinds.Checklist].Should().Equal("items");
        required[CardKinds.Table].Should().Equal("columns", "rows");
        required[CardKinds.Board].Should().Equal("figures");

        schema.GetProperty("properties").GetProperty("kind").GetProperty("description").GetString()
            .Should().Contain(CardKinds.Board).And.Contain("figures");
    }

    #endregion

    #region Private Methods

    private static async Task<JsonElement> Show(string input, CardCeilings limits, int earlier = 0)
    {
        var arguments = JsonObject.Create(JsonElement.Parse(input))!;
        arguments["title"] = "Sample card";
        arguments["fallback"] = "Injected fallback";
        var call = new BuiltinToolCall(
            JsonSerializer.SerializeToElement(arguments), Guid.Empty, Guid.Empty, Guid.Empty, null!,
            _ => Task.CompletedTask, () => Task.CompletedTask, _ => { })
        {
            EarlierCallsOfSameTool = earlier,
        };

        return await ConversationCards.Show(limits).Run(call, TestContext.Current.CancellationToken);
    }

    private static IEnumerable<Type> CardTypes()
    {
        Assembly[] assemblies = [typeof(CardSpec).Assembly, typeof(ConversationCardsTests).Assembly];
        return assemblies.Distinct()
            .SelectMany(assembly => assembly.GetTypes())
            .Where(type => typeof(CardSpec).IsAssignableFrom(type));
    }

    private static IEnumerable<PropertyInfo> ReachableProperties(Type type, HashSet<Type>? seen = null)
    {
        seen ??= [];
        if (!seen.Add(type))
        {
            yield break;
        }

        if (type.HasElementType)
        {
            foreach (var inner in ReachableProperties(type.GetElementType()!, seen))
            {
                yield return inner;
            }

            yield break;
        }

        foreach (var argument in type.GetGenericArguments())
        {
            foreach (var inner in ReachableProperties(argument, seen))
            {
                yield return inner;
            }
        }

        if (type.Namespace?.StartsWith("System", StringComparison.Ordinal) is true)
        {
            yield break;
        }

        foreach (var property in type.GetProperties())
        {
            yield return property;

            foreach (var inner in ReachableProperties(property.PropertyType, seen))
            {
                yield return inner;
            }
        }
    }

    private static bool LooksLikeAHiddenValue(string name)
    {
        string[] unsafeWords = ["value", "url", "link", "href", "action"];
        return unsafeWords.Any(word => name.Contains(word, StringComparison.OrdinalIgnoreCase));
    }

    private static bool IsAllowedDisplayValue(PropertyInfo property) =>
        property is { DeclaringType: var type, Name: var name }
        && ((type == typeof(CardFigure) && name == nameof(CardFigure.Value))
            || (type == typeof(CardRow) && name is nameof(CardRow.Value) or nameof(CardRow.Link)));

    private static IEnumerable<(string Name, string Path)> SchemaFields(JsonElement schema, string path = "$")
    {
        if (schema.ValueKind is JsonValueKind.Object)
        {
            foreach (var property in schema.EnumerateObject())
            {
                var propertyPath = $"{path}.{property.Name}";
                if (property.Name == "properties" && property.Value.ValueKind is JsonValueKind.Object)
                {
                    foreach (var field in property.Value.EnumerateObject())
                    {
                        yield return (field.Name, $"{propertyPath}.{field.Name}");
                    }
                }

                foreach (var field in SchemaFields(property.Value, propertyPath))
                {
                    yield return field;
                }
            }
        }
        else if (schema.ValueKind is JsonValueKind.Array)
        {
            var index = 0;
            foreach (var item in schema.EnumerateArray())
            {
                foreach (var field in SchemaFields(item, $"{path}[{index}]"))
                {
                    yield return field;
                }

                index++;
            }
        }
    }

    #endregion
}
