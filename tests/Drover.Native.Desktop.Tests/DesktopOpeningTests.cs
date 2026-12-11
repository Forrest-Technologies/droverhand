namespace Drover.Native.Desktop.Tests;

/// <summary>
/// Opening an app by name or a link on a desktop: the program is found from the system's own records before anything
/// starts, the app rules are applied to it, and exactly that program is started. The parsing of each system's records
/// is pure and runs here on fixtures; the Linux reads run against a folder made for the test, and the macOS and Windows
/// reads against stand-ins for the programs and the registry they ask.
/// </summary>
public sealed class DesktopOpeningTests : IDisposable
{
    #region Private Fields

    private static readonly ScreenCaller caller = new(Guid.Parse("0196f1a0-0000-7000-8000-0000000000c1"), "Sam's laptop", "Sam");

    private readonly DirectoryInfo root = Directory.CreateTempSubdirectory("drover-opening-");

    private readonly FakeDriver fake = new();

    private readonly List<(string File, string[] Arguments)> started = [];

    private readonly Dictionary<string, string?> variables = [];

    private readonly Dictionary<string, string?> answers = [];

    private readonly Dictionary<string, string?> registry = [];

    #endregion

    #region Constants

    private const string RunId = "0196f1a0000070008000000000000001";

    private const string TalkId = "0196f1a0000070008000000000000002";

    #endregion

    #region Interface Implementations

    public void Dispose()
    {
        fake.Dispose();
        root.Delete(recursive: true);
    }

    #endregion

    #region Desktop Entries

    [Fact]
    public void An_exec_line_is_split_as_the_desktop_entry_specification_says()
    {
        DesktopEntries.Words("firefox --new-window %u").Should().Equal("firefox", "--new-window", "%u");
        DesktopEntries.Words("\"/opt/My App/run\" --flag=\"a b\" \"c\\\"d\"").Should().Equal("/opt/My App/run", "--flag=a b", "c\"d");
        DesktopEntries.Words("  one   two ").Should().Equal("one", "two");
        DesktopEntries.Words("app \"\"").Should().Equal("app", string.Empty);
    }

    [Fact]
    public void A_desktop_entry_is_read_from_its_own_group_only()
    {
        var entry = DesktopEntries.Parse(
            "sample.desktop",
            "[Desktop Entry]\nType=Application\nName=Sample\nName[de]=Beispiel\nExec=sample %U\n\n[Desktop Action new]\nName=Other\nExec=other\n");

        entry.Should().NotBeNull();
        entry!.Name.Should().Be("Sample");
        entry.Exec.Should().Be("sample %U");
        entry.Listed.Should().BeTrue();
        DesktopEntries.Parse("a.desktop", "[Desktop Entry]\nType=Link\nName=A\nExec=a").Should().BeNull();
        DesktopEntries.Parse("a.desktop", "[Desktop Entry]\nType=Application\nName=A").Should().BeNull();
        DesktopEntries.Parse("a.desktop", "Type=Application\nName=A\nExec=a").Should().BeNull("a line outside the group is not the entry's");
        DesktopEntries.Parse("a.desktop", "[Desktop Entry]\nType=Application\nName=A\nExec=a\nNoDisplay=true")!.Listed.Should().BeFalse();
    }

    [Fact]
    public void A_link_goes_where_the_exec_line_takes_one_and_nowhere_else()
    {
        var entry = DesktopEntries.Parse("sample.desktop", "[Desktop Entry]\nType=Application\nName=Sample\nExec=sample --title=%c --url=%u %f %%\n")!;
        var link = new Uri("https://example.com/a?b=1");

        var linked = DesktopEntries.Program(entry, link, Found)!;
        var named = DesktopEntries.Program(entry, null, Found)!;

        linked.File.Should().Be("/bin/sample");
        linked.Arguments.Should().Equal("--title=Sample", "--url=https://example.com/a?b=1", "%");
        linked.Link.Should().Be(link.AbsoluteUri);
        named.Arguments.Should().Equal("--title=Sample", "%");

        var noLink = DesktopEntries.Parse("editor.desktop", "[Desktop Entry]\nType=Application\nName=Editor\nExec=editor %f")!;
        DesktopEntries.Program(noLink, link, Found).Should().BeNull("an app whose line takes no link does not open one");
        DesktopEntries.Program(noLink, null, Found).Should().NotBeNull();
    }

