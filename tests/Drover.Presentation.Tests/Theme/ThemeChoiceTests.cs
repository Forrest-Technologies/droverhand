namespace Drover.Presentation.Tests.Theme;

/// <summary>
/// The theme choice a device keeps: a theme, a mode and an accent, with the values older versions wrote.
/// </summary>
public sealed class ThemeChoiceTests
{
    #region Public Methods

    [Fact]
    public void Daybreak_is_the_first_look_and_an_existing_front_office_choice_survives_loading()
    {
        var settings = new MemorySettings();
        var model = new ThemeModel(settings, NullLogger<ThemeModel>.Instance);
        model.Load();

        model.Choice.Should().Be(new ThemeChoice("daybreak", ThemeMode.Dark));
        model.Theme.Dark.Colors["bg-0"].ToString().Should().Be("#0B1022");
        model.Theme.Light.Colors["bg-0"].ToString().Should().Be("#FFFFFF");
        Accents.For(model.Theme).Select(accent => accent.Id).Should().Equal("theme", "orange", "green");

        var saved = new ThemeChoice("front-office", ThemeMode.Black, "blue", "edge");
        settings.Values[ThemeModel.SettingName] = saved.ToStored();
        var later = new ThemeModel(settings, NullLogger<ThemeModel>.Instance);
        later.Load();

        later.Choice.Should().Be(saved);
        later.Theme.Should().BeSameAs(BuiltInThemes.Get("front-office")!.WithAccent("blue"));
    }

    [Theory]
    [InlineData("dark", ThemeMode.Dark)]
    [InlineData("light", ThemeMode.Light)]
    [InlineData("system", ThemeMode.System)]
    [InlineData("Light", ThemeMode.Light)]
    public void An_old_one_word_value_reads_as_the_default_theme_in_that_mode(string stored, ThemeMode mode) =>
        ThemeChoice.Parse(stored, NullLogger.Instance).Should().Be(new ThemeChoice("daybreak", mode));

    [Fact]
    public void An_object_written_before_a_theme_could_be_chosen_keeps_its_mode_and_takes_the_default_theme() =>
        ThemeChoice.Parse("""{"themeId":"night-yard","mode":"light"}""", NullLogger.Instance)
            .Should().Be(new ThemeChoice("daybreak", ThemeMode.Light));

    [Theory]
    [InlineData(" Light ", ThemeMode.Light)]
    [InlineData("BLACK", ThemeMode.Black)]
    public void A_mode_word_is_read_in_any_case_with_space_around_it(string stored, ThemeMode mode) =>
        ThemeChoice.Parse(stored, NullLogger.Instance).Mode.Should().Be(mode);

    [Fact]
    public void A_theme_is_a_choice_only_from_the_version_that_let_a_person_choose_one() =>
        ThemeChoice.Parse("""{"themeId":"night-yard","mode":"light","version":1}""", NullLogger.Instance)
            .Should().Be(new ThemeChoice("daybreak", ThemeMode.Light));

    [Fact]
    public void A_stored_choice_with_no_accent_or_an_empty_one_has_the_themes_own_color()
    {
        ThemeChoice.Parse("""{"themeId":"night-yard","mode":"dark","version":2}""", NullLogger.Instance)
            .Should().Be(new ThemeChoice("night-yard", ThemeMode.Dark, Accents.ThemeId));
        ThemeChoice.Parse("""{"themeId":"night-yard","mode":"dark","accent":"","version":2}""", NullLogger.Instance)
            .Accent.Should().Be(Accents.ThemeId);
    }

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    [InlineData("   ")]
    [InlineData("blue")]
    [InlineData("7")]
    [InlineData("{")]
    [InlineData("{}")]
    [InlineData("""{"themeId":"signal-room"}""")]
    [InlineData("""{"themeId":"","mode":"dark"}""")]
    [InlineData("""{"themeId":"signal-room","mode":"purple"}""")]
    [InlineData("[]")]
    [InlineData("2")]
    [InlineData("3")]
    [InlineData("light,black")]
    [InlineData("""{"themeId":"front-office","mode":"2","version":2}""")]
    [InlineData("""{"themeId":"front-office","mode":"dark,light","version":2}""")]
    [InlineData("""{"themeId":"front-office","mode":" light ","version":2}""")]
    [InlineData("""{"ThemeId":"front-office","Mode":"light","Version":2}""")]
    [InlineData("""{"mode":"light","version":2}""")]
    [InlineData("""{"themeId":"front-office","mode":"light","accent":5,"version":2}""")]
    [InlineData("""{"themeId":"front-office","mode":"light","liveness":["trail"],"version":2}""")]
    public void A_value_that_is_nothing_usable_is_the_default_and_never_an_error(string? stored) =>
        ThemeChoice.Parse(stored, NullLogger.Instance).Should().Be(ThemeChoice.Default);

