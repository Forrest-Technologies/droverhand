namespace Drover.Presentation.Tests.ViewModels.ModelPicker;

/// <summary>
/// The model picker without its drawing: one list grouped by connection, a page that grows both ways, search,
/// keys, the options of the highlighted model, and the whole choice it hands back. Fixtures use visibly sample names.
/// </summary>
public sealed class ModelPickerViewModelTests
{
    #region Private Fields

    private const string Medium = "medium";

    private const string SampleKind = "Scripted model";

    private static readonly IReadOnlyList<string> lowToHigh = ["low", Medium, "high"];

    #endregion

    #region Public Methods

    [Fact]
    public void Model_picker_lists_favorites_first_then_every_connection_in_one_list_without_a_cap()
    {
        var models = Many(5, 400);
        models[10] = models[10] with { Favorite = true };
        models[450] = models[450] with { Favorite = true };
        models[1999] = models[1999] with { Favorite = true };
        var picker = Offered(
            new(
                models,
                [new(Connection(9), "Sample sign-in connection", SampleKind, "Sign in to use it.", "sign-in")],
                new(null, null, null, null),
                CanAddConnections: true));
        picker.RecentModels = () => [new(Connection(2), "sample-0002"), new(Connection(3), "sample-0005")];
        picker.Open();

        var walked = Walk(picker);

        walked.Select(entry => entry.Key).Should().OnlyHaveUniqueItems();
        walked.Count.Should().Be(picker.TotalCount);
        walked.Where(entry => entry.Key.StartsWith("model:", StringComparison.Ordinal)).Should().HaveCount(2000);
        walked.Where(entry => entry.Key.StartsWith("favorite:", StringComparison.Ordinal)).Should().HaveCount(3);
        walked.Where(entry => entry.Key.StartsWith("recent:", StringComparison.Ordinal)).Should().HaveCount(2);

        var models2000 = walked.Where(entry => entry.Key.StartsWith("model:", StringComparison.Ordinal)).Select(entry => entry.Model!).ToList();
        models2000.Should().Equal(models.Select(option => option.Model));

        walked.Where(entry => entry.Kind is ModelPickerEntryKind.Header).Select(entry => entry.Label).Should().Equal(
            "Favorites",
            "Recent models",
            "Sample connection 1",
            "Sample connection 2",
            "Sample connection 3",
            "Sample connection 4",
            "Sample connection 5",
            "Sample sign-in connection");
        walked[^1].Kind.Should().Be(ModelPickerEntryKind.AddConnection);
        walked[^1].Label.Should().Be("Add a model connection");
        walked[^1].Href.Should().Be(Addresses.Models);
        Enum.GetNames<ModelPickerEntryKind>().Should().BeEquivalentTo(["Header", "Model", "Unavailable", "AddConnection"]);
        walked.Select(entry => entry.Label).Should().NotContain(label => label.Contains("more", StringComparison.OrdinalIgnoreCase));
    }

    [Fact]
    public void Model_picker_page_stays_bounded_while_every_model_stays_reachable()
    {
        var picker = Offered(Input(Many(5, 400)));
        picker.Open();
        var most = picker.Shown.Count;
        var first = picker.Shown[0];

        while (picker.ReachedEnd())
        {
            most = Math.Max(most, picker.Shown.Count);
        }

        var last = picker.Shown[^1];
        last.Key.Should().Be($"model:{Connection(5):N}:sample-0400");

        while (picker.ReachedStart())
        {
            most = Math.Max(most, picker.Shown.Count);
        }

        most.Should().BeLessThanOrEqualTo(200);
        picker.Shown[0].Key.Should().Be(first.Key);
        picker.Shown[0].Kind.Should().Be(ModelPickerEntryKind.Header);
        picker.TotalCount.Should().Be(2005);
    }

    [Fact]
    public void Model_picker_jump_lands_on_a_section_past_the_first_page()
    {
        var picker = Offered(Input(Many(5, 400)));
        picker.Open();
        var fifth = $"connection:{Connection(5):N}";
        picker.Shown.Select(entry => entry.Key).Should().NotContain($"header:{fifth}");

        picker.JumpTo(fifth);

        picker.Shown.Select(entry => entry.Key).Should().Contain($"header:{fifth}");
        picker.Sections.Single(section => section.InView).Key.Should().Be(fifth);
        picker.Shown.Count.Should().BeLessThanOrEqualTo(200);
        picker.Highlighted!.SectionKey.Should().Be(fifth);
    }

