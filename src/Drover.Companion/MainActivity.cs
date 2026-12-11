namespace Drover.Companion;

/// <summary>
/// The companion's one screen. Its job: turn this phone's screen on for the bots its person allows, see when one is
/// using it, and stop it. It lists the steps that are left, each with one button; then what the screen is doing with
/// Pause or Resume, the one folder bots may use for files, the person's three switches, and the apps they always
/// allow. It decides nothing: it shows what
/// <see cref="Companion"/> holds and hands the person's choices to it.
/// </summary>
[Activity(
    Name = "com.forresttechnologies.drover.companion.MainActivity",
    MainLauncher = true,
    LaunchMode = LaunchMode.SingleTop,
    Exported = true,
    WindowSoftInputMode = SoftInput.AdjustResize)]
public sealed class MainActivity : Activity
{
    #region Private Fields

    private readonly AndroidLog log = new();

    private Companion companion = null!;

    private LinearLayout page = null!;

    /// <summary>What the person has typed to pair, kept while the page is drawn again.</summary>
    private string address = string.Empty;

    private string code = string.Empty;

    private string? pairingProblem;

    private PendingPairing? pending;

    private bool busy;

    private string? folderProblem;

    #endregion

    #region Constants

    private const int NotificationsRequest = 1;

    private const int FolderRequest = 2;

    private const string NotPairedWords = "This phone's screen is not offered to any bot.";

    private const string NotReadyWords = "This phone's screen is not offered to any bot until every step below is done.";

    #endregion

    #region Overrides

    protected override void OnCreate(Bundle? savedInstanceState)
    {
        base.OnCreate(savedInstanceState);
        companion = Companion.Of(this);
        page = new LinearLayout(this) { Orientation = Orientation.Vertical };
        page.SetPadding(Dp(16), Dp(16), Dp(16), Dp(32));
        var scroll = new ScrollView(this);
        scroll.SetFitsSystemWindows(true);
        scroll.AddView(page);
        SetContentView(scroll);
    }

    protected override void OnResume()
    {
        base.OnResume();
        companion.Changed += OnChanged;
        _ = Reload();
    }

    protected override void OnPause()
    {
        companion.Changed -= OnChanged;
        base.OnPause();
    }

    public override void OnRequestPermissionsResult(int requestCode, string[] permissions, Permission[] grantResults)
    {
        base.OnRequestPermissionsResult(requestCode, permissions, grantResults);

        // Android stops asking after a no, so the way on is its own settings page for this app.
        if (requestCode == NotificationsRequest && !companion.Notices.Allowed)
        {
            var settings = new Intent(Android.Provider.Settings.ActionAppNotificationSettings);
            settings.PutExtra(Android.Provider.Settings.ExtraAppPackage, PackageName);
            StartActivity(settings);
        }
    }

    protected override void OnActivityResult(int requestCode, Result resultCode, Intent? data)
    {
        base.OnActivityResult(requestCode, resultCode, data);

        if (requestCode == FolderRequest && resultCode == Result.Ok && data?.Data is { } tree)
        {
            _ = Busy(async () => folderProblem = await companion.OfferFolder(tree) ? null : PhoneGuide.FolderUnavailableSentence);
        }
    }

    #endregion

    #region Drawing

    private void OnChanged() => RunOnUiThread(() => _ = Draw());

    /// <summary>Reads what holds now, starts or stops offering the screen to match, and draws.</summary>
    private async Task Reload()
    {
        await companion.Refresh();
        await Draw();
    }

    private async Task Draw()
    {
        var phone = await companion.Readiness();
        var paired = await companion.Paired();
        page.RemoveAllViews();
        Heading("DroverHand Companion", 20);

        if (pending is not null)
        {
            DrawPairQuestion(pending);
            return;
        }

        Words(StatusWords(phone), Resource.Color.dv_text);

        if (companion.Problem is { } problem)
        {
            Words(problem, Resource.Color.dv_danger);
        }

        if (companion.Offered)
        {
            var status = companion.Status;
            Press(status.Paused ? PhoneGuide.ResumeWords : "Pause", status.Paused ? companion.Resume : companion.Pause, primary: true);
        }

        DrawSteps(phone);
        DrawFolder();
        DrawSwitches();
        DrawAllowedApps();

        if (paired is not null)
        {
            Heading("This phone", 17);
            Words($"Paired as {ScreenJobs.Shown(paired.ConnectorName, "this phone")} with {ScreenJobs.Shown(paired.AccountName, "your account")} in {ScreenJobs.Shown(paired.SpaceName, "your space")} on {paired.Origin.Host}.", Resource.Color.dv_text_2);
            Press("Remove this phone", () => _ = Busy(companion.Unpair), danger: true);
        }
    }