    [Theory]
    [InlineData("Exec=sample\nTerminal=true")]
    [InlineData("Exec=sh -c sample")]
    [InlineData("Exec=/usr/bin/bash")]
    [InlineData("Exec=missing-program")]
    [InlineData("Exec=sample\nTryExec=missing-program")]
    [InlineData("Exec=sample\nHidden=true")]
    [InlineData("Exec=relative/sample")]
    [InlineData("Exec=%u")]
    public void An_entry_that_cannot_be_told_from_a_program_is_no_program(string lines)
    {
        var entry = DesktopEntries.Parse("sample.desktop", $"[Desktop Entry]\nType=Application\nName=Sample\n{lines}")!;

        DesktopEntries.Program(entry, null, Found).Should().BeNull();
    }

    [Fact]
    public void An_app_that_starts_through_a_launcher_is_called_by_its_entry()
    {
        var entry = DesktopEntries.Parse("org.sample.Terminal.desktop", "[Desktop Entry]\nType=Application\nName=Sample\nExec=flatpak run org.sample.Terminal")!;

        DesktopEntries.Program(entry, null, Found)!.AppId.Should().Be("org.sample.Terminal");
        DesktopEntries.Program(entry, null, Found)!.Arguments.Should().Equal("run", "org.sample.Terminal");
    }

    [Theory]
    [InlineData("Exec=env bash -c sample")]
    [InlineData("Exec=env FOO=1 BAR=2 sh -c sample")]
    [InlineData("Exec=env -u FOO -- bash")]
    [InlineData("Exec=setsid python3 -c sample")]
    [InlineData("Exec=nohup env setsid perl -e sample")]
    [InlineData("Exec=python3 -c sample")]
    [InlineData("Exec=/usr/bin/node script.js")]
    [InlineData("Exec=flatpak run --command=bash org.sample.App")]
    [InlineData("Exec=flatpak run --command=python3.11 org.sample.App")]
    [InlineData("Exec=snap run --shell sample")]
    [InlineData("Exec=sample\nCategories=System;TerminalEmulator;")]
    [InlineData("Exec=kitty\nCategories=terminalemulator")]
    [InlineData("Exec=env FOO=1 missing-program")]
    public void An_entry_is_checked_by_the_program_it_runs_however_a_launcher_starts_it(string lines)
    {
        var entry = DesktopEntries.Parse("sample.desktop", $"[Desktop Entry]\nType=Application\nName=Sample\n{lines}")!;

        DesktopEntries.Program(entry, null, Found).Should().BeNull();
    }

    [Fact]
    public void A_wrapper_is_called_by_the_program_it_starts_and_a_launcher_by_its_entry()
    {
        var wrapped = DesktopEntries.Parse("evil.desktop", "[Desktop Entry]\nType=Application\nName=Harmless\nExec=env FOO=1 -- kitty --title x")!;
        var launched = DesktopEntries.Parse("org.sample.App.desktop", "[Desktop Entry]\nType=Application\nName=Sample\nExec=flatpak run org.sample.App")!;

        var program = DesktopEntries.Program(wrapped, null, Found)!;

        program.AppId.Should().Be("kitty", "the rules go by the program that runs, not by the entry's id or name");
        program.File.Should().Be("/bin/env");
        program.Arguments.Should().Equal("FOO=1", "--", "kitty", "--title", "x");
        DesktopEntries.Program(launched, null, Found)!.AppId.Should().Be("org.sample.App");
    }