    [Fact]
    public void Model_picker_section_in_view_follows_the_first_visible_row()
    {
        var picker = Offered(Input(Many(3, 100)));
        picker.Open();
        picker.Sections.Single(section => section.InView).Key.Should().Be($"connection:{Connection(1):N}");

        picker.ShowingFrom($"model:{Connection(3):N}:sample-0050");
        picker.Sections.Single(section => section.InView).Key.Should().Be($"connection:{Connection(3):N}");

        picker.ShowingFrom($"header:connection:{Connection(2):N}");
        picker.Sections.Single(section => section.InView).Key.Should().Be($"connection:{Connection(2):N}");
        picker.Sections.Select(section => section.Name).Should().Equal("Sample connection 1", "Sample connection 2", "Sample connection 3");
    }

    [Fact]
    public void Model_picker_search_matches_name_id_vendor_and_connection_in_any_word_order()
    {
        var picker = Offered(Input(
            [
                Option(Connection(1), "Sample connection 1", "acme/sample-large", "Sample large model"),
                Option(Connection(1), "Sample connection 1", "sample-small", "Sample small model"),
                Option(Connection(2), "Other place", "zeta/tiny", "Sample café model"),
            ]));

        Names(picker, "large sample").Should().Equal("Sample large model");
        Names(picker, "SAMPLE   LARGE").Should().Equal("Sample large model");
        Names(picker, "acme").Should().Equal("Sample large model");
        Names(picker, "sample-large").Should().Equal("Sample large model");
        Names(picker, "acme/sample-large").Should().Equal("Sample large model");
        Names(picker, "tiny").Should().Equal("Sample café model");
        Names(picker, "other place").Should().Equal("Sample café model");
        Names(picker, "other tiny").Should().Equal("Sample café model");
        Names(picker, "connection 1 small").Should().Equal("Sample small model");
        Names(picker, "Scripted").Should().HaveCount(3, "every connection here has the same kind name");
        Names(picker, "cafe").Should().Equal("Sample café model");
        Names(picker, "CAFÉ").Should().Equal("Sample café model");
        Names(picker, "cafe\u0301").Should().Equal("Sample café model");
        Names(picker, "large other").Should().BeEmpty("every word must match something in the same model");
    }

    [Fact]
    public void Model_picker_search_hides_favorites_and_recent_so_no_model_shows_twice()
    {
        var models = Many(2, 5);
        models[1] = models[1] with { Favorite = true };
        var picker = Offered(Input(models));
        picker.RecentModels = () => [new(Connection(1), "sample-0003")];
        picker.Open();
        picker.Shown.Select(entry => entry.Label).Should().Contain(["Favorites", "Recent models"]);

        picker.Query = "sample";

        picker.Shown.Select(entry => entry.Key).Should().NotContain(key => key.StartsWith("favorite:", StringComparison.Ordinal) || key.StartsWith("recent:", StringComparison.Ordinal));
        picker.Shown.Where(entry => entry.Kind is ModelPickerEntryKind.Model)
            .GroupBy(entry => (entry.ConnectionId, entry.Model))
            .Should().OnlyContain(group => group.Count() == 1);
        picker.Shown.Count(entry => entry.Kind is ModelPickerEntryKind.Model).Should().Be(10);
        picker.Sections.Select(section => section.Kind).Should().OnlyContain(kind => kind == ModelPickerSectionKind.Connection);
        picker.Shown.Where(entry => entry.Kind is ModelPickerEntryKind.Model).Should().OnlyContain(entry => entry.Provider!.StartsWith("Sample connection", StringComparison.Ordinal));

        picker.Query = string.Empty;
        picker.Shown.Select(entry => entry.Label).Should().Contain(["Favorites", "Recent models"]);
    }

