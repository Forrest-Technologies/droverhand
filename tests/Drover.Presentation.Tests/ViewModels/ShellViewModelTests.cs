namespace Drover.Presentation.Tests.ViewModels;

/// <summary>The view models of the shell: the session gate, sign-in, the account menu, the theme, and the toasts.</summary>
public sealed class ShellViewModelTests : IDisposable
{
    #region Private Fields

    private readonly FakeServer server = new();

    private readonly Navigator navigator = new();

    private readonly MemorySettings settings = new();

    private readonly ToastService toasts = new(TimeProvider.System);

    private readonly SessionState session;

    private readonly ThemeModel theme;

    private readonly ServiceProvider services;

    #endregion

    #region Constructors

    public ShellViewModelTests()
    {
        session = new(server.CreateApi(), new ShareInbox());
        theme = new(settings, NullLogger<ThemeModel>.Instance);
        services = new ServiceCollection()
            .AddLogging()
            .AddSingleton(server.CreateApi())
            .AddSingleton(session)
            .AddSingleton(navigator)
            .AddSingleton(toasts)
            .AddSingleton(theme)
            .BuildServiceProvider();
    }

    #endregion

    #region Public Methods

    public void Dispose()
    {
        services.Dispose();
        server.Dispose();
    }

    [Fact]
    public async Task The_gate_lets_a_signed_in_person_through()
    {
        server.Answer("GET", "/api/session", Samples.Session());
        var gate = Make<SessionGateViewModel>();

        gate.State.Should().Be(GateState.Checking);
        await gate.Check();

        gate.State.Should().Be(GateState.SignedIn);
        navigator.Current.Should().Be(Addresses.Home);
    }

    [Fact]
    public async Task Loading_the_session_tells_live_services_who_is_signed_in()
    {
        server.Answer("GET", "/api/session", Samples.Session());
        var changes = 0;
        session.Changed += () => changes++;

        await session.Load(TestContext.Current.CancellationToken);

        changes.Should().Be(1);
        session.Space.Should().NotBeNull();
    }

    [Fact]
    public async Task The_gate_sends_a_person_with_no_session_to_sign_in()
    {
        server.Answer("GET", "/api/session", HttpStatusCode.Unauthorized);
        var gate = Make<SessionGateViewModel>();

        await gate.Check();

        navigator.Current.Should().Be(Addresses.SignIn);
        navigator.CanGoBack.Should().BeFalse("the screen that needed a session is not a place to go back to");
    }

    [Fact]
    public async Task The_gate_sends_the_first_person_on_a_new_server_to_setup()
    {
        server.Answer("GET", "/api/session", HttpStatusCode.Unauthorized);
        server.Answer("GET", "/api/setup", new SetupStatus(RequiresCode: false));
        var gate = Make<SessionGateViewModel>();

        await gate.Check();

        navigator.Current.Should().Be(Addresses.Setup);
    }

    [Fact]
    public async Task The_gate_says_so_when_the_server_does_not_answer_and_can_try_again()
    {
        server.Unreachable = true;
        var gate = Make<SessionGateViewModel>();

        await gate.Check();
        gate.State.Should().Be(GateState.Unreachable);

        server.Unreachable = false;
        server.Answer("GET", "/api/session", Samples.Session());
        await gate.CheckCommand.ExecuteAsync(null);

        gate.State.Should().Be(GateState.SignedIn);
    }

    [Fact]
    public async Task Signing_in_sends_the_trimmed_email_begins_the_session_and_goes_to_the_start()
    {
        server.Answer("POST", "/api/sign-in", Samples.Session());
        var signIn = Make<SignInViewModel>();
        signIn.Email = "  sample@example.test ";
        signIn.Password = "sample password";

        await signIn.Submit();

        server.Sent("POST", "/api/sign-in").Single().Should().Contain("\"sample@example.test\"");
        session.Current!.DisplayName.Should().Be("Sample person");
        navigator.Current.Should().Be(Addresses.Home);
        signIn.Problem.Should().BeNull();
        signIn.Busy.Should().BeFalse();
    }

    [Fact]
    public async Task A_refused_sign_in_says_what_the_server_said_and_stays()
    {
        server.Refuse("POST", "/api/sign-in", HttpStatusCode.Unauthorized, "That email and password do not match an account.");
        var signIn = Make<SignInViewModel>();

        await signIn.Submit();

        signIn.Problem.Should().Be("That email and password do not match an account.");
        session.Current.Should().BeNull();
        navigator.Current.Should().Be(Addresses.Home);
        signIn.SubmitLabel.Should().Be("Sign in");
    }

