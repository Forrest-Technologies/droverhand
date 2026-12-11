namespace Drover.Companion.Phone;

/// <summary>What must hold before this phone offers its screen, in the order the person does them.</summary>
public enum PhoneStep
{
    Pair,
    Notifications,
    RestrictedSettings,
    Accessibility,
}


/// <summary>
/// What holds on this phone now. <paramref name="HidesTheSwitch"/> is true on a system that hides the accessibility
/// switch of an app installed from a file until its person allows it (Android 13 and later).
/// </summary>
public sealed record PhoneReadiness(bool Paired, bool Notifications, bool Service, bool HidesTheSwitch);


/// <summary>One line of the companion's list: what to do, why, whether it is done, and the words on its one button.</summary>
public sealed record PhoneGuideLine(PhoneStep Step, bool Done, string Title, string What, string Button);


/// <summary>
/// The companion's words: the steps that turn the screen on, each with what to do in plain words, and what the
/// notification says while the screen is offered. Nothing is asked at install; each step is asked when it is next.
/// </summary>
public static class PhoneGuide
{
    #region Constants

    public const string ServiceDescription =
        "Lets the bots you allow in DroverHand see this screen and use apps for you. Stop them at any time from the notification.";

    public const string DuringACallSentence = "Android does not allow this while you are on a call. End the call, then try again.";

    public const string AdvancedProtectionSentence =
        "If this phone has Advanced Protection on, Android does not let an app installed from a file use accessibility. The companion cannot work on this phone while it is on.";

    public const string OfferedWords = "Bots you allow can use this screen.";

    public const string PausedWords = "Paused. No bot can use this screen.";

    public const string StopWords = "Stop";

    public const string ResumeWords = "Resume";

    public const string GuardedAppsSentence =
        "These stay refused unless you turn this on: apps that keep passwords, banks, wallets and trading apps. A bot's model sees what they show.";

    public const string FullAutoWords = "Full auto";

    public const string EveryAppSentence =
        "While this is off, this phone asks you before a bot takes it over, once in each conversation. On, bots take over without asking.";

    public const string TakeOverQuestionWords = "Allow lasts for this conversation. Don't allow stops it.";

    public const string FolderHeading = "A folder bots may use";

    /// <summary>The button's words. <c>FolderTreeJobs.NoFolderSentence</c> names it, and a test holds the two together.</summary>
    public const string ChooseFolderWords = "Choose folder";

    public const string ChooseAnotherFolderWords = "Choose a different folder";

    public const string StopFolderWords = "Stop offering this folder";

    public const string NoFolderWords =
        "No folder is offered. Bots can list, read and write files in one folder you choose, and nowhere else on this phone. They cannot run commands here.";

    /// <summary>Android 11 and later does not let an app be given the Downloads folder itself.</summary>
    public const string DownloadsSentence =
        "Android does not let an app take the Downloads folder itself. Choose a folder inside it, or any other folder.";

    public const string FolderUnavailableSentence = "Android would not let the companion use that folder. Choose it again on the phone.";

    public const string FolderOnlyOnceOnWords = "Bots reach it once this phone is paired and the steps above are done.";

    /// <summary>
    /// What a bot is told when it asks for the notifications and the person has not allowed it: where on the phone
    /// to turn it on, in plain words.
    /// </summary>
    public const string NotificationAccessSentence =
        "This phone has not allowed DroverHand Companion to read its notifications. Its person turns that on in the phone's settings: Settings, Apps, Special app access, Notification access, then DroverHand Companion.";

    public const string TouchSentence = "Stop in the notification always pauses, whatever this is set to.";

    #endregion

    #region Public Methods

    /// <summary>True when every step is done, which is when the phone reports its screen.</summary>
    public static bool Offers(PhoneReadiness phone) => phone is { Paired: true, Notifications: true, Service: true };

    /// <summary>
    /// The steps in order. The step for the hidden switch cannot be seen from here, so it is shown on a system that
    /// hides the switch and counts as done once the service is on.
    /// </summary>
    public static IReadOnlyList<PhoneGuideLine> Lines(PhoneReadiness phone)
    {
        List<PhoneGuideLine> lines =
        [
            new(
                PhoneStep.Pair,
                phone.Paired,
                "Pair this phone",
                "In DroverHand, open Computers and choose Add a computer. Copy the command it shows, then paste it here.",
                "Pair"),
            new(
                PhoneStep.Notifications,
                phone.Notifications,
                "Allow notifications",
                "Stop is in a notification, and so is the question a bot asks before it takes over this phone. No bot can use this screen without them.",
                "Allow notifications"),
        ];

        if (phone.HidesTheSwitch)
        {
            lines.Add(new(
                PhoneStep.RestrictedSettings,
                phone.Service,
                "Let Android offer the switch",
                "Android hides the accessibility switch of an app installed from a file. Open App info, press the three dots at the top right, and choose Allow restricted settings. If the dots are not there, do the next step once, then come back.",
                "Open App info"));
        }

        lines.Add(new(
            PhoneStep.Accessibility,
            phone.Service,
            "Turn on the accessibility service",
            "Open Accessibility, choose DroverHand Companion, and turn it on. Android then asks whether to allow it.",
            "Open Accessibility"));

        return lines;
    }

    /// <summary>What the ongoing notification, and the companion's own screen, say of the screen now.</summary>
    public static string StatusWords(ScreenStatus status) =>
        status switch
        {
            { Paused: true } => PausedWords,
            { Active: true } => $"{(string.IsNullOrWhiteSpace(status.Bot) ? ScreenJobs.UnnamedBot : status.Bot)} is using {(string.IsNullOrWhiteSpace(status.App) ? "this screen" : status.App)}.",
            _ => OfferedWords,
        };

    /// <summary>What the companion says of the folder it offers: its name, and that a bot reaches nothing outside it.</summary>
    public static string FolderWords(string name) =>
        $"Bots can list, read and write files in {FolderTreePath.RootName(name)}, and nowhere else on this phone. They cannot run commands here.";

    /// <summary>The question shown before anything runs, from what the server answered at pairing.</summary>
    public static string PairQuestion(ConnectorCredential paired) =>
        $"Pair this phone with {ScreenJobs.Shown(paired.AccountName, "this account")}'s account in {ScreenJobs.Shown(paired.SpaceName, "this space")} on {paired.Origin.Host}?";

    #endregion
}
