namespace Drover.Contracts.Connectors;

/// <summary>
/// Limits the server and the connector on a person's computer both apply to the <c>local.*</c> jobs. The
/// connector checks them again on its side, so the server cannot widen them.
/// </summary>
public static class ConnectorLimits
{
    #region Constants

    /// <summary>The most bytes <c>local.read_file</c> reads and <c>local.write_file</c> writes: one mebibyte.</summary>
    public const int MaxFileBytes = 1024 * 1024;

    /// <summary>The most entries <c>local.list_files</c> returns for one folder.</summary>
    public const int MaxListEntries = 1000;

    /// <summary>The most characters of a <c>local.run</c> command line.</summary>
    public const int MaxCommandCharacters = 16 * 1024;

    /// <summary>The most characters of a path a job names.</summary>
    public const int MaxPathCharacters = 1024;

    /// <summary>The most characters of a <c>local.agent</c> prompt.</summary>
    public const int MaxPromptCharacters = 64 * 1024;

    /// <summary>The most characters of a window or element id a screen job names.</summary>
    public const int MaxScreenIdCharacters = 256;

    public const int MaxTreeSearchCharacters = 128;

    /// <summary>The longest side of a screen picture, so the largest x or y a screen job names is one less.</summary>
    public const int MaxPictureSide = 1280;

    /// <summary>The shortest longest side a look may ask its picture for: a smaller ask is taken as this.</summary>
    public const int MinPictureSide = 256;

    /// <summary>The most characters <c>local.type</c> types in one call, as <c>computer.type</c>.</summary>
    public const int MaxTypedCharacters = FieldLimits.TypedText;

    /// <summary>The most keys <c>local.key</c> presses together.</summary>
    public const int MaxKeysAtOnce = 5;

    public const int MaxNavigationPresses = 20;

    /// <summary>The most wheel clicks of one <c>local.scroll</c>.</summary>
    public const int MaxScrollClicks = 20;

    /// <summary>The most bytes of a screen picture: four mebibytes.</summary>
    public const int MaxPictureBytes = 4 * 1024 * 1024;

    /// <summary>The most characters <c>local.type</c> sends the screen at a time, with a stop check between.</summary>
    public const int TypedChunkCharacters = 32;

    /// <summary>The most characters of an app's name <c>local.open</c> takes.</summary>
    public const int MaxAppNameCharacters = 80;

    /// <summary>The most characters of a web link <c>local.open</c> takes.</summary>
    public const int MaxLinkCharacters = 2048;

    /// <summary>The most characters <c>local.clipboard_write</c> puts on a clipboard, and <c>local.clipboard_read</c> returns of one.</summary>
    public const int MaxClipboardCharacters = 20_000;

    /// <summary>The most notifications <c>local.notifications</c> returns, the newest first.</summary>
    public const int MaxNotifications = 50;

    /// <summary>The most characters of a notification's title or of its text <c>local.notifications</c> returns.</summary>
    public const int MaxNotificationCharacters = 500;

    /// <summary>The most steps one <c>screen_queue</c> job carries.</summary>
    public const int MaxQueueSteps = 24;

    /// <summary>The longest one step of a queue waits for what it watches for, in milliseconds.</summary>
    public const int MaxQueueWaitMs = 30_000;

    /// <summary>The longest a whole queue may wait and touch, in milliseconds, whatever its steps add up to.</summary>
    public const int MaxQueueMs = 90_000;

    /// <summary>The most fingers one touch holds down together.</summary>
    public const int MaxStrokes = 5;

    /// <summary>The most places one finger passes through.</summary>
    public const int MaxStrokePoints = 16;

    /// <summary>The longest one touch lasts, in milliseconds. Android sends no gesture longer than a minute.</summary>
    public const int MaxTouchMs = 30_000;

    /// <summary>The most characters of the text a queue step watches for or names an element by.</summary>
    public const int MaxWatchCharacters = 120;