    [Fact]
    public async Task The_sign_in_button_says_it_is_working_while_the_server_is_asked()
    {
        var held = server.Hold("POST", "/api/sign-in");
        var signIn = Make<SignInViewModel>();

        var submit = signIn.Submit();
        signIn.Busy.Should().BeTrue();
        signIn.SubmitLabel.Should().Be("Signing in");

        held.SetResult();
        await submit;
        signIn.Busy.Should().BeFalse();
    }

    [Fact]
    public async Task Someone_already_signed_in_is_sent_on_from_the_sign_in_screen()
    {
        server.Answer("GET", "/api/session", Samples.Session());
        navigator.NavigateTo(Addresses.SignIn);

        await Make<SignInViewModel>().Load();

        navigator.Current.Should().Be(Addresses.Home);
    }

    [Fact]
    public async Task A_new_server_sends_the_sign_in_screen_to_setup()
    {
        server.Answer("GET", "/api/session", HttpStatusCode.Unauthorized);
        server.Answer("GET", "/api/setup", new SetupStatus(RequiresCode: true));

        await Make<SignInViewModel>().Load();

        navigator.Current.Should().Be(Addresses.Setup);
    }

    [Fact]
    public void The_account_menu_carries_the_persons_name_and_is_named_in_full_when_compact()
    {
        session.Begin(Samples.Session());
        using var menu = Make<AccountMenuViewModel>();

        menu.Label.Should().Be("Sample person");
        menu.AccessibleLabel.Should().BeNull();

        menu.Compact = true;
        menu.Label.Should().Be("Settings");
        menu.PersonName.Should().Be("Sample person");
        menu.AccessibleLabel.Should().Be("Settings for Sample person");
    }

    [Fact]
    public void Reopening_settings_shows_the_current_theme_name()
    {
        using var menu = Make<AccountMenuViewModel>();
        menu.ThemeName.Should().Be("Daybreak");
        theme.ChooseTheme("night-yard");
        menu.ThemeName.Should().Be("Night Yard");
    }

    [Fact]
    public void The_appearance_choices_mark_the_mode_in_use_in_words_and_changes_it()
    {
        using var choices = Make<AppearanceViewModel>();
        choices.Themes.Single(option => option.InUse).AccessibleName.Should().Be("Dark, in use");

        var changes = 0;
        choices.PropertyChanged += (_, change) => changes += change.PropertyName == nameof(AppearanceViewModel.Themes) ? 1 : 0;
        choices.ChooseTheme(ThemeMode.Light);

        theme.Choice.Should().Be(new ThemeChoice("daybreak", ThemeMode.Light));
        choices.Themes.Single(option => option.InUse).Name.Should().Be("Light");
        choices.Themes.Select(option => option.Name).Should()
            .Equal("Dark", "Light", "Black", "Match this device");
        changes.Should().Be(1);
        ThemeChoice.Parse(settings.Values[ThemeModel.SettingName], NullLogger.Instance)
            .Should().Be(new ThemeChoice("daybreak", ThemeMode.Light));
    }

    [Fact]
    public void The_appearance_choices_list_the_themes_and_the_accents_of_the_one_in_use_and_changes_them()
    {
        using var choices = Make<AppearanceViewModel>();
        choices.Looks.Select(look => look.Id).Should().Equal(ThemeIds.Reserved);
        choices.Preview("green-screen", ColorMode.Light).Colors.Should()
            .Equal(BuiltInThemes.Get("green-screen")!.Light.Colors);
        choices.Looks.Single(look => look.InUse).AccessibleName.Should().StartWith("Daybreak, in use. ");
        choices.ChooseLook("front-office");
        choices.Looks.Single(look => look.InUse).AccessibleName.Should().StartWith("Front Office, in use. ");
        choices.AccentChoices.Select(accent => accent.Id).Should().Equal("theme", "green", "blue");
        choices.AccentChoices.Single(accent => accent.InUse).AccessibleName.Should().Be("Theme color, in use");

        choices.ChooseAccent("blue");
        choices.AccentChoices.Single(accent => accent.InUse).Name.Should().Be("Blue");
        choices.Preview("front-office", ColorMode.Dark).Colors["ember"].Should().Be(theme.Theme.Dark.Colors["ember"]);
        theme.Theme.Dark.Colors["ember"].Should().Be(choices.AccentChoices.Single(accent => accent.InUse).Dark);

        choices.ChooseLook("night-yard");
        theme.Choice.Should().Be(new ThemeChoice("night-yard", ThemeMode.Dark));
        choices.Looks.Single(look => look.InUse).Name.Should().Be("Night Yard");
        choices.AccentChoices.Single(accent => accent.InUse).Id.Should().Be("theme");
    }