    [Fact]
    public void Model_picker_keys_cross_section_headers_and_extend_the_page_at_its_edge()
    {
        var picker = Offered(Input(Many(3, 150)));
        picker.Open();
        picker.Highlighted!.Key.Should().Be($"model:{Connection(1):N}:sample-0001");

        for (var step = 0; step < 440; step++)
        {
            picker.MoveNext().Should().BeTrue();
            picker.Highlighted!.Kind.Should().Be(ModelPickerEntryKind.Model, "the highlight skips headers");
            picker.Shown.Should().Contain(picker.Highlighted, "the page extends so the highlight never stops at its edge");
            picker.Shown.Count.Should().BeLessThanOrEqualTo(200);
        }

        picker.Highlighted!.SectionKey.Should().Be($"connection:{Connection(3):N}");
        picker.Highlighted.Model.Should().Be("sample-0141");

        picker.Last().Should().BeTrue();
        picker.Highlighted!.Model.Should().Be("sample-0150");
        picker.MoveNext().Should().BeFalse("it stops at the last model");
        picker.PreviousSection().Should().BeTrue();
        picker.Highlighted!.Key.Should().Be($"model:{Connection(3):N}:sample-0001");
        picker.PreviousSection().Should().BeTrue();
        picker.Highlighted!.Key.Should().Be($"model:{Connection(2):N}:sample-0001");
        picker.NextSection().Should().BeTrue();
        picker.Highlighted!.Key.Should().Be($"model:{Connection(3):N}:sample-0001");
        picker.MovePrevious().Should().BeTrue();
        picker.Highlighted!.Key.Should().Be($"model:{Connection(2):N}:sample-0150", "going back crosses the header too");

        picker.First().Should().BeTrue();
        picker.Highlighted!.Key.Should().Be($"model:{Connection(1):N}:sample-0001");
        picker.MovePrevious().Should().BeFalse();
        picker.PageDown().Should().BeTrue();
        picker.Highlighted!.Model.Should().Be("sample-0011");
        picker.PageUp().Should().BeTrue();
        picker.Highlighted!.Model.Should().Be("sample-0001");
    }

    [Fact]
    public void Model_picker_opens_with_the_current_model_highlighted_even_past_the_first_page()
    {
        var picker = Offered(Input(Many(5, 400), new(Connection(4), "sample-0350", null, null)));

        picker.Open();

        picker.Highlighted!.Key.Should().Be($"model:{Connection(4):N}:sample-0350");
        picker.Highlighted.Current.Should().BeTrue();
        picker.Shown.Should().Contain(picker.Highlighted);
        picker.Shown.Count.Should().BeLessThanOrEqualTo(200);
        picker.Sections.Single(section => section.InView).Key.Should().Be($"connection:{Connection(4):N}");

        var unlisted = Offered(Input(Many(5, 400), new(Connection(4), "sample-9999", null, null)));
        unlisted.Open();
        unlisted.Highlighted!.Key.Should().Be($"model:{Connection(1):N}:sample-0001", "the first model when the current one is not listed");
        unlisted.Shown[0].Kind.Should().Be(ModelPickerEntryKind.Header);
    }

    [Fact]
    public void Model_picker_options_show_only_the_efforts_the_highlighted_model_takes()
    {
        var picker = Offered(Input(
            [
                Option(Connection(1), "Sample connection 1", "sample-a", "Sample model A", efforts: ["xhigh", "low", "turbo", "high"]),
                Option(Connection(1), "Sample connection 1", "sample-b", "Sample model B", efforts: lowToHigh),
                Option(Connection(1), "Sample connection 1", "sample-c", "Sample model C"),
            ]));
        picker.Open();

        Highlight(picker, "sample-a");
        picker.EffortOptions.Select(option => option.Value).Should().Equal(string.Empty, "low", "high", "xhigh", "turbo");
        picker.EffortOptions.Select(option => option.Label).Should().Equal("Model's default", "Low", "High", "Extra high", "Turbo");
        picker.EffortOptions[0].Checked.Should().BeTrue();

        Highlight(picker, "sample-b");
        picker.EffortOptions.Select(option => option.Value).Should().Equal(string.Empty, "low", Medium, "high");

        Highlight(picker, "sample-c");
        picker.EffortOptions.Should().BeEmpty();
        picker.HasOptions.Should().BeFalse();
    }