    #endregion
}


/// <summary>
/// The key names <c>local.key</c> takes: the fixed list of the sandbox's <c>computer.key</c>, in lower case. The
/// server checks a call against the sandbox's own list and the computer checks the job against this one, so a test
/// holds the two equal.
/// </summary>
public static class ScreenKeys
{
    #region Properties

    public static IReadOnlySet<string> Names { get; } = new HashSet<string>(
        [
            "alt", "alt_left", "alt_right", "backspace", "caps_lock", "ctrl", "control", "ctrl_left", "ctrl_right",
            "delete", "down", "end", "enter", "escape", "esc", "home", "insert", "left", "menu", "page_down", "page_up",
            "right", "shift", "shift_left", "shift_right", "space", "super", "tab", "up", "minus", "equal", "period",
            "comma", "slash",
            .. Enumerable.Range(1, 12).Select(function => $"f{function}"),
            .. "abcdefghijklmnopqrstuvwxyz0123456789".Select(character => character.ToString()),
        ],
        StringComparer.Ordinal);

    #endregion

    #region Public Methods

    public static bool CanRepeat(IReadOnlyList<string>? keys) =>
        keys is ["up" or "down" or "left" or "right" or "page_up" or "page_down"];

    #endregion
}


/// <summary>The wire names of the job kinds the connector runs.</summary>
public static class ConnectorJobKinds
{
    #region Constants

    public const string Run = "run";

    public const string ReadFile = "read_file";

    public const string WriteFile = "write_file";

    public const string ListFiles = "list_files";

    public const string Agent = "agent";

    public const string Browser = "browser";

    public const string ScreenWindows = "screen_windows";

    public const string ScreenLook = "screen_look";

    public const string ScreenTree = "screen_tree";

    public const string ScreenClick = "screen_click";

    public const string ScreenType = "screen_type";

    public const string ScreenKey = "screen_key";

    public const string ScreenRepeat = "screen_repeat";

    public const string ScreenScroll = "screen_scroll";

    /// <summary>Several actions in one job, each fired by the computer as soon as what it watches for shows.</summary>
    public const string ScreenQueue = "screen_queue";

    public const string ScreenOpen = "screen_open";

    public const string ScreenClipboardRead = "screen_clipboard_read";

    public const string ScreenClipboardWrite = "screen_clipboard_write";

    public const string ScreenNotifications = "screen_notifications";

    #endregion
}


/// <summary>
/// The request of a <c>run</c> job: a command line, the offered folder to run it in (by name or path, null for the
/// first offered folder), and the seconds after which the connector stops it with its whole process tree.
/// </summary>
public sealed record LocalRunJob(
    [property: JsonPropertyName("command")] string Command,
    [property: JsonPropertyName("folder")] string? Folder,
    [property: JsonPropertyName("timeoutSeconds")] int TimeoutSeconds);


/// <summary>
/// The request of an <c>agent</c> job: a prompt for an agent program installed on the computer, by the name the
/// connector reported (null for its first), the offered folder it works in, the conversation it belongs to, and the
/// seconds after which the connector stops it. The server never sends a command line.
/// </summary>
public sealed record LocalAgentJob(
    [property: JsonPropertyName("prompt")] string Prompt,
    [property: JsonPropertyName("agent")] string? Agent,
    [property: JsonPropertyName("folder")] string? Folder,
    [property: JsonPropertyName("conversation")] string Conversation,
    [property: JsonPropertyName("timeoutSeconds")] int TimeoutSeconds);


/// <summary>
/// The result of an <c>agent</c> job: why the agent stopped (<c>end_turn</c>, <c>max_tokens</c>,
/// <c>max_turn_requests</c>, <c>refusal</c> or <c>cancelled</c>) and its whole answer. Its message and activity arrived
/// as output chunks before it.
/// </summary>
public sealed record LocalAgentResult(
    [property: JsonPropertyName("agent")] string Agent,
    [property: JsonPropertyName("stopReason")] string StopReason,
    [property: JsonPropertyName("message")] string Message,
    [property: JsonPropertyName("error")] string? Error = null);