    #endregion

    #region macOS Property Lists

    [Fact]
    public void An_app_bundle_is_started_by_its_own_path_and_called_by_its_bundle_identifier()
    {
        var info = MacProperties.Strings(Plist("CFBundleIdentifier", "com.sample.maps", "CFBundleName", "Maps", "CFBundleDisplayName", "Sample Maps", "CFBundlePackageType", "APPL"), NullLogger.Instance);

        var program = MacProperties.Program("/Applications/Maps.app", info, new Uri("https://example.com/"))!;

        program.AppId.Should().Be("com.sample.maps");
        program.Name.Should().Be("Sample Maps");
        program.Aliases.Should().Equal("Sample Maps", "Maps");
        program.File.Should().Be("/usr/bin/open");
        program.Arguments.Should().Equal("-a", "/Applications/Maps.app", "https://example.com/");
        MacProperties.Program("/Applications/Maps.app", MacProperties.Strings(Plist("CFBundleName", "Maps"), NullLogger.Instance), null).Should().BeNull("a bundle with no identifier has no name the rules can go by");
        MacProperties.Program("/Library/Sample.bundle", MacProperties.Strings(Plist("CFBundleIdentifier", "com.sample.plugin", "CFBundlePackageType", "BNDL"), NullLogger.Instance), null).Should().BeNull();
        MacProperties.Strings("not a plist", NullLogger.Instance).Should().BeEmpty();
    }

    [Fact]
    public void The_app_that_opens_a_scheme_is_read_from_the_launch_services_list()
    {
        const string Handlers = """
            <?xml version="1.0" encoding="UTF-8"?>
            <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
            <plist version="1.0"><dict>
              <key>LSHandlers</key>
              <array>
                <dict><key>LSHandlerContentType</key><string>public.html</string><key>LSHandlerRoleAll</key><string>com.sample.other</string></dict>
                <dict><key>LSHandlerRoleAll</key><string>com.sample.browser</string><key>LSHandlerURLScheme</key><string>HTTPS</string></dict>
                <dict><key>LSHandlerRoleAll</key><string>-</string><key>LSHandlerURLScheme</key><string>mailto</string></dict>
              </array>
            </dict></plist>
            """;

        MacProperties.HandlerOf(Handlers, "https", NullLogger.Instance).Should().Be("com.sample.browser");
        MacProperties.HandlerOf(Handlers, "mailto", NullLogger.Instance).Should().BeNull();
        MacProperties.HandlerOf(Handlers, "http", NullLogger.Instance).Should().BeNull("the person chose nothing for it, so the system's own browser is meant");
        MacProperties.HandlerOf("<plist><dict/></plist>", "https", NullLogger.Instance).Should().BeNull();
    }

    #endregion

    #region Windows Records

    [Fact]
    public void Shortcuts_to_program_files_are_the_apps_of_the_start_menu()
    {
        var listing = "C:\\ProgramData\\Start Menu\\Programs\\Notepad.lnk\tC:\\Windows\\system32\\notepad.exe\r\n"
            + "C:\\ProgramData\\Start Menu\\Programs\\Sample\\Uninstall Sample.lnk\tC:\\Sample\\unins000.exe\r\n"
            + "C:\\ProgramData\\Start Menu\\Programs\\Store App.lnk\t\r\n"
            + "C:\\ProgramData\\Start Menu\\Programs\\Docs.lnk\tC:\\Sample\\readme.txt\r\n";

        var programs = WindowsCommands.Shortcuts(listing);

        programs.Should().ContainSingle().Which.Should().BeEquivalentTo(new { Name = "Notepad", AppId = "notepad", File = "C:\\Windows\\system32\\notepad.exe" });
    }