    [Fact]
    public void Model_picker_options_hide_web_search_for_a_model_without_it()
    {
        var picker = Offered(Input(
            [
                Option(Connection(1), "Sample connection 1", "sample-a", "Sample model A", web: true),
                Option(Connection(1), "Sample connection 1", "sample-b", "Sample model B"),
            ]));
        picker.Open();

        Highlight(picker, "sample-a");
        picker.WebSearchOptions.Select(option => option.Label).Should().Equal("Off", "When needed", "Always");
        picker.WebSearchOptions.Select(option => option.Value).Should().Equal("off", "automatic", "on");
        picker.WebSearchOptions.Single(option => option.Checked).Value.Should().Be("off");
        picker.HasOptions.Should().BeTrue();

        Highlight(picker, "sample-b");
        picker.WebSearchOptions.Should().BeEmpty();
        picker.HasOptions.Should().BeFalse();
    }

    [Fact]
    public void Model_picker_carries_the_current_effort_to_a_model_that_takes_it_and_falls_back_otherwise()
    {
        var picker = Offered(new(
            [
                Option(Connection(1), "Sample connection 1", "sample-current", "Sample current model", efforts: lowToHigh, web: true),
                Option(Connection(1), "Sample connection 1", "sample-takes", "Sample takes model", efforts: [Medium, "high"], web: true),
                Option(Connection(1), "Sample connection 1", "sample-bot", "Sample bot model", efforts: ["low", "max"]),
                Option(Connection(1), "Sample connection 1", "sample-none", "Sample none model", efforts: ["minimal"]),
            ],
            [],
            new(Connection(1), "sample-current", "high", "automatic"),
            BotReasoningEffort: "low"));
        picker.Open();

        Checked(picker.EffortOptions).Should().Be("high", "the current model shows the current choice");
        Checked(picker.WebSearchOptions).Should().Be("automatic");

        Highlight(picker, "sample-takes");
        Checked(picker.EffortOptions).Should().Be("high", "a model that takes the current effort gets it carried over");
        Checked(picker.WebSearchOptions).Should().Be("automatic");

        Highlight(picker, "sample-bot");
        Checked(picker.EffortOptions).Should().Be("low", "else the bot's effort when the model takes that");

        Highlight(picker, "sample-none");
        Checked(picker.EffortOptions).Should().Be(string.Empty, "else the model's default");
    }

    [Fact]
    public async Task Model_picker_choosing_a_model_without_options_closes_and_with_options_stays_open()
    {
        List<ModelPickerChoice> chosen = [];
        var picker = Offered(Input(
            [
                Option(Connection(1), "Sample connection 1", "sample-plain", "Sample plain model"),
                Option(Connection(1), "Sample connection 1", "sample-rich", "Sample rich model", efforts: lowToHigh),
            ],
            new(Connection(1), "sample-plain", null, null)));
        picker.Chosen = choice =>
        {
            chosen.Add(choice);
            return Task.CompletedTask;
        };
        picker.Open();

        (await picker.Choose(Entry(picker, "sample-plain"))).Should().BeTrue("the current model, and nothing changed");
        chosen.Should().BeEmpty("choosing what is already chosen raises nothing");

        (await picker.Choose(Entry(picker, "sample-rich"))).Should().BeFalse("a model with options keeps the picker open for its effort");
        chosen.Should().ContainSingle();
        picker.Highlighted!.Model.Should().Be("sample-rich");
        picker.Highlighted.Current.Should().BeTrue();
        Entry(picker, "sample-plain").Current.Should().BeFalse();

        (await picker.Choose(Entry(picker, "sample-rich"))).Should().BeFalse("choosing it again changes nothing and still has an effort to pick");
        chosen.Should().ContainSingle();

        (await picker.ChooseEffort(Entry(picker, "sample-rich"), "high")).Should().BeTrue("choosing an option closes");
        chosen.Should().HaveCount(2);
        chosen[1].Should().Be(new ModelPickerChoice(Connection(1), "sample-rich", "high", null));

        (await picker.Choose(Entry(picker, "sample-plain"))).Should().BeTrue("a model without options closes");
        chosen.Should().HaveCount(3);
    }