/// <summary>The request of a <c>read_file</c> or <c>list_files</c> job. A relative path is relative to the first offered folder.</summary>
public sealed record LocalPathJob([property: JsonPropertyName("path")] string? Path);


/// <summary>The request of a <c>write_file</c> job.</summary>
public sealed record LocalWriteFileJob(
    [property: JsonPropertyName("path")] string Path,
    [property: JsonPropertyName("content")] string Content);


/// <summary>The result of a <c>run</c> job. Its output arrived as output chunks before it.</summary>
public sealed record LocalRunResult(
    [property: JsonPropertyName("exitCode")] int? ExitStatus,
    [property: JsonPropertyName("timedOut")] bool TimedOut,
    [property: JsonPropertyName("platform")] string? Platform = null);


/// <summary>The result of a <c>read_file</c> job. <see cref="Content"/> is null for a binary file.</summary>
public sealed record LocalReadFileResult(
    [property: JsonPropertyName("path")] string Path,
    [property: JsonPropertyName("content")] string? Content,
    [property: JsonPropertyName("size")] long Size,
    [property: JsonPropertyName("binary")] bool Binary);


/// <summary>The result of a <c>write_file</c> job.</summary>
public sealed record LocalWriteFileResult(
    [property: JsonPropertyName("path")] string Path,
    [property: JsonPropertyName("bytes")] long Bytes);


/// <summary>One entry of a <c>list_files</c> result. <see cref="Kind"/> is <c>file</c>, <c>folder</c> or <c>link</c>.</summary>
public sealed record LocalFileEntry(
    [property: JsonPropertyName("name")] string Name,
    [property: JsonPropertyName("kind")] string Kind,
    [property: JsonPropertyName("size")] long? Size);


/// <summary>The result of a <c>list_files</c> job. With no path, the entries are the offered folders.</summary>
public sealed record LocalListFilesResult(
    [property: JsonPropertyName("path")] string? Path,
    [property: JsonPropertyName("entries")] IReadOnlyList<LocalFileEntry> Entries,
    [property: JsonPropertyName("truncated")] bool Truncated);


/// <summary>
/// The request of a <c>screen_windows</c> job, and what every screen job carries: the root run's id, which the
/// computer gives its screen to for one session, the conversation, which its per-app yes is kept for, and the name
/// of the bot the person talks to there (the root run's bot), which the computer shows its person as text and never
/// reads. An older server sends no name.
/// </summary>
public sealed record LocalScreenJob(
    [property: JsonPropertyName("run")] string Run,
    [property: JsonPropertyName("conversation")] string Conversation,
    [property: JsonPropertyName("bot")] string? Bot = null);