    private string StatusWords(PhoneReadiness phone) =>
        companion.Offered ? PhoneGuide.StatusWords(companion.Status)
        : phone.Paired ? NotReadyWords
        : NotPairedWords;

    /// <summary>The steps that turn the screen on. Only the first one left has the primary button.</summary>
    private void DrawSteps(PhoneReadiness phone)
    {
        var lines = PhoneGuide.Lines(phone);
        var next = lines.FirstOrDefault(line => !line.Done)?.Step;

        if (next is null)
        {
            return;
        }

        Heading("Turn it on", 17);

        foreach (var line in lines)
        {
            Words(line.Done ? $"{line.Title}: done" : line.Title, line.Done ? Resource.Color.dv_ok : Resource.Color.dv_text, bold: true);

            if (line.Done)
            {
                continue;
            }

            Words(line.What, Resource.Color.dv_text_2);

            if (line.Step is PhoneStep.Pair)
            {
                DrawPairing(line);
                continue;
            }

            if (line.Step is PhoneStep.Accessibility)
            {
                DrawWhatAndroidMayRefuse();
            }

            Press(line.Button, () => Do(line.Step), primary: line.Step == next);
        }
    }

    private void DrawPairing(PhoneGuideLine line)
    {
        var addressField = Field("Server address", "https://drover.example", address, text => address = text);
        var codeField = Field("Code", "ABCD-EFGH-JKLM", code, text => code = text);

        if (pairingProblem is not null)
        {
            Words(pairingProblem, Resource.Color.dv_danger);
        }

        Press("Paste", () =>
        {
            var found = PairingText.Find(Pasted());
            addressField.Text = address = found.Address ?? address;
            codeField.Text = code = found.Code ?? code;
        });
        Press(line.Button, () => _ = Busy(Pair), primary: true);
    }

    /// <summary>Said only where it applies: Android blocks the switch during a call, and under Advanced Protection.</summary>
    private void DrawWhatAndroidMayRefuse()
    {
        if (OperatingSystem.IsAndroidVersionAtLeast(35)
            && GetSystemService(AudioService) is Android.Media.AudioManager { Mode: Android.Media.Mode.InCall or Android.Media.Mode.InCommunication })
        {
            Words(PhoneGuide.DuringACallSentence, Resource.Color.dv_danger);
        }

        if (OperatingSystem.IsAndroidVersionAtLeast(36)
            && GetSystemService(AdvancedProtectionService) is Android.Security.AdvancedProtection.AdvancedProtectionManager { IsAdvancedProtectionEnabled: true })
        {
            Words(PhoneGuide.AdvancedProtectionSentence, Resource.Color.dv_danger);
        }
    }

    private void DrawPairQuestion(PendingPairing pairing)
    {
        Words(PhoneGuide.PairQuestion(pairing.Credential), Resource.Color.dv_text, bold: true);
        Words("Bots you talk to there can then ask to use this phone's screen. Nothing runs until the steps after this are done.", Resource.Color.dv_text_2);
        Press("Pair", () => _ = Busy(async () =>
        {
            await companion.Keep(pairing);
            pending = null;
            address = code = string.Empty;
        }), primary: true);
        Press("Don't pair", () => _ = Busy(async () =>
        {
            await companion.Decline(pairing);
            pending = null;
        }));
    }