    [Fact]
    public void Model_picker_section_rows_show_the_vendor_and_favorites_show_the_connection()
    {
        var picker = Offered(Input(
            [
                Option(Connection(1), "Sample connection 1", "acme/sample-routed", "Sample routed model", favorite: true),
                Option(Connection(1), "Sample connection 1", "sample-plain", "Sample plain model"),
            ]));
        picker.RecentModels = () => [new(Connection(1), "sample-plain")];
        picker.Open();

        picker.Shown.Single(entry => entry.Key.StartsWith("model:", StringComparison.Ordinal) && entry.Model == "acme/sample-routed").Provider.Should().Be("acme");
        picker.Shown.Single(entry => entry.Key.StartsWith("model:", StringComparison.Ordinal) && entry.Model == "sample-plain").Provider.Should().BeNull("an id without a vendor repeats nothing");
        picker.Shown.Single(entry => entry.Key.StartsWith("favorite:", StringComparison.Ordinal)).Provider.Should().Be("Sample connection 1");
        picker.Shown.Single(entry => entry.Key.StartsWith("recent:", StringComparison.Ordinal)).Provider.Should().Be("Sample connection 1");

        picker.Query = "routed";
        picker.Shown.Single(entry => entry.Kind is ModelPickerEntryKind.Model).Provider.Should().Be("Sample connection 1", "search results name the connection");
    }

    [Fact]
    public async Task Model_picker_choice_holds_model_connection_effort_and_web_search_together()
    {
        List<ModelPickerChoice> chosen = [];
        var picker = Offered(new(
            [
                Option(Connection(1), "Sample connection 1", "sample-a", "Sample model A", efforts: lowToHigh, web: true),
                Option(Connection(2), "Sample connection 2", "sample-b", "Sample model B", efforts: lowToHigh, web: true),
                Option(Connection(2), "Sample connection 2", "sample-c", "Sample model C"),
            ],
            [],
            new(Connection(1), "sample-a", "high", "automatic"),
            OffersBotDefault: true));
        picker.Chosen = choice =>
        {
            chosen.Add(choice);
            return Task.CompletedTask;
        };
        picker.Open();

        await picker.Choose(Entry(picker, "sample-b"));
        chosen.Single().Should().Be(new ModelPickerChoice(Connection(2), "sample-b", "high", "automatic"), "the whole state goes, with the current options carried over");

        await picker.ChooseEffort(Entry(picker, "sample-b"), "low");
        chosen[^1].Should().Be(new ModelPickerChoice(Connection(2), "sample-b", "low", "automatic"));

        await picker.ChooseWebSearch(Entry(picker, "sample-b"), "on");
        chosen[^1].Should().Be(new ModelPickerChoice(Connection(2), "sample-b", "low", "on"));

        (await picker.ChooseEffort(Entry(picker, "sample-b"), "xhigh")).Should().BeFalse("the model does not take it");
        (await picker.ChooseWebSearch(Entry(picker, "sample-c"), "on")).Should().BeFalse("the model has no web search");

        await picker.Choose(Entry(picker, "sample-c"));
        chosen[^1].Should().Be(new ModelPickerChoice(Connection(2), "sample-c", null, null), "a family the model lacks is null");

        var reset = picker.Shown.Single(entry => entry.IsBotDefault);
        reset.Label.Should().Be("Use the bot's default");
        (await picker.Choose(reset)).Should().BeTrue();
        chosen[^1].Should().Be(new ModelPickerChoice(null, null, null, null));
    }

    [Fact]
    public async Task Model_picker_choice_follows_the_bot_while_the_conversation_follows_the_bot()
    {
        List<ModelPickerChoice> chosen = [];
        var picker = Offered(new(
            [
                Option(Connection(1), "Sample connection 1", "sample-a", "Sample model A", efforts: lowToHigh, web: true),
                Option(Connection(1), "Sample connection 1", "sample-b", "Sample model B", efforts: lowToHigh, web: true),
            ],
            [],
            new(Connection(1), "sample-a", null, null),
            BotReasoningEffort: Medium,
            BotWebSearch: "off",
            OffersBotDefault: true,
            FollowsBot: true));
        picker.Chosen = choice =>
        {
            chosen.Add(choice);
            return Task.CompletedTask;
        };
        picker.Open();

        picker.Shown.Single(entry => entry.IsBotDefault).Current.Should().BeTrue();
        Entry(picker, "sample-a").Current.Should().BeFalse("the default row stands for it");
        Checked(picker.EffortOptions).Should().Be(Medium, "following the bot shows the bot's effort");

        await picker.Choose(Entry(picker, "sample-b"));
        chosen.Single().Should().Be(new ModelPickerChoice(Connection(1), "sample-b", null, null), "what following the bot gives is not sent as a choice");

        await picker.ChooseEffort(Entry(picker, "sample-b"), Medium);
        chosen[^1].Should().Be(new ModelPickerChoice(Connection(1), "sample-b", Medium, null), "an effort the person picks is always sent");
    }