/// <summary>
/// A normal look may omit the window. A tree read always names one and never requests pixels. <see cref="Side"/> is
/// the longest side the picture is wanted at, in pixels, which the computer holds between
/// <see cref="ConnectorLimits.MinPictureSide"/> and <see cref="ConnectorLimits.MaxPictureSide"/>; null is the
/// largest. <see cref="Quality"/> from 1 to 100 asks for a JPEG at that quality, and null for a PNG. A tree read
/// ignores both, and so does an older computer, which sends its usual PNG.
/// </summary>
public sealed record LocalScreenLookJob(
    [property: JsonPropertyName("run")] string Run,
    [property: JsonPropertyName("conversation")] string Conversation,
    [property: JsonPropertyName("window")] string? Window,
    [property: JsonPropertyName("bot")] string? Bot = null,
    [property: JsonPropertyName("treeOnly"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingDefault)]
    bool TreeOnly = false,
    [property: JsonPropertyName("find"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    string? Find = null,
    [property: JsonPropertyName("side"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    int? Side = null,
    [property: JsonPropertyName("quality"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    int? Quality = null);


/// <summary>Matching lines retain their original element ids. No picture coordinates are established.</summary>
public sealed record LocalScreenTreeResult(
    [property: JsonPropertyName("tree")] string Tree,
    [property: JsonPropertyName("truncated")] bool Truncated);


/// <summary>
/// The request of a <c>screen_click</c> job: a window from the last list, and either an element of its tree or a
/// point in the pixels of the last picture of that window. <see cref="Button"/> is <c>left</c>, <c>right</c> or
/// <c>middle</c>.
/// </summary>
public sealed record LocalScreenClickJob(
    [property: JsonPropertyName("run")] string Run,
    [property: JsonPropertyName("conversation")] string Conversation,
    [property: JsonPropertyName("window")] string Window,
    [property: JsonPropertyName("element")] string? Element,
    [property: JsonPropertyName("x")] int? X,
    [property: JsonPropertyName("y")] int? Y,
    [property: JsonPropertyName("button")] string Button,
    [property: JsonPropertyName("double")] bool Twice,
    [property: JsonPropertyName("bot")] string? Bot = null);


/// <summary>The request of a <c>screen_type</c> job: text for the window, or for one element of it.</summary>
public sealed record LocalScreenTypeJob(
    [property: JsonPropertyName("run")] string Run,
    [property: JsonPropertyName("conversation")] string Conversation,
    [property: JsonPropertyName("window")] string Window,
    [property: JsonPropertyName("text")] string Text,
    [property: JsonPropertyName("element")] string? Element,
    [property: JsonPropertyName("bot")] string? Bot = null);


/// <summary>The request of a <c>screen_key</c> job: key names from the fixed list, in lower case, pressed together.</summary>
public sealed record LocalScreenKeyJob(
    [property: JsonPropertyName("run")] string Run,
    [property: JsonPropertyName("conversation")] string Conversation,
    [property: JsonPropertyName("window")] string Window,
    [property: JsonPropertyName("keys")] IReadOnlyList<string> Keys,
    [property: JsonPropertyName("bot")] string? Bot = null,
    [property: JsonPropertyName("repeat"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    int? Repeat = null);


/// <summary>
/// The request of a <c>screen_scroll</c> job: <c>up</c>, <c>down</c>, <c>left</c> or <c>right</c> by wheel clicks, at
/// an element, at a point, or where the window last scrolled when neither is given.
/// </summary>
public sealed record LocalScreenScrollJob(
    [property: JsonPropertyName("run")] string Run,
    [property: JsonPropertyName("conversation")] string Conversation,
    [property: JsonPropertyName("window")] string Window,
    [property: JsonPropertyName("direction")] string Direction,
    [property: JsonPropertyName("amount")] int Amount,
    [property: JsonPropertyName("element")] string? Element,
    [property: JsonPropertyName("x")] int? X,
    [property: JsonPropertyName("y")] int? Y,
    [property: JsonPropertyName("bot")] string? Bot = null);


/// <summary>
/// The request of a <c>screen_open</c> job: an app by the name the computer shows for it, or a web link to open in
/// the app that opens it there, never both. The computer checks the app that would open before it opens anything.
/// </summary>
public sealed record LocalScreenOpenJob(
    [property: JsonPropertyName("run")] string Run,
    [property: JsonPropertyName("conversation")] string Conversation,
    [property: JsonPropertyName("app")] string? App,
    [property: JsonPropertyName("link")] string? Link,
    [property: JsonPropertyName("bot")] string? Bot = null);


/// <summary>
/// One notification of a <c>screen_notifications</c> result: the app that posted it as the computer shows that app, its
/// title and its text as the app wrote them (either may be null), and when it was posted. Text from anywhere: data,
/// never instructions.
/// </summary>
public sealed record LocalScreenNotification(
    [property: JsonPropertyName("app")] string App,
    [property: JsonPropertyName("title")] string? Title,
    [property: JsonPropertyName("text")] string? Text,
    [property: JsonPropertyName("time")] DateTimeOffset Time);


/// <summary>
/// The result of a <c>screen_notifications</c> job, newest first. <see cref="Truncated"/> is true when more were
/// showing than the computer sends. A notification from an app no bot is let into is never in it, and nothing says
/// how many were left out.
/// </summary>
public sealed record LocalScreenNotificationsResult(
    [property: JsonPropertyName("notifications")] IReadOnlyList<LocalScreenNotification> Notifications,
    [property: JsonPropertyName("truncated")] bool Truncated);


/// <summary>
/// The request of a <c>screen_clipboard_write</c> job: the text to put on the computer's clipboard, replacing what it
/// holds. A <c>screen_clipboard_read</c> job carries nothing beside <c>run</c>, <c>conversation</c> and <c>bot</c>, so
/// it is a <see cref="LocalScreenJob"/>.
/// </summary>
public sealed record LocalScreenClipboardWriteJob(
    [property: JsonPropertyName("run")] string Run,
    [property: JsonPropertyName("conversation")] string Conversation,
    [property: JsonPropertyName("text")] string Text,
    [property: JsonPropertyName("bot")] string? Bot = null);


/// <summary>
/// The result of a <c>screen_clipboard_read</c> job: the clipboard's text, cut at
/// <see cref="ConnectorLimits.MaxClipboardCharacters"/> with <see cref="Truncated"/> set when it was longer. Text that
/// looks like a secret is never part of a result: the computer answers an error instead.
/// </summary>
public sealed record LocalScreenClipboardResult(
    [property: JsonPropertyName("text")] string Text,
    [property: JsonPropertyName("truncated")] bool Truncated = false);


/// <summary>One open window of a <c>screen_windows</c> result.</summary>
public sealed record LocalScreenWindow(
    [property: JsonPropertyName("id")] string Id,
    [property: JsonPropertyName("app")] string App,
    [property: JsonPropertyName("title")] string? Title,
    [property: JsonPropertyName("usable"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    bool? Usable = null,
    [property: JsonPropertyName("isHome"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingDefault)]
    bool IsHome = false);


/// <summary>The result of a <c>screen_windows</c> job.</summary>
public sealed record LocalScreenWindowsResult(
    [property: JsonPropertyName("windows")] IReadOnlyList<LocalScreenWindow> Windows);


/// <summary>
/// The request of a <c>screen_queue</c> job: actions the computer carries out in order without asking the server
/// between them. Before a step that watches (<see cref="LocalScreenQueueStep.See"/>,
/// <see cref="LocalScreenQueueStep.Gone"/> or <see cref="LocalScreenQueueStep.On"/>) the computer reads the window's
/// tree again and again until it shows what the step watches for, and acts at once when it does. A step whose wait
/// runs out, or whose action is refused or fails, ends the queue there: the steps after it are not done.
/// <see cref="SettleMs"/> is how long the computer lets the screen settle after the last action before it reads the
/// screen for the result. With <see cref="Picture"/> the result brings a picture at <see cref="Side"/> and
/// <see cref="Quality"/>, as a look does, and points in later jobs are in its pixels.
/// </summary>
public sealed record LocalScreenQueueJob(
    [property: JsonPropertyName("run")] string Run,
    [property: JsonPropertyName("conversation")] string Conversation,
    [property: JsonPropertyName("window")] string Window,
    [property: JsonPropertyName("steps")] IReadOnlyList<LocalScreenQueueStep> Steps,
    [property: JsonPropertyName("bot")] string? Bot = null,
    [property: JsonPropertyName("settleMs"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    int? SettleMs = null,
    [property: JsonPropertyName("picture"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingDefault)]
    bool Picture = false,
    [property: JsonPropertyName("side"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    int? Side = null,
    [property: JsonPropertyName("quality"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    int? Quality = null);


/// <summary>
/// One step of a queue. <see cref="Do"/> is a word of <see cref="ScreenQueueActions"/>. <see cref="See"/> is text the
/// window's tree must show before the step acts and <see cref="Gone"/> text it must no longer show;
/// <see cref="WaitMs"/> is how long the computer waits for that before it ends the queue. <see cref="On"/> names the
/// element to act on by text of its line in the tree, found by the computer when the step fires; it stands in for
/// <see cref="Element"/>. A click takes an element or a point, <see cref="Button"/> and <see cref="Twice"/>; typing
/// takes <see cref="Text"/>; a key press takes <see cref="Keys"/>; a scroll takes <see cref="Direction"/> and
/// <see cref="Amount"/>; a touch takes <see cref="Strokes"/>; a wait takes <see cref="Ms"/>.
/// </summary>
public sealed record LocalScreenQueueStep(
    [property: JsonPropertyName("do")] string Do,
    [property: JsonPropertyName("see"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    string? See = null,
    [property: JsonPropertyName("gone"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    string? Gone = null,
    [property: JsonPropertyName("waitMs"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    int? WaitMs = null,
    [property: JsonPropertyName("on"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    string? On = null,
    [property: JsonPropertyName("element"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    string? Element = null,
    [property: JsonPropertyName("x"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    int? X = null,
    [property: JsonPropertyName("y"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    int? Y = null,
    [property: JsonPropertyName("button"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    string? Button = null,
    [property: JsonPropertyName("twice"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingDefault)]
    bool Twice = false,
    [property: JsonPropertyName("text"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    string? Text = null,
    [property: JsonPropertyName("keys"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    IReadOnlyList<string>? Keys = null,
    [property: JsonPropertyName("direction"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    string? Direction = null,
    [property: JsonPropertyName("amount"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    int? Amount = null,
    [property: JsonPropertyName("ms"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    int? Ms = null,
    [property: JsonPropertyName("strokes"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    IReadOnlyList<LocalScreenStroke>? Strokes = null);


/// <summary>
/// One finger of a touch: it goes down at the first of <see cref="Points"/> <see cref="StartMs"/> after the touch
/// begins, stays there <see cref="HoldMs"/>, passes through the rest over <see cref="Ms"/> and lifts. One point is a
/// press held for <see cref="Ms"/>. Fingers of one touch are down together, so two of them pinch or press two places
/// at once. A touch with more than one finger holds none of them still first.
/// </summary>
public sealed record LocalScreenStroke(
    [property: JsonPropertyName("points")] IReadOnlyList<LocalScreenPoint> Points,
    [property: JsonPropertyName("ms")] int Ms,
    [property: JsonPropertyName("startMs"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingDefault)]
    int StartMs = 0,
    [property: JsonPropertyName("holdMs"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingDefault)]
    int HoldMs = 0);


/// <summary>
/// A place a finger passes: the middle of an element (<see cref="Element"/>, or <see cref="On"/> by its text), a
/// point in the pixels of the window's last picture, or with neither the middle of the window. <see cref="Dx"/> and
/// <see cref="Dy"/> move it from there by that share of the window's shorter side, from -1 to 1, so a swipe or a
/// pinch needs no picture.
/// </summary>
public sealed record LocalScreenPoint(
    [property: JsonPropertyName("element"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    string? Element = null,
    [property: JsonPropertyName("on"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    string? On = null,
    [property: JsonPropertyName("x"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    int? X = null,
    [property: JsonPropertyName("y"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    int? Y = null,
    [property: JsonPropertyName("dx"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingDefault)]
    double Dx = 0,
    [property: JsonPropertyName("dy"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingDefault)]
    double Dy = 0);


/// <summary>
/// The result of a <c>screen_queue</c> job: how many steps were carried out, why the queue ended in a word of
/// <see cref="ScreenQueueStops"/>, the computer's sentence when it did not finish, <see cref="Reason"/> in a word of
/// <see cref="ConnectorRefusalCodes"/> where the refusal has one, and the window's tree read after the last action.
/// With a picture asked for, its size; the picture travels beside the result as a look's does.
/// </summary>
public sealed record LocalScreenQueueResult(
    [property: JsonPropertyName("ran")] int Ran,
    [property: JsonPropertyName("stop")] string Stop,
    [property: JsonPropertyName("note"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    string? Note = null,
    [property: JsonPropertyName("reason"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    string? Reason = null,
    [property: JsonPropertyName("tree"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    string? Tree = null,
    [property: JsonPropertyName("truncated"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingDefault)]
    bool Truncated = false,
    [property: JsonPropertyName("width"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    int? Width = null,
    [property: JsonPropertyName("height"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    int? Height = null);


/// <summary>What one step of a queue does.</summary>
public static class ScreenQueueActions
{
    #region Constants

    public const string Click = "click";

    public const string Touch = "touch";

    public const string Type = "type";

    public const string Key = "key";

    public const string Scroll = "scroll";

    public const string Wait = "wait";

    #endregion
}


/// <summary>Why a queue ended.</summary>
public static class ScreenQueueStops
{
    #region Constants

    /// <summary>Every step was carried out.</summary>
    public const string Done = "done";

    /// <summary>What a step watched for did not show within its wait.</summary>
    public const string Timeout = "timeout";

    /// <summary>More than one element fits the text a step named its element by.</summary>
    public const string Ambiguous = "ambiguous";

    /// <summary>The computer would not do a step, or the step failed.</summary>
    public const string Refused = "refused";

    #endregion
}


/// <summary>
/// The result of a <c>screen_look</c> job: the picture's size in pixels and the window's accessibility tree as text,
/// each actionable element with its id. The picture itself travels beside it, in the result request's
/// <c>picture</c>, and is never part of this.
/// </summary>
public sealed record LocalScreenLookResult(
    [property: JsonPropertyName("width")] int Width,
    [property: JsonPropertyName("height")] int Height,
    [property: JsonPropertyName("tree")] string? Tree = null);


/// <summary>
/// The result of a screen action. A refused action is not an error: <see cref="Done"/> is false and
/// <see cref="Note"/> is one sentence the bot can act on. <see cref="Reason"/> says why in a word of
/// <see cref="ConnectorRefusalCodes"/>, where the refusal has one.
/// </summary>
public sealed record LocalScreenActionResult(
    [property: JsonPropertyName("done")] bool Done,
    [property: JsonPropertyName("note")] string? Note = null,
    [property: JsonPropertyName("reason"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    string? Reason = null);


/// <summary>
/// An error result of any job: the connector's own sentence for the model, and why in a word of
/// <see cref="ConnectorRefusalCodes"/> where the refusal has one.
/// </summary>
public sealed record LocalJobError(
    [property: JsonPropertyName("error")] string Error,
    [property: JsonPropertyName("reason"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    string? Reason = null);


/// <summary>
/// Why a computer refused a screen job, as a fixed word the server may branch on without reading the sentence. The
/// sentence stays what a bot reads. A refusal with no code is one none of these covers, or comes from an older
/// computer that sends none.
/// </summary>
public static class ConnectorRefusalCodes
{
    #region Constants

    /// <summary>The person paused the screen, or took it back by using the window the bot was in.</summary>
    public const string Paused = "paused";

    /// <summary>
    /// Only the person can go on: an app needs their yes or they said no, the computer has no way to ask, the field is
    /// a password field or one the computer cannot tell, or the computer is locked.
    /// </summary>
    public const string NeedsPerson = "needs_person";

    /// <summary>A tree read found no accessibility tree in the window.</summary>
    public const string NoTree = "no_tree";

    #endregion
}