    /// <summary>
    /// The one folder bots may use for files. The person picks it in the system's own picker, which is the only way
    /// the companion is given a folder, and which Android will not let name the Downloads folder itself.
    /// </summary>
    private void DrawFolder()
    {
        Heading(PhoneGuide.FolderHeading, 17);
        var folder = companion.Folder.Chosen;
        Words(folder is null ? PhoneGuide.NoFolderWords : PhoneGuide.FolderWords(folder.Name), Resource.Color.dv_text);

        if (folderProblem is not null)
        {
            Words(folderProblem, Resource.Color.dv_danger);
        }

        if (!companion.Offered)
        {
            Words(PhoneGuide.FolderOnlyOnceOnWords, Resource.Color.dv_text_2);
        }

        Words(PhoneGuide.DownloadsSentence, Resource.Color.dv_text_2);
        Press(folder is null ? PhoneGuide.ChooseFolderWords : PhoneGuide.ChooseAnotherFolderWords, ChooseFolder);

        if (folder is not null)
        {
            Press(PhoneGuide.StopFolderWords, () => _ = Busy(companion.StopOfferingFolder), danger: true);
        }
    }

    private void DrawSwitches()
    {
        var switches = companion.Switches;
        Heading("Your switches", 17);
        Words("Each is yours to turn, and is kept on this phone only.", Resource.Color.dv_text_2);
        Toggle(PhoneGuide.FullAutoWords, PhoneGuide.EveryAppSentence, switches.AllowEveryApp, on => companion.Set(companion.Switches with { AllowEveryApp = on }));
        Toggle("Let bots into password and money apps", PhoneGuide.GuardedAppsSentence, switches.AllowGuardedApps, on => companion.Set(companion.Switches with { AllowGuardedApps = on }));
        Toggle("Pause when I touch the screen", PhoneGuide.TouchSentence, switches.PauseOnTouch, on => companion.Set(companion.Switches with { PauseOnTouch = on }));
    }

    private void DrawAllowedApps()
    {
        var apps = companion.Always.List();

        if (apps.Count == 0)
        {
            return;
        }

        Heading("Apps bots may always use", 17);

        foreach (var app in apps)
        {
            var name = ScreenJobs.Shown(app.Name, app.Id);
            Words(name, Resource.Color.dv_text);
            var remove = Press("Remove", () =>
            {
                companion.Always.Remove(app.Id);
                _ = Draw();
            });
            remove.ContentDescription = $"Remove {name}";
        }
    }

    #endregion

    #region What The Person Does

    private void Do(PhoneStep step)
    {
        switch (step)
        {
            case PhoneStep.Notifications when OperatingSystem.IsAndroidVersionAtLeast(33):
                RequestPermissions([Android.Manifest.Permission.PostNotifications], NotificationsRequest);
                break;
            case PhoneStep.Notifications:
                var notifications = new Intent(Android.Provider.Settings.ActionAppNotificationSettings);
                notifications.PutExtra(Android.Provider.Settings.ExtraAppPackage, PackageName);
                StartActivity(notifications);
                break;
            case PhoneStep.RestrictedSettings:
                StartActivity(new Intent(Android.Provider.Settings.ActionApplicationDetailsSettings, Android.Net.Uri.Parse($"package:{PackageName}")));
                break;
            case PhoneStep.Accessibility:
                StartActivity(new Intent(Android.Provider.Settings.ActionAccessibilitySettings));
                break;
            default:
                break;
        }
    }

    /// <summary>Opens the system's folder picker, at Downloads, where Android lets a folder be made or chosen.</summary>
    private void ChooseFolder()
    {
        var picker = new Intent(Intent.ActionOpenDocumentTree);
        picker.PutExtra(Android.Provider.DocumentsContract.ExtraInitialUri, Android.Provider.DocumentsContract.BuildDocumentUri("com.android.externalstorage.documents", "primary:Download"));
        picker.AddFlags(ActivityFlags.GrantReadUriPermission | ActivityFlags.GrantWriteUriPermission | ActivityFlags.GrantPersistableUriPermission | ActivityFlags.GrantPrefixUriPermission);
        StartActivityForResult(picker, FolderRequest);
    }