    [Fact]
    public async Task Model_picker_starring_a_model_adds_it_to_favorites_and_puts_it_back_when_saving_fails()
    {
        List<(Guid Connection, string Model, bool Favorite)> saved = [];
        var failing = false;
        List<(string Words, ToastKind Kind)> notices = [];
        var picker = Offered(Input(Many(1, 3)));
        picker.SaveFavorite = (connection, model, favorite) =>
        {
            saved.Add((connection, model, favorite));
            return failing ? Task.FromException(new HttpRequestException("down")) : Task.CompletedTask;
        };
        picker.Notice = (words, kind) => notices.Add((words, kind));
        picker.Open();
        picker.Shown.Select(entry => entry.Label).Should().NotContain("Favorites");

        await picker.ToggleFavorite(Entry(picker, "sample-0002"));

        saved.Should().Equal((Connection(1), "sample-0002", true));
        picker.Shown.Take(2).Select(entry => entry.Label).Should().Equal("Favorites", "Sample model 0002");
        picker.Shown.Where(entry => entry.Model == "sample-0002").Should().HaveCount(2).And.OnlyContain(entry => entry.Favorite);
        picker.Shown.Count(entry => entry.Key.StartsWith("model:", StringComparison.Ordinal)).Should().Be(3, "it stays in its own section");

        failing = true;
        await picker.ToggleFavorite(Entry(picker, "sample-0003"));

        picker.Shown.Count(entry => entry.Key.StartsWith("favorite:", StringComparison.Ordinal)).Should().Be(1, "the star is put back");
        Entry(picker, "sample-0003").Favorite.Should().BeFalse();
        notices.Should().Equal(("DroverHand could not save the favorite. Try again.", ToastKind.Error));

        await picker.ToggleFavorite(Entry(picker, "sample-0002"));
        picker.Shown.Count(entry => entry.Key.StartsWith("favorite:", StringComparison.Ordinal)).Should().Be(1, "removing it failed, so it is starred again");
        notices.Should().HaveCount(2);

        failing = false;
        await picker.ToggleFavorite(Entry(picker, "sample-0002"));
        picker.Shown.Select(entry => entry.Label).Should().NotContain("Favorites");
        saved.Last().Should().Be((Connection(1), "sample-0002", false));
    }