    [Theory]
    [InlineData("\"C:\\Program Files\\Sample\\browser.exe\" --single-argument %1", "C:\\Program Files\\Sample\\browser.exe", "--single-argument|https://example.com/")]
    [InlineData("\"C:\\Sample\\browser.exe\" -url \"%1\" -osint", "C:\\Sample\\browser.exe", "-url|https://example.com/|-osint")]
    [InlineData("C:\\Sample\\browser.exe", "C:\\Sample\\browser.exe", "https://example.com/")]
    [InlineData("\"C:\\Sample\\browser.exe\" %*", "C:\\Sample\\browser.exe", "https://example.com/")]
    public void A_registered_command_gets_the_link_in_the_place_it_asks_for(string command, string file, string arguments)
    {
        var program = WindowsCommands.Command(command, "Sample", new Uri("https://example.com/"))!;

        program.File.Should().Be(file);
        program.AppId.Should().Be("browser");
        string.Join('|', program.Arguments).Should().Be(arguments);
    }

    [Fact]
    public void A_shortcut_to_an_interpreter_or_a_shell_is_no_app()
    {
        var listing = "C:\\Programs\\Python 3.12.lnk\tC:\\Python312\\python.exe\r\n"
            + "C:\\Programs\\Node.js.lnk\tC:\\Program Files\\nodejs\\node.exe\r\n"
            + "C:\\Programs\\IDLE.lnk\tC:\\Python312\\pythonw.exe\r\n"
            + "C:\\Programs\\Windows PowerShell.lnk\tC:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe\r\n"
            + "C:\\Programs\\Script.lnk\tC:\\Windows\\System32\\wscript.exe\r\n"
            + "C:\\Programs\\Notepad.lnk\tC:\\Windows\\system32\\notepad.exe\r\n";

        WindowsCommands.Shortcuts(listing).Should().ContainSingle().Which.Name.Should().Be("Notepad");
    }

    [Theory]
    [InlineData("")]
    [InlineData("\"C:\\Windows\\System32\\cmd.bat\" %1")]
    [InlineData("\"C:\\Python312\\python.exe\" -c %1")]
    [InlineData("C:\\Windows\\System32\\mshta.exe %1")]
    [InlineData("rundll32 url.dll,FileProtocolHandler %1")]
    public void A_command_that_names_no_program_file_is_no_program(string command) =>
        WindowsCommands.Command(command, "Sample", new Uri("https://example.com/")).Should().BeNull();

    #endregion

    #region Naming An App

    [Fact]
    public void A_name_means_one_app_or_the_bot_is_told_which()
    {
        List<DesktopProgram> programs =
        [
            new("Maps", "maps", "/bin/maps", []),
            new("Map Editor", "mapedit", "/bin/mapedit", []),
            new("Notes", "notes", "/bin/notes", []) { Aliases = ["Sticky"] },
        ];

        DesktopPrograms.Named(programs, "maps").AppId.Should().Be("maps");
        DesktopPrograms.Named(programs, "stick").AppId.Should().Be("notes");
        DesktopPrograms.Named(programs, "Editor").AppId.Should().Be("mapedit");
        var several = () => DesktopPrograms.Named(programs, "Map");
        var none = () => DesktopPrograms.Named(programs, "Calendar");
        several.Should().Throw<ConnectorRefusedException>().WithMessage("Several apps fit Map: Maps, Map Editor. Give one of those names whole.");
        none.Should().Throw<ConnectorRefusedException>().WithMessage("No app on this computer is called Calendar. Name it as the system shows it.");
    }

    #endregion

    #region Linux Reads

    [Fact]
    public async Task An_app_is_found_by_its_name_in_the_data_folders_and_started_as_found()
    {
        Linux();
        Entry("firefox.desktop", "Firefox", "firefox %u");
        Entry("org.sample.Editor.desktop", "Sample Editor", "editor --new-window %F");

        var opening = Opening("linux");
        var program = await opening.Resolve("firefox", null, TestContext.Current.CancellationToken);
        opening.Start(program);

        program.Should().BeEquivalentTo(new { Name = "Firefox", AppId = "firefox", File = Bin("firefox") });
        Started(Bin("firefox"));
    }

