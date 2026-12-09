namespace Drover.Domain.Bots;

public sealed record SandboxSettings
{
    #region Properties

    public NetworkAccess Network { get; init; } = NetworkAccess.Off;

    public IReadOnlyList<string> AllowedHosts { get; init; } = [];

    public int? IdleTimeoutMinutes { get; init; }

    /// <summary>
    /// The sandbox has a screen the bot can see and drive with the computer tools. It is chosen when the sandbox is
    /// made, so changing it replaces the bot's sandbox on its next use.
    /// </summary>
    public bool Desktop { get; init; }

    /// <summary>
    /// The model that reads the screen for the bot, or null for the bot's own model. With one set, a screenshot reaches
    /// the bot as a description in words and never as a picture.
    /// </summary>
    public ScreenReader? ScreenReader { get; init; }

    /// <summary>
    /// The size of the bot's sandbox: <c>small</c>, <c>standard</c>, <c>large</c> or <c>custom</c> (see
    /// <see cref="Sandboxes.SandboxSizes"/>). Null is the image's own size. It applies when the sandbox is next made,
    /// so saving a new size leaves the running sandbox and its files alone.
    /// </summary>
    public string? Size { get; init; }

    /// <summary>The cores of a <c>custom</c> size, a whole number of at least 1. Null for any other size.</summary>
    public int? Cpu { get; init; }

    /// <summary>The memory in MB of a <c>custom</c> size, at least 256, where the provider can set memory. Null otherwise.</summary>
    public int? MemoryMb { get; init; }

    #endregion
}