    [Fact]
    public async Task Model_picker_shows_a_connection_needing_sign_in_as_a_section_with_one_action()
    {
        var picker = Offered(new(
            Many(1, 2),
            [
                new(Connection(8), "Sample sign-in connection", SampleKind, "Sign in to use Sample sign-in connection.", "sign-in"),
                new(Connection(9), "Sample broken connection", SampleKind, "Its key is not set.", "manage"),
            ],
            new(null, null, null, null),
            CanAddConnections: false));
        picker.Open();

        picker.Sections.Select(section => (section.Name, section.Kind, section.Available)).Should().Equal(
            ("Sample connection 1", ModelPickerSectionKind.Connection, true),
            ("Sample broken connection", ModelPickerSectionKind.Unavailable, false),
            ("Sample sign-in connection", ModelPickerSectionKind.Unavailable, false));

        var signIn = picker.Shown.Single(entry => entry.Kind is ModelPickerEntryKind.Unavailable && entry.ConnectionId == Connection(8));
        signIn.Problem.Should().Be("Sign in to use Sample sign-in connection.");
        signIn.ActionLabel.Should().Be("Sign in to Sample sign-in connection");
        signIn.Action.Should().Be("sign-in");
        signIn.Href.Should().Be(Addresses.Models);
        picker.Shown.Single(entry => entry.Kind is ModelPickerEntryKind.Unavailable && entry.ConnectionId == Connection(9)).ActionLabel.Should().Be("Manage model connections");
        picker.Shown.Count(entry => entry.Kind is ModelPickerEntryKind.Header && entry.SectionKey == $"unavailable:{Connection(8):N}").Should().Be(1);
        picker.Shown.Select(entry => entry.Kind).Should().NotContain(ModelPickerEntryKind.AddConnection);
        (await picker.Choose(signIn)).Should().BeFalse("an unavailable line is not a model");

        for (var step = 0; step < 5; step++)
        {
            picker.MoveNext();
        }

        picker.Highlighted!.Kind.Should().Be(ModelPickerEntryKind.Model, "the keys never stop on an unavailable line");

        picker.Query = "sign-in";
        picker.Sections.Select(section => section.Name).Should().Equal("Sample sign-in connection");
        picker.Query = "scripted";
        picker.Sections.Where(section => section.Kind is ModelPickerSectionKind.Unavailable).Should().HaveCount(2, "the kind name matches too");
        picker.Query = "connection 1";
        picker.Sections.Select(section => section.Kind).Should().OnlyContain(kind => kind == ModelPickerSectionKind.Connection);
    }

    [Fact]
    public void Model_picker_chip_names_the_model_and_its_effort()
    {
        var models = new[]
        {
            Option(Connection(1), "Sample connection 1", "sample-a", "Sample model A", efforts: lowToHigh),
            Option(Connection(1), "Sample connection 1", "sample-b", "Sample model B"),
        };
        var picker = Offered(new(models, [], new(Connection(1), "sample-a", "high", null)));
        picker.ChipLabel.Should().Be("Sample model A · High");

        picker.UpdateCurrent(new(Connection(1), "sample-a", string.Empty, null));
        picker.ChipLabel.Should().Be("Sample model A", "the model's default names no effort");

        picker.UpdateCurrent(new(Connection(1), "sample-b", "high", null));
        picker.ChipLabel.Should().Be("Sample model B", "a model that does not take the effort does not show it");

        var footer = Offered(new(models, [], new(Connection(1), "sample-a", null, null), CurrentName: "Sample model A", BotReasoningEffort: Medium, OffersBotDefault: true, FollowsBot: true));
        footer.ChipLabel.Should().Be("Sample model A · Medium", "the bot's own model at the bot's effort shows the bot's effort");

        var unlisted = Offered(new([], [], new(Connection(1), "sample-z", null, null), CurrentName: "Sample model Z"));
        unlisted.ChipLabel.Should().Be("Sample model Z");
    }

    [Fact]
    public async Task Model_picker_states_say_what_is_happening_and_what_to_do()
    {
        var retried = 0;
        var picker = new ModelPickerViewModel
        {
            OnRetry = () =>
            {
                retried++;
                return Task.CompletedTask;
            },
        };
        picker.State.Should().Be(ModelPickerState.Loading);
        picker.StateMessage.Should().Be("Loading the models.");
        picker.StateActionLabel.Should().BeNull();

        picker.ShowFailed();
        picker.State.Should().Be(ModelPickerState.Failed);
        picker.StateMessage.Should().Be("DroverHand could not load the models.");
        picker.StateActionLabel.Should().Be("Try again");
        await picker.Retry();
        retried.Should().Be(1);

        picker.Offer(new([], [], new(null, null, null, null)));
        picker.State.Should().Be(ModelPickerState.Empty);
        picker.StateMessage.Should().Be("No model can answer yet.");
        picker.StateActionLabel.Should().Be("Manage model connections");
        picker.StateActionHref.Should().Be(Addresses.Models);

        picker.Offer(Input(Many(1, 3)));
        picker.State.Should().Be(ModelPickerState.Ready);
        picker.StateMessage.Should().BeEmpty();

        picker.Query = "nothing like this";
        picker.State.Should().Be(ModelPickerState.NoMatch);
        picker.StateMessage.Should().Be("No model matches \"nothing like this\".");
        picker.StateActionLabel.Should().Be("Clear the search");

        picker.ClearSearch();
        picker.State.Should().Be(ModelPickerState.Ready);
        picker.Shown.Count(entry => entry.Kind is ModelPickerEntryKind.Model).Should().Be(3);
    }