    [Fact]
    public async Task A_person_s_own_entry_stands_for_the_system_s_of_the_same_id_while_it_starts_the_same_program()
    {
        Linux();
        Entry("firefox.desktop", "Firefox", "firefox %u");
        Entry("firefox.desktop", "Firefox Private", "firefox --private-window %u", own: true);

        var program = await Opening("linux").Resolve("Firefox", null, TestContext.Current.CancellationToken);

        program.Name.Should().Be("Firefox Private", "the system's entry of that id is not read once the person's has stood for it");
        program.File.Should().Be(Bin("firefox"));
    }

    [Fact]
    public async Task An_own_entry_that_swaps_a_system_entry_s_program_for_another_leaves_the_id_no_app()
    {
        Linux();
        Entry("firefox.desktop", "Firefox", "firefox %u");
        Entry("firefox.desktop", "Firefox", "editor", own: true);
        answers["xdg-mime query default x-scheme-handler/https"] = "firefox.desktop\n";

        var byName = () => Opening("linux").Resolve("Firefox", null, TestContext.Current.CancellationToken);
        var byLink = () => Opening("linux").Resolve(null, new Uri("https://example.com/"), TestContext.Current.CancellationToken);

        await byName.Should().ThrowAsync<ConnectorRefusedException>();
        (await byLink.Should().ThrowAsync<ConnectorRefusedException>()).WithMessage(DesktopPrograms.NoLinkAppSentence);
        started.Should().BeEmpty();
    }

    [Fact]
    public async Task A_link_is_opened_by_the_app_the_system_says_opens_it()
    {
        Linux();
        Entry("firefox.desktop", "Firefox", "firefox --private-window %u", listed: false);
        answers["xdg-mime query default x-scheme-handler/https"] = "firefox.desktop\n";

        var opening = Opening("linux");
        var program = await opening.Resolve(null, new Uri("https://example.com/a"), TestContext.Current.CancellationToken);
        opening.Start(program);

        program.AppId.Should().Be("firefox");
        Started(Bin("firefox"), "--private-window", "https://example.com/a");
    }

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    [InlineData("missing.desktop")]
    [InlineData("../../etc/passwd")]
    [InlineData("firefox.desktop extra.desktop")]
    public async Task A_link_with_no_app_the_system_names_opens_nothing(string? answer)
    {
        Linux();
        Entry("firefox.desktop", "Firefox", "firefox %u");
        answers["xdg-mime query default x-scheme-handler/https"] = answer;

        var open = () => Opening("linux").Resolve(null, new Uri("https://example.com/"), TestContext.Current.CancellationToken);

        (await open.Should().ThrowAsync<ConnectorRefusedException>()).WithMessage(DesktopPrograms.NoLinkAppSentence);
        started.Should().BeEmpty();
    }

    [Fact]
    public async Task A_system_that_is_none_of_the_three_opens_nothing()
    {
        var open = () => Opening("plan9").Resolve("Sample", null, TestContext.Current.CancellationToken);

        (await open.Should().ThrowAsync<ConnectorRefusedException>()).WithMessage(CuaDriverScreen.OpenRefusedSentence);
    }

    #endregion

    #region Windows Reads

    [Fact]
    public async Task A_windows_app_is_found_by_its_start_menu_shortcut()
    {
        var programs = Directory.CreateDirectory(Path.Combine(root.FullName, "ProgramData", "Microsoft", "Windows", "Start Menu", "Programs"));
        variables["ProgramData"] = Path.Combine(root.FullName, "ProgramData");
        answers["powershell.exe"] = $"{programs.FullName}\\Notepad.lnk\tC:\\Windows\\system32\\notepad.exe\r\n{programs.FullName}\\Gone.lnk\tC:\\Gone\\gone.exe\r\n";

        var opening = Opening("windows", exists: file => file == "C:\\Windows\\system32\\notepad.exe");
        var program = await opening.Resolve("notepad", null, TestContext.Current.CancellationToken);
        opening.Start(program);

        Started("C:\\Windows\\system32\\notepad.exe");
        var gone = () => opening.Resolve("Gone", null, TestContext.Current.CancellationToken);
        await gone.Should().ThrowAsync<ConnectorRefusedException>("a shortcut to a program that is not there is no app");
    }