    private async Task Pair()
    {
        var (origin, checkedCode, refusal) = PairingText.Check(address, code);

        if (origin is null || checkedCode is null)
        {
            pairingProblem = refusal;
            return;
        }

        try
        {
            pending = await companion.Pair(origin, checkedCode);
            pairingProblem = null;
        }
        catch (ConnectorRefusedException refused)
        {
            // The sentence is written for the person: the code ran out, or the server's rule refuses pairing.
            log.LogInformation(refused, "The server did not pair this phone.");
            pairingProblem = refused.Message;
        }
        catch (Exception unreachable) when (unreachable is HttpRequestException or TaskCanceledException)
        {
            log.LogWarning(unreachable, "The server could not be reached to pair this phone.");
            pairingProblem = Companion.UnreachableSentence;
        }
    }

    /// <summary>Runs one thing the person asked for and draws again. A second press while it runs does nothing.</summary>
    private async Task Busy(Func<Task> work)
    {
        if (busy)
        {
            return;
        }

        busy = true;

        try
        {
            await work();
        }
        finally
        {
            busy = false;
            await Draw();
        }
    }

    private string? Pasted() =>
        GetSystemService(ClipboardService) is ClipboardManager { PrimaryClip: { ItemCount: > 0 } clip }
            ? clip.GetItemAt(0)?.CoerceToText(this)
            : null;

    #endregion

    #region Views

    private Android.Graphics.Color Ink(int color) => new(GetColor(color));

    private int Dp(int points) => (int)((points * (Resources?.DisplayMetrics?.Density ?? 1)) + 0.5f);

    private void Heading(string words, int size)
    {
        var heading = Words(words, Resource.Color.dv_text, bold: true);
        heading.SetTextSize(Android.Util.ComplexUnitType.Sp, size);
        heading.SetPadding(0, Dp(24), 0, Dp(4));
        heading.AccessibilityHeading = true;
    }

    private TextView Words(string words, int color, bool bold = false)
    {
        var text = new TextView(this) { Text = words };
        text.SetTextSize(Android.Util.ComplexUnitType.Sp, 15);
        text.SetTextColor(Ink(color));
        text.SetPadding(0, Dp(4), 0, Dp(4));

        if (bold)
        {
            text.SetTypeface(text.Typeface, Android.Graphics.TypefaceStyle.Bold);
        }

        page.AddView(text);
        return text;
    }

    /// <summary>A button with its verb on it. The one primary button of the page is filled with the person's accent.</summary>
    private Button Press(string words, Action pressed, bool primary = false, bool danger = false)
    {
        var button = new Button(this) { Text = words };
        button.SetAllCaps(false);
        button.SetMinimumHeight(Dp(48));
        button.Click += (_, _) => pressed();

        if (primary)
        {
            button.BackgroundTintList = Android.Content.Res.ColorStateList.ValueOf(Ink(Resource.Color.dv_ember));
            button.SetTextColor(Ink(Resource.Color.dv_on_ember));
        }
        else if (danger)
        {
            button.SetTextColor(Ink(Resource.Color.dv_danger));
        }

        page.AddView(button);
        return button;
    }

    private EditText Field(string label, string example, string held, Action<string> changed)
    {
        var name = Words(label, Resource.Color.dv_text_2);
        var field = new EditText(this) { Text = held, Hint = example, Id = View.GenerateViewId() };
        field.SetSingleLine(true);
        field.InputType = Android.Text.InputTypes.ClassText | Android.Text.InputTypes.TextVariationUri | Android.Text.InputTypes.TextFlagNoSuggestions;
        field.SetMinimumHeight(Dp(48));
        field.TextChanged += (_, _) => changed(field.Text ?? string.Empty);
        name.LabelFor = field.Id;
        page.AddView(field);
        return field;
    }

    private void Toggle(string words, string about, bool on, Action<bool> turned)
    {
        var toggle = new Switch(this) { Text = words, Checked = on };
        toggle.SetTextSize(Android.Util.ComplexUnitType.Sp, 15);
        toggle.SetTextColor(Ink(Resource.Color.dv_text));
        toggle.SetMinimumHeight(Dp(48));
        toggle.CheckedChange += (_, change) => turned(change.IsChecked);
        page.AddView(toggle);
        Words(about, Resource.Color.dv_text_2);
    }

    #endregion
}