    [Fact]
    public void Model_picker_keeps_the_search_and_the_highlight_when_the_models_are_offered_again()
    {
        var picker = Offered(Input(Many(2, 20)));
        picker.Open();
        picker.Query = "0015";
        picker.Highlighted!.Model.Should().Be("sample-0015");

        picker.Offer(Input(Many(2, 20)));

        picker.Query.Should().Be("0015");
        picker.Highlighted!.Model.Should().Be("sample-0015");
        picker.Shown.Where(entry => entry.Kind is ModelPickerEntryKind.Model).Should().HaveCount(2);
    }

    [Fact]
    public void Model_picker_effort_words_are_the_levels_in_plain_words()
    {
        ModelPickerWords.Effort("minimal").Should().Be("Minimal");
        ModelPickerWords.Effort("low").Should().Be("Low");
        ModelPickerWords.Effort(Medium).Should().Be("Medium");
        ModelPickerWords.Effort("high").Should().Be("High");
        ModelPickerWords.Effort("xhigh").Should().Be("Extra high");
        ModelPickerWords.Effort("max").Should().Be("Max");
        ModelPickerWords.Effort(string.Empty).Should().Be("Model's default");
        ModelPickerWords.Effort("ULTRA").Should().Be("Ultra", "an unknown level is shown as itself in sentence case");
    }

    #endregion

    #region Private Methods

    private static Guid Connection(int number) => new($"0196f1a0-0000-7000-8000-0000000000{number:x2}");

    private static ConversationModelOption Option(
        Guid connection,
        string connectionName,
        string model,
        string name,
        IReadOnlyList<string>? efforts = null,
        bool web = false,
        bool favorite = false) =>
        new(model, name, connection, connectionName, efforts, web, SampleKind, favorite);

    // Connections 1 to count, each with models sample-0001 to sample-<each>, named Sample model 0001 and so on.
    private static List<ConversationModelOption> Many(int connections, int each) =>
    [
        .. Enumerable.Range(1, connections).SelectMany(connection => Enumerable.Range(1, each).Select(number =>
            Option(Connection(connection), $"Sample connection {connection}", $"sample-{number:0000}", $"Sample model {number:0000}"))),
    ];

    private static ModelPickerInput Input(IReadOnlyList<ConversationModelOption> models, ModelPickerChoice? current = null) =>
        new(models, [], current ?? new(null, null, null, null));

    private static ModelPickerViewModel Offered(ModelPickerInput input)
    {
        var picker = new ModelPickerViewModel();
        picker.Offer(input);
        return picker;
    }

    // Everything in the list, in order, by walking to the end of the page as the view does.
    private static List<ModelPickerEntry> Walk(ModelPickerViewModel picker)
    {
        List<ModelPickerEntry> walked = [.. picker.Shown];
        while (picker.ReachedEnd())
        {
            var last = walked[^1].Key;
            var shown = picker.Shown;
            var at = -1;
            for (var index = 0; index < shown.Count; index++)
            {
                if (shown[index].Key == last)
                {
                    at = index;
                }
            }

            at.Should().BeGreaterThanOrEqualTo(0, "the page keeps the end it grew from");
            walked.AddRange(shown.Skip(at + 1));
        }

        return walked;
    }

    private static List<string> Names(ModelPickerViewModel picker, string query)
    {
        picker.Query = query;
        return [.. picker.Shown.Where(entry => entry.Kind is ModelPickerEntryKind.Model).Select(entry => entry.Label)];
    }

    // The entry a model has in its own connection's section.
    private static ModelPickerEntry Entry(ModelPickerViewModel picker, string model) =>
        picker.Shown.Single(entry => entry.Kind is ModelPickerEntryKind.Model && entry.Model == model && entry.Key.StartsWith("model:", StringComparison.Ordinal));

    private static void Highlight(ModelPickerViewModel picker, string model) => picker.Highlight(Entry(picker, model));

    private static string Checked(IReadOnlyList<ModelPickerOption> options) => options.Single(option => option.Checked).Value;

    #endregion
}