    [Fact]
    public void The_account_menu_opens_the_appearance_choices_and_they_stay_open_through_each_choice_until_closed()
    {
        using var menu = Make<AccountMenuViewModel>();
        using var choices = Make<AppearanceViewModel>();
        var told = 0;
        choices.PropertyChanged += (_, change) => told += change.PropertyName == nameof(AppearanceViewModel.Open) ? 1 : 0;
        choices.Open.Should().BeFalse();

        menu.OpenAppearance();
        choices.Open.Should().BeTrue();
        told.Should().Be(1);

        choices.ChooseLook("night-yard");
        choices.Open.Should().BeTrue();
        choices.ChooseLook("front-office");
        choices.ChooseAccent("blue");
        choices.Open.Should().BeTrue();
        choices.ChooseTheme(ThemeMode.Black);
        choices.Open.Should().BeTrue();
        theme.Choice.Should().Be(new ThemeChoice("front-office", ThemeMode.Black, "blue"));
        told.Should().Be(1);

        choices.Close();
        choices.Open.Should().BeFalse();
        theme.AppearanceOpen.Should().BeFalse();
        told.Should().Be(2);
    }

    [Fact]
    public void A_choice_makes_the_screen_again_at_once_when_the_screen_holds_no_work()
    {
        using var choices = Make<AppearanceViewModel>();

        choices.MakesScreenAgain(somethingTyped: false).Should().BeTrue();

        choices.ShapesWait.Should().BeFalse();
        choices.WaitingNote.Should().BeNull();
    }

    [Theory]
    [InlineData(true, false)]
    [InlineData(false, true)]
    public void A_choice_leaves_a_screen_that_holds_work_as_it_is_and_says_so_until_a_screen_is_made(bool typed, bool held)
    {
        navigator.HoldsWork = () => held;
        using var choices = Make<AppearanceViewModel>();
        List<string?> told = [];
        choices.PropertyChanged += (_, change) => told.Add(change.PropertyName);

        choices.MakesScreenAgain(typed).Should().BeFalse();

        choices.WaitingNote.Should().Be("Shapes and sizes change when you leave this screen, so your unsaved work is kept.");
        told.Should().Contain(nameof(AppearanceViewModel.WaitingNote));

        choices.ScreenMade();
        choices.WaitingNote.Should().BeNull();
        navigator.HoldsWork = null;
    }

    [Fact]
    public void A_later_choice_makes_the_screen_again_once_its_work_is_saved_or_gone()
    {
        var held = true;
        navigator.HoldsWork = () => held;
        using var choices = Make<AppearanceViewModel>();
        choices.MakesScreenAgain(somethingTyped: false).Should().BeFalse();

        held = false;

        choices.MakesScreenAgain(somethingTyped: false).Should().BeTrue();
        choices.WaitingNote.Should().BeNull();
        navigator.HoldsWork = null;
    }

    [Fact]
    public void Opening_the_appearance_choices_is_not_told_as_a_change_to_the_options()
    {
        using var menu = Make<AccountMenuViewModel>();
        using var choices = Make<AppearanceViewModel>();
        List<string?> told = [];
        choices.PropertyChanged += (_, change) => told.Add(change.PropertyName);

        menu.OpenAppearance();

        told.Should().Equal(nameof(AppearanceViewModel.Open));
    }

    [Theory]
    [InlineData("owner", true)]
    [InlineData("admin", true)]
    [InlineData("member", false)]
    public void Only_the_people_who_run_the_space_are_shown_status(string role, bool shown)
    {
        session.Begin(Samples.Session(role));
        using var menu = Make<AccountMenuViewModel>();

        menu.ShowsStatus.Should().Be(shown);
    }

    [Fact]
    public async Task Signing_out_ends_the_session_and_goes_to_sign_in()
    {
        session.Begin(Samples.Session());
        server.Answer("POST", "/api/sign-out", HttpStatusCode.NoContent);
        using var menu = Make<AccountMenuViewModel>();

        await menu.SignOut();

        session.Current.Should().BeNull();
        navigator.Current.Should().Be(Addresses.SignIn);
    }

