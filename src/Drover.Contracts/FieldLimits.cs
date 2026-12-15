namespace Drover.Contracts;

/// <summary>
/// The longest text the server takes for a field a person types into. The server's validators read these, and each
/// client sets the same number on the field, so a person is stopped while typing instead of after sending.
/// </summary>
public static class FieldLimits
{
    #region Private Fields

    /// <summary>A bot's name, and an extension's name, which is checked as one.</summary>
    public const int BotName = 200;

    /// <summary>A bot's handle, the name other bots and people address it by.</summary>
    public const int BotHandle = 100;

    /// <summary>What a bot or an extension is for.</summary>
    public const int BotDescription = 2_000;

    /// <summary>The name of a model a bot thinks with.</summary>
    public const int ModelName = 200;

    /// <summary>What a person calls a tool server.</summary>
    public const int ToolServerName = 200;

    /// <summary>The name of the header a tool server reads its key from.</summary>
    public const int HeaderName = 100;

    /// <summary>The API key for a space’s live avatar connection.</summary>
    public const int AvatarApiKey = 1_024;

    public const int TalkingAvatarId = 100;

    /// <summary>A project's name, the work area a space groups conversations under.</summary>
    public const int ProjectName = 200;

    /// <summary>What a project is for, the instructions every conversation in it reads.</summary>
    public const int ProjectDescription = 500;

    public const int ProjectInstructions = 32_000;

    /// <summary>The name of one block of a space's instructions, as the run's activity and the editor show it.</summary>
    public const int InstructionBlockName = 100;

    /// <summary>The text of one block of a space's instructions.</summary>
    public const int InstructionBlock = 8_000;

    /// <summary>All the blocks of one space's instructions together, enabled or not.</summary>
    public const int SpaceInstructions = 32_000;

    /// <summary>How many blocks one space's instructions may have.</summary>
    public const int InstructionBlocks = 20;

    /// <summary>A person's output style, and a space's default style for members who have none.</summary>
    public const int OutputStyle = 4_000;

    /// <summary>A person's display name.</summary>
    public const int DisplayName = 200;

    /// <summary>A shell command run in a bot's sandbox.</summary>
    public const int SandboxCommand = 4_000;

    /// <summary>The text or password typed into a sandbox's desktop at once.</summary>
    public const int TypedText = 2_000;

    /// <summary>A currency code, as a price of a model is written in: three letters.</summary>
    public const int CurrencyCode = 3;

    #endregion
}