    [Theory]
    [InlineData(ThemeMode.Dark)]
    [InlineData(ThemeMode.Light)]
    [InlineData(ThemeMode.System)]
    [InlineData(ThemeMode.Black)]
    public void A_choice_is_kept_and_read_back(ThemeMode mode)
    {
        var choice = new ThemeChoice("night-yard", mode, "green");

        ThemeChoice.Parse(choice.ToStored(), NullLogger.Instance).Should().Be(choice);
    }

    [Fact]
    public void A_liveness_is_kept_and_an_old_or_unknown_one_reads_as_the_default()
    {
        var choice = new ThemeChoice("night-yard", ThemeMode.Dark, "green", "edge");
        ThemeChoice.Parse(choice.ToStored(), NullLogger.Instance).Should().Be(choice);

        ThemeChoice.Parse("""{"themeId":"night-yard","mode":"dark","accent":"green","version":2}""", NullLogger.Instance)
            .Liveness.Should().Be(LivenessStyle.DefaultId);
        ThemeChoice.Parse("""{"themeId":"night-yard","mode":"dark","liveness":"circling","version":2}""", NullLogger.Instance)
            .Liveness.Should().Be(LivenessStyle.DefaultId);
    }

    [Fact]
    public void Every_liveness_offered_is_one_the_account_keeps_in_the_same_order() =>
        LivenessStyle.All.Select(style => style.Id).Should().Equal(AppearanceSetting.Livenesses);

    [Fact]
    public void A_choice_is_kept_as_a_theme_id_a_mode_an_accent_a_liveness_and_the_version_that_makes_the_theme_a_choice() =>
        new ThemeChoice("night-yard", ThemeMode.Black, "green").ToStored()
            .Should().Be("""{"themeId":"night-yard","mode":"black","accent":"green","liveness":"trail-ticker","version":2}""");

    [Fact]
    public void The_model_reads_an_old_value_and_keeps_the_next_choice_in_the_new_form()
    {
        var settings = new MemorySettings();
        settings.Values[ThemeModel.SettingName] = "light";
        var model = new ThemeModel(settings, NullLogger<ThemeModel>.Instance);

        model.Load();
        model.Choice.Should().Be(new ThemeChoice("daybreak", ThemeMode.Light));
        model.Theme.Id.Should().Be("daybreak");

        model.Choose(ThemeMode.System);
        settings.Values[ThemeModel.SettingName].Should()
            .Be("""{"themeId":"daybreak","mode":"system","accent":"theme","liveness":"trail-ticker","version":2}""");
    }

    [Fact]
    public void A_theme_the_app_does_not_have_draws_as_the_default_but_keeps_the_name_it_was_given()
    {
        var settings = new MemorySettings();
        settings.Values[ThemeModel.SettingName] = new ThemeChoice("no-such-theme", ThemeMode.Dark).ToStored();
        var model = new ThemeModel(settings, NullLogger<ThemeModel>.Instance);

        model.Load();

        model.Choice.ThemeId.Should().Be("no-such-theme");
        model.Theme.Id.Should().Be("daybreak");
    }

    [Fact]
    public void Choosing_a_theme_keeps_the_mode_and_returns_to_the_themes_own_color()
    {
        var model = new ThemeModel(new MemorySettings(), NullLogger<ThemeModel>.Instance);
        model.Choose(new ThemeChoice("front-office", ThemeMode.Black, "blue"));

        model.ChooseTheme("night-yard");

        model.Choice.Should().Be(new ThemeChoice("night-yard", ThemeMode.Black));
        model.IsBlack.Should().BeTrue();
        model.Theme.Should().BeSameAs(BuiltInThemes.NightYard);
    }

    [Fact]
    public void An_accent_the_theme_does_not_offer_draws_in_the_themes_own_color()
    {
        var model = new ThemeModel(new MemorySettings(), NullLogger<ThemeModel>.Instance);

        model.Choose(new ThemeChoice("daybreak", ThemeMode.Dark, "no-such-accent"));

        model.Theme.Should().BeSameAs(BuiltInThemes.Default);
    }

    #endregion
}
