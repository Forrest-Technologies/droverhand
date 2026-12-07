namespace Drover.Contracts.Bots;

/// <summary>The largest edge in pixels a bot picture is drawn at, so a cleaned copy stays small.</summary>
public static class BotPicture
{
    public const int Edge = 256;
}

/// <summary>What the bot editor can offer for generated looks.</summary>
public sealed record BotLookOffer(bool GenerationAllowed, bool HasImageModel, int MaxOptions, long MaxFileBytes)
{
    public IReadOnlyList<BotLookModel> ImageModels { get; init; } = [];

    public IReadOnlyList<BotLookProvider> Providers { get; init; } = [];
}

/// <summary>An available image model, in automatic preference order.</summary>
public sealed record BotLookModel(Guid ConnectionId, string Model, string DisplayName, string ConnectionName)
{
    /// <summary>
    /// Whether this model draws the character of a picture it is given. One that does not can still draw an animated
    /// look from a description, and can only move a picture, not give it expressions.
    /// </summary>
    public bool KeepsPicture { get; init; }
}

/// <summary>An offered provider with an image adapter.</summary>
public sealed record BotLookProvider(string Kind, string DisplayName);

/// <summary>
/// A request for transient square options. No option is stored until the person chooses one and saves.
/// </summary>
public sealed record GenerateBotLookRequest(string Description, int Count)
{
    public Guid? ConnectionId { get; init; }

    public string? Model { get; init; }

    /// <summary>
    /// True requests a transparent background, false uses the background from the description, and null
    /// preserves the original best-effort cutout.
    /// </summary>
    public bool? TransparentBackground { get; init; }
}

/// <summary>One generated picture returned only in the response, never kept by the server.</summary>
public sealed record GeneratedBotLookOption(string Name, string MediaType, string Data)
{
    public string? Note { get; init; }
}

/// <summary>The transient options for one bot look request.</summary>
public sealed record GeneratedBotLookOptions(IReadOnlyList<GeneratedBotLookOption> Options);

/// <summary>
/// The states a bot's animated look may hold. The seven run states are required in every sheet. An expression
/// state is optional and falls back to the run state it shares a face with.
/// </summary>
public static class BotLookStates
{
    #region Constants

    public const string Rest = "Rest";

    public const string Thinking = "Thinking";

    public const string Writing = "Writing";

    public const string Tool = "Tool";

    public const string Waiting = "Waiting";

    public const string Idle = "Idle";

    public const string Failed = "Failed";

    public const string Talking = "Talking";

    public const string Yes = "Yes";

    public const string No = "No";

    public const string Excited = "Excited";

    public const string Curious = "Curious";

    public const string Sorry = "Sorry";

    #endregion

    #region Properties

    public static IReadOnlyList<string> Run { get; } = [Rest, Thinking, Writing, Tool, Waiting, Idle, Failed];

    public static IReadOnlyList<string> Expressions { get; } = [Talking, Yes, No, Excited, Curious, Sorry];

    public static IReadOnlyList<string> All { get; } = [.. Run, .. Expressions];

    #endregion

    #region Public Methods

    /// <summary>The state whose frames a missing expression state shows.</summary>
    public static string Fallback(string state) => state switch
    {
        Talking => Writing,
        Yes or No or Excited or Curious or Sorry => Rest,
        _ => state,
    };

    /// <summary>The known state a sheet named, in the spelling the rest of the server uses.</summary>
    public static string? Read(string state) =>
        All.FirstOrDefault(known => string.Equals(known, state, StringComparison.OrdinalIgnoreCase));

    public static string FallbackFor(string state) => Fallback(Read(state) ?? state);

    #endregion
}

/// <summary>The frame size and the keys of every state's motion in one sprite sheet.</summary>
public sealed record SpriteSheetBody(
    int FrameWidth,
    int FrameHeight,
    IReadOnlyDictionary<string, IReadOnlyList<SpriteFrameBody>> States);

/// <summary>
/// One key of a state's motion: the pose shown, by its place in the grid, where the character is, and how long it
/// takes to reach the next key. X and Y are shares of the frame's edge, Y growing downward. Turn is in degrees about
/// the middle of the frame's bottom edge. A zoom of 1, or one left out, is the pose at its own size.
/// </summary>
public sealed record SpriteFrameBody(int Frame, int Milliseconds, float X = 0, float Y = 0, float Turn = 0, float Zoom = 1);

/// <summary>
/// Asks the server to make an animated look. With a picture, the look is that picture's character: one returned by
/// the picture options, or one already in the bot's space. With only a description, the server draws the character
/// too. The image model is the one named, or the automatic choice when left out. The work runs on the server and
/// goes on when the page is closed. Nothing changes the bot until the finished look is accepted.
/// </summary>
public sealed record StartLookJobRequest(string? Description, string? Picture, Guid? PictureFileId)
{
    public Guid? ConnectionId { get; init; }

    public string? Model { get; init; }
}

/// <summary>Where a look job stands.</summary>
public static class LookJobStatuses
{
    public const string Working = "Working";

    public const string Ready = "Ready";

    public const string Failed = "Failed";
}

/// <summary>The steps of a look job, in the order they run.</summary>
public static class LookJobSteps
{
    #region Constants

    public const string Waiting = "Waiting";

    public const string Drawing = "Drawing";

    public const string CuttingOut = "CuttingOut";

    public const string Building = "Building";

    #endregion

    #region Properties

    public static IReadOnlyList<string> All { get; } = [Waiting, Drawing, CuttingOut, Building];

    #endregion
}

/// <summary>
/// One bot's look job as the server holds it. While it is working, <see cref="Step"/> says what the server is doing.
/// When it is ready, the sheet is a stored file the page plays as a preview. A failed job says why in a sentence.
/// </summary>
public sealed record LookJobBody(Guid Id, string Status, string Step, DateTimeOffset StartedAt)
{
    /// <summary>Why the job failed, in a sentence a person can act on.</summary>
    public string? Problem { get; init; }

    /// <summary>Something the person should know about a finished look, such as that it only moves the picture.</summary>
    public string? Note { get; init; }

    public Guid? SheetFileId { get; init; }

    public SpriteSheetBody? Sheet { get; init; }

    /// <summary>The still picture that goes with the sheet: its resting frame.</summary>
    public Guid? PictureFileId { get; init; }
}