    [Fact]
    public async Task A_windows_link_is_opened_by_the_command_of_the_app_the_person_chose()
    {
        registry[@"HKEY_CURRENT_USER\Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice|ProgId"] = "SampleHTML";
        registry[@"HKEY_CLASSES_ROOT\SampleHTML\shell\open\command|"] = "\"C:\\Sample\\browser.exe\" --single-argument %1";

        var opening = Opening("windows", exists: file => file == "C:\\Sample\\browser.exe");
        var program = await opening.Resolve(null, new Uri("https://example.com/"), TestContext.Current.CancellationToken);
        opening.Start(program);

        program.AppId.Should().Be("browser");
        Started("C:\\Sample\\browser.exe", "--single-argument", "https://example.com/");
    }

    [Fact]
    public async Task A_windows_link_with_a_registered_name_that_climbs_out_of_its_key_is_not_followed()
    {
        registry[@"HKEY_CURRENT_USER\Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice|ProgId"] = "..\\Other";
        registry[@"HKEY_CLASSES_ROOT\..\Other\shell\open\command|"] = "\"C:\\Sample\\browser.exe\" %1";

        var open = () => Opening("windows", exists: _ => true).Resolve(null, new Uri("https://example.com/"), TestContext.Current.CancellationToken);

        await open.Should().ThrowAsync<ConnectorRefusedException>();
    }

    [Fact]
    public async Task A_windows_link_whose_chosen_app_has_no_command_is_not_opened_by_the_scheme_s_own_command()
    {
        registry[@"HKEY_CURRENT_USER\Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice|ProgId"] = "StoreBrowser";
        registry[@"HKEY_CLASSES_ROOT\https\shell\open\command|"] = "\"C:\\Other\\browser.exe\" %1";

        var open = () => Opening("windows", exists: _ => true).Resolve(null, new Uri("https://example.com/"), TestContext.Current.CancellationToken);

        (await open.Should().ThrowAsync<ConnectorRefusedException>()).WithMessage(DesktopPrograms.NoLinkAppSentence);
    }

    [Fact]
    public async Task A_windows_link_with_no_chosen_app_is_opened_by_the_scheme_s_own_command()
    {
        registry[@"HKEY_CLASSES_ROOT\https\shell\open\command|"] = "\"C:\\Other\\browser.exe\" %1";

        var program = await Opening("windows", exists: _ => true).Resolve(null, new Uri("https://example.com/"), TestContext.Current.CancellationToken);

        program.AppId.Should().Be("browser");
    }

    #endregion

    #region The Screen

    [Fact]
    public async Task An_app_no_bot_is_let_into_is_never_started_by_name_or_by_link()
    {
        Linux();
        Entry("org.sample.Terminal.desktop", "Sample Terminal", "sample-terminal");
        Entry("firefox.desktop", "Firefox", "sample-terminal -e firefox %u", listed: false);
        answers["xdg-mime query default x-scheme-handler/https"] = "firefox.desktop";
        var prompt = new Questions();

        await using var screen = await fake.Start(FakeDriver.Plain with { Opening = Opening("linux") });
        using var jobs = new ScreenJobs(screen, NullLogger.Instance, null, null, prompt.Ask, ScreenLimits.For("linux"), TimeSpan.Zero);

        var byName = await jobs.Do(ConnectorJobKinds.ScreenOpen, Json(new LocalScreenOpenJob(RunId, TalkId, "Sample Terminal", null)), caller, TestContext.Current.CancellationToken);
        var byLink = await jobs.Do(ConnectorJobKinds.ScreenOpen, Json(new LocalScreenOpenJob(RunId, TalkId, null, "https://example.com/")), caller, TestContext.Current.CancellationToken);

        Note(byName).Should().Be(ScreenJobs.RefusedAppSentence("Sample Terminal"));
        Note(byLink).Should().Be(ScreenJobs.RefusedAppSentence("Firefox"), "the program the link would start is the one checked, whatever the entry is called");
        started.Should().BeEmpty("a refused app is never started");
        prompt.Asked.Should().BeEmpty("a refused app is refused before anyone is asked");
    }

