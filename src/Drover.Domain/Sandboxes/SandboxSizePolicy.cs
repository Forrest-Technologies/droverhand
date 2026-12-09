namespace Drover.Domain.Sandboxes;

/// <summary>The cores and memory a sandbox is made with. A value is null where the provider cannot set it.</summary>
public sealed record SandboxSizeRequest(int? Cpu, int? MemoryMb);

/// <summary>
/// What sizes a server offers and whether a bot's size is allowed: the provider's capabilities, narrowed by the
/// deployment's ceilings. One place for the bot editor's list, the check when a bot is saved, and the check when its
/// sandbox is made, so the three cannot disagree.
/// </summary>
public static class SandboxSizePolicy
{
    #region Public Methods

    /// <summary>The named sizes this server offers: nothing when the provider can set neither cores nor memory.</summary>
    public static IReadOnlyList<SandboxSize> Offered(SandboxCapabilities? capabilities, int maxCpu, int maxMemoryMb) =>
        capabilities is { } provider && CanSetSize(provider)
            ? [.. SandboxSizes.Named.Where(size => size.Cpu <= maxCpu && size.MemoryMb <= maxMemoryMb)]
            : [];

    /// <summary>
    /// Why the bot's size is refused, in words for the bot's editor, or null when it is allowed (or when the bot has
    /// none, which is the image's own size). A server with no provider has nothing to narrow, so it only checks the form.
    /// </summary>
    public static string? FindProblem(SandboxSettings settings, SandboxCapabilities? capabilities, int maxCpu, int maxMemoryMb)
    {
        if (settings.Size is null)
        {
            return settings is { Cpu: null, MemoryMb: null } ? null : "Cores and memory are only for a custom size. Choose Custom, or clear them.";
        }

        if (capabilities is { } provider && !CanSetSize(provider))
        {
            return "This server's sandbox provider cannot set a sandbox's size. Set Size to Default.";
        }

        return settings.Size == SandboxSizes.Custom
            ? FindCustomProblem(settings, capabilities, maxCpu, maxMemoryMb)
            : FindNamedProblem(settings, capabilities, maxCpu, maxMemoryMb);
    }

    /// <summary>
    /// The size to make the owner's sandbox with, or null for the image's own size: when the bot has none, or when the
    /// server no longer allows the one it has (a ceiling was lowered, or the provider changed). Memory is left out
    /// where the provider cannot set it.
    /// </summary>
    public static SandboxSizeRequest? Resolve(SandboxSettings settings, SandboxCapabilities capabilities, int maxCpu, int maxMemoryMb)
    {
        if (settings.Size is null || FindProblem(settings, capabilities, maxCpu, maxMemoryMb) is not null)
        {
            return null;
        }

        var (cpu, memory) = settings.Size == SandboxSizes.Custom
            ? (settings.Cpu, settings.MemoryMb)
            : SandboxSizes.Find(settings.Size) is { } named ? (named.Cpu, named.MemoryMb) : (null, null);

        return new(
            capabilities.CpuAtCreate ? cpu : null,
            capabilities.MemoryAtCreate ? memory : null);
    }

    public static string LimitSentence(int maxCpu, int maxMemoryMb) =>
        $"This server allows a sandbox of at most {Words(maxCpu)} cores and {Words(maxMemoryMb)} MB of memory.";

    #endregion

    #region Private Methods

    private static bool CanSetSize(SandboxCapabilities capabilities) => capabilities.CpuAtCreate || capabilities.MemoryAtCreate;

    private static string? FindNamedProblem(SandboxSettings settings, SandboxCapabilities? capabilities, int maxCpu, int maxMemoryMb)
    {
        var offered = capabilities is null
            ? SandboxSizes.Named.Where(size => size.Cpu <= maxCpu && size.MemoryMb <= maxMemoryMb)
            : Offered(capabilities, maxCpu, maxMemoryMb);

        return offered.Any(size => size.Name == settings.Size) && settings is { Cpu: null, MemoryMb: null }
            ? null
            : "This server does not offer that sandbox size. Choose one from the list.";
    }

    private static string? FindCustomProblem(SandboxSettings settings, SandboxCapabilities? capabilities, int maxCpu, int maxMemoryMb)
    {
        if (settings.Cpu is not >= SandboxSizes.LeastCustomCpu)
        {
            return $"A custom size needs at least {SandboxSizes.LeastCustomCpu} core.";
        }

        if (settings.MemoryMb is < SandboxSizes.LeastCustomMemoryMb)
        {
            return $"A custom size needs at least {SandboxSizes.LeastCustomMemoryMb} MB of memory.";
        }

        if (settings.MemoryMb is not null && capabilities is { MemoryAtCreate: false })
        {
            return "This server's sandbox provider cannot set a sandbox's memory. Leave memory blank.";
        }

        return settings.Cpu > maxCpu || settings.MemoryMb > maxMemoryMb ? LimitSentence(maxCpu, maxMemoryMb) : null;
    }

    private static string Words(int most) => most == int.MaxValue ? "any number of" : most.ToString(CultureInfo.InvariantCulture);

    #endregion
}