    [Fact]
    public async Task A_sign_out_the_server_did_not_take_says_the_person_is_still_signed_in()
    {
        session.Begin(Samples.Session());
        server.Unreachable = true;
        using var menu = Make<AccountMenuViewModel>();

        await menu.SignOut();

        session.Current.Should().NotBeNull();
        toasts.Toasts.Single().Kind.Should().Be(ToastKind.Error);
        toasts.Toasts.Single().Message.Should().Be("You are still signed in. DroverHand could not reach its server. Check that the server is running.");
    }

    [Fact]
    public async Task Signing_out_turns_this_devices_notifications_off_first()
    {
        session.Begin(Samples.Session());
        server.Answer("POST", "/api/sign-out", HttpStatusCode.NoContent);
        server.Answer("POST", "/api/push/device/off", HttpStatusCode.NoContent);
        var push = new SubscribedDevice("https://push.example.test/sample");
        using var menu = ActivatorUtilities.CreateInstance<AccountMenuViewModel>(services, push);

        await menu.SignOut();

        server.Requests.Select(request => request.Path).Should().ContainInOrder("/api/push/device/off", "/api/sign-out");
    }

    [Fact]
    public void The_theme_is_dark_until_a_person_chooses_and_the_choice_is_kept_under_the_web_clients_name()
    {
        theme.Load();
        theme.Choice.Should().Be(new ThemeChoice("daybreak", ThemeMode.Dark));

        theme.Choose(ThemeMode.System);
        settings.Values.Should().ContainKey("drover.theme");

        var later = new ThemeModel(settings, NullLogger<ThemeModel>.Instance);
        later.Load();
        later.Choice.Should().Be(new ThemeChoice("daybreak", ThemeMode.System));
    }

    [Fact]
    public void A_device_that_refuses_storage_is_dark_and_still_takes_a_choice_for_the_visit()
    {
        settings.Refuses = true;

        theme.Load();
        theme.Choice.Should().Be(ThemeChoice.Default);

        theme.Choose(ThemeMode.Light);
        theme.Choice.Mode.Should().Be(ThemeMode.Light);
    }

    [Fact]
    public void The_toast_host_keeps_errors_apart_from_the_quiet_ones_and_names_the_kind_in_a_word()
    {
        using var host = new ToastHostViewModel(toasts);
        var changes = 0;
        host.Changed += () => changes++;

        toasts.Show("Sample: saved.", ToastKind.Success);
        toasts.Show("Sample: check the address.", ToastKind.Error);

        host.Quiet.Should().ContainSingle().Which.Message.Should().Be("Sample: saved.");
        host.Errors.Should().ContainSingle().Which.Message.Should().Be("Sample: check the address.");
        changes.Should().Be(2);
        ToastHostViewModel.KindWord(ToastKind.Error).Should().Be("Error");
        ToastHostViewModel.KindWord(ToastKind.Warning).Should().Be("Warning");
        ToastHostViewModel.KindWord(ToastKind.Info).Should().BeNull();
    }

    [Fact]
    public async Task A_toasts_action_runs_once_and_the_toast_leaves_first()
    {
        using var host = new ToastHostViewModel(toasts);
        var runs = 0;
        toasts.Show("Sample: bot removed.", ToastKind.Warning, new("Undo", () =>
        {
            runs++;
            host.Quiet.Should().BeEmpty("the toast is dismissed before its action runs, so it cannot be chosen twice");
            return Task.CompletedTask;
        }));

        await host.Act(host.Quiet.Single());

        runs.Should().Be(1);
    }

    #endregion

    #region Private Methods

    private T Make<T>() => ActivatorUtilities.CreateInstance<T>(services);

    /// <summary>A device that is subscribed for notifications at one address.</summary>
    private sealed class SubscribedDevice(string endpoint) : IPushRegistration
    {
        public Task<DevicePushCheck> Check(CancellationToken cancellationToken = default) =>
            Task.FromResult(new DevicePushCheck(DevicePushSupport.Available, endpoint));

        public Task<PushDeviceRequest?> Subscribe(string publicKey, CancellationToken cancellationToken = default) =>
            Task.FromResult<PushDeviceRequest?>(null);

        public Task<string?> Unsubscribe(CancellationToken cancellationToken = default) => Task.FromResult<string?>(endpoint);
    }

    #endregion
}