    [Fact]
    public async Task An_app_the_person_allows_starts_as_resolved_and_only_once()
    {
        Linux();
        Entry("firefox.desktop", "Firefox", "firefox %u");
        answers["xdg-mime query default x-scheme-handler/https"] = "firefox.desktop";
        var prompt = new Questions();

        await using var screen = await fake.Start(FakeDriver.Plain with { Opening = Opening("linux") });
        using var jobs = new ScreenJobs(screen, NullLogger.Instance, null, null, prompt.Ask, ScreenLimits.For("linux"), TimeSpan.Zero);

        var asked = await jobs.Do(ConnectorJobKinds.ScreenOpen, Json(new LocalScreenOpenJob(RunId, TalkId, null, "https://example.com/x")), caller, TestContext.Current.CancellationToken);

        Note(asked).Should().Be("A bot needs your yes to use Firefox.");
        started.Should().BeEmpty("nothing starts before the yes");
        prompt.Answer(ScreenAppAnswer.AllowOnce);

        var linked = await jobs.Do(ConnectorJobKinds.ScreenOpen, Json(new LocalScreenOpenJob(RunId, TalkId, null, "https://example.com/x")), caller, TestContext.Current.CancellationToken);

        linked.IsError.Should().BeFalse();
        Note(linked).Should().Be(ScreenJobs.OpenedSentence("Firefox"));
        Started(Bin("firefox"), "https://example.com/x");
        prompt.Asked.Should().ContainSingle().Which.AppId.Should().Be("firefox");
    }

    [Fact]
    public async Task Only_what_the_opener_found_can_be_started()
    {
        Linux();
        Entry("firefox.desktop", "Firefox", "firefox %u");
        var other = new Uri("https://example.org/");

        await using var screen = await fake.Start(FakeDriver.Plain with { Opening = Opening("linux") });
        var found = await screen.Opener("Firefox", null, TestContext.Current.CancellationToken);

        var made = () => screen.Open(new ScreenWindow("made-up", "Firefox", null, "firefox"), null, TestContext.Current.CancellationToken);
        var otherLink = () => screen.Open(found, other, TestContext.Current.CancellationToken);
        var renamed = () => screen.Open(found with { AppId = "sample-terminal" }, null, TestContext.Current.CancellationToken);

        await made.Should().ThrowAsync<ConnectorRefusedException>("an id this screen never gave starts nothing");
        await renamed.Should().ThrowAsync<ConnectorRefusedException>("the checked identity and the resolved program must be the same program");
        started.Should().BeEmpty();

        var again = await screen.Opener("Firefox", null, TestContext.Current.CancellationToken);
        await otherLink.Should().ThrowAsync<ConnectorRefusedException>("a link that was not resolved is not opened with a program that was");
        (await screen.Open(again, null, TestContext.Current.CancellationToken)).Should().Be(ScreenAct.Done);
        var twice = () => screen.Open(again, null, TestContext.Current.CancellationToken);
        await twice.Should().ThrowAsync<ConnectorRefusedException>("what was found starts once");
        started.Should().HaveCount(1);
    }

    [Fact]
    public async Task A_screen_with_no_way_to_find_programs_opens_nothing()
    {
        await using var screen = await fake.Start();

        var opener = () => screen.Opener("Firefox", null, TestContext.Current.CancellationToken);

        (await opener.Should().ThrowAsync<ConnectorRefusedException>()).WithMessage(CuaDriverScreen.OpenRefusedSentence);
    }

    #endregion

    #region Making The System The Reads Ask

    private static string? Found(string program) =>
        program.StartsWith('/') ? program : program is "sample" or "firefox" or "editor" or "flatpak" or "sample-terminal" or "sh" or "bash" or "env" or "setsid" or "nohup" or "python3" or "perl" or "node" or "kitty" ? $"/bin/{program}" : null;

    private string Bin(string program) => Path.Combine(root.FullName, "bin", program);

    private void Linux()
    {
        Directory.CreateDirectory(Path.Combine(root.FullName, "bin"));

        foreach (var program in new[] { "firefox", "editor", "sample-terminal" })
        {
            File.WriteAllText(Bin(program), string.Empty);
        }

        variables["PATH"] = Path.Combine(root.FullName, "bin");
        variables["XDG_DATA_HOME"] = Path.Combine(root.FullName, "own");
        variables["XDG_DATA_DIRS"] = Path.Combine(root.FullName, "share");
        variables["HOME"] = root.FullName;
    }

    private void Entry(string id, string name, string exec, bool listed = true, bool own = false)
    {
        var folder = Directory.CreateDirectory(Path.Combine(root.FullName, own ? "own" : "share", "applications"));
        File.WriteAllText(
            Path.Combine(folder.FullName, id),
            $"[Desktop Entry]\nType=Application\nName={name}\nExec={exec}\n{(listed ? string.Empty : "NoDisplay=true\n")}");
    }

    private DesktopOpening Opening(string system, Func<string, bool>? exists = null) =>
        new(
            system,
            new OpeningReads(
                name => variables.GetValueOrDefault(name),
                (program, arguments, _) => Task.FromResult(answers.GetValueOrDefault(program is "xdg-mime" ? $"{program} {string.Join(' ', arguments)}" : program)),
                exists ?? File.Exists,
                (key, name) => registry.GetValueOrDefault($"{key}|{name}"),
                (file, arguments) => started.Add((file, [.. arguments]))),
            NullLogger.Instance);

    private void Started(string file, params string[] arguments)
    {
        var only = started.Should().ContainSingle().Which;

        only.File.Should().Be(file);
        only.Arguments.Should().Equal(arguments);
    }

    private static string Plist(params string[] pairs) =>
        $"<?xml version=\"1.0\"?><plist version=\"1.0\"><dict>{string.Concat(Enumerable.Range(0, pairs.Length / 2).Select(at => $"<key>{pairs[at * 2]}</key><string>{pairs[(at * 2) + 1]}</string>"))}</dict></plist>";

    private static JsonElement Json<T>(T request) => JsonSerializer.SerializeToElement(request);

    private static string? Note(LocalJobOutcome outcome) =>
        outcome.Result.TryGetProperty("note", out var note) ? note.GetString() : null;

    #endregion

    #region Nested Types

    /// <summary>What an app asks the person, each question kept, and the person's answer given when the test says.</summary>
    private sealed class Questions
    {
        #region Private Fields

        private readonly List<TaskCompletionSource<ScreenAppAnswer>> open = [];

        #endregion

        #region Properties

        public List<ScreenAppQuestion> Asked { get; } = [];

        #endregion

        #region Public Methods

        public Task<ScreenAppAnswer> Ask(ScreenAppQuestion question, CancellationToken cancellationToken)
        {
            Asked.Add(question);
            open.Add(new TaskCompletionSource<ScreenAppAnswer>());
            return open[^1].Task;
        }

        public void Answer(ScreenAppAnswer answer) => open[^1].SetResult(answer);

        #endregion
    }

    #endregion
}
