namespace Drover.Native.Platform;

/// <summary>
/// The one version of the screen driver this build runs, read from <c>driver.json</c> beside this file: where each
/// system's package is fetched from, the SHA-256 of the package and of every program file taken out of it, how the
/// driver is started, and the switches its environment is given. Raising the pin is a pull request that changes that
/// file (docs/architecture/22-your-own-computer.md, "The driver").
/// </summary>
internal sealed record DriverPin(
    [property: JsonPropertyName("name")] string Name,
    [property: JsonPropertyName("version")] string Version,
    [property: JsonPropertyName("arguments")] IReadOnlyList<string> Arguments,
    [property: JsonPropertyName("environment")] IReadOnlyDictionary<string, string> Environment,
    [property: JsonPropertyName("artifacts")] IReadOnlyDictionary<string, DriverArtifact> Artifacts)
{
    #region Constants

    public const string ResourceName = "Drover.Native.ScreenDriver.json";

    #endregion

    #region Properties

    /// <summary>
    /// This computer as the pin names it: <c>windows-x64</c>, <c>windows-arm64</c>, <c>macos</c>, <c>linux-x64</c> or
    /// <c>linux-arm64</c>. Null for a system or a processor the driver has no package for.
    /// </summary>
    public static string? ThisSystem => (OperatingSystem.IsWindows(), OperatingSystem.IsMacOS(), OperatingSystem.IsLinux(), RuntimeInformation.OSArchitecture) switch
    {
        (true, _, _, Architecture.X64) => "windows-x64",
        (true, _, _, Architecture.Arm64) => "windows-arm64",
        (_, true, _, Architecture.X64 or Architecture.Arm64) => "macos",
        (_, _, true, Architecture.X64) => "linux-x64",
        (_, _, true, Architecture.Arm64) => "linux-arm64",
        _ => null,
    };

    #endregion

    #region Public Methods

    /// <summary>The pin this build was made with.</summary>
    public static DriverPin Read()
    {
        using var stream = typeof(DriverPin).Assembly.GetManifestResourceStream(ResourceName)
            ?? throw new InvalidOperationException("This build carries no pin for the screen driver.");
        return Read(stream);
    }

    /// <summary>A pin from its JSON. A pin that is not whole is refused, so a broken file never starts anything.</summary>
    public static DriverPin Read(Stream json)
    {
        var pin = JsonSerializer.Deserialize<DriverPin>(json);

        if (pin is not { Name.Length: > 0, Version.Length: > 0, Arguments: not null, Environment: not null, Artifacts: not null }
            || pin.Artifacts.Values.Any(artifact => !artifact.IsWhole))
        {
            throw new InvalidOperationException("The pin for the screen driver is not whole.");
        }

        return pin;
    }

    /// <summary>The package for a system as <see cref="ThisSystem"/> names it, or null when the pin has none.</summary>
    public DriverArtifact? For(string? system) => system is null ? null : Artifacts.GetValueOrDefault(system);

    #endregion
}


/// <summary>
/// One system's package of the driver: where it is fetched from, its size and SHA-256, the program files taken out of
/// it, and which of them is started.
/// </summary>
internal sealed record DriverArtifact(
    [property: JsonPropertyName("url")] Uri Url,
    [property: JsonPropertyName("sha256")] string Sha256,
    [property: JsonPropertyName("size")] long Size,
    [property: JsonPropertyName("run")] string Run,
    [property: JsonPropertyName("files")] IReadOnlyList<DriverFile> Files)
{
    #region Properties

    /// <summary>True when every part is there: a secure address, sizes, hashes, and a program to start among the files.</summary>
    [JsonIgnore]
    public bool IsWhole =>
        Url is { IsAbsoluteUri: true, Scheme: "https" }
        && IsHash(Sha256)
        && Size > 0
        && Files is { Count: > 0 }
        && Files.All(file => file is { Path.Length: > 0, Size: > 0 } && IsHash(file.Sha256))
        && Files.Any(file => string.Equals(file.Path, Run, StringComparison.Ordinal));

    #endregion

    #region Private Methods

    private static bool IsHash(string? hash) => hash is { Length: 64 } && hash.All(char.IsAsciiHexDigitLower);

    #endregion
}


/// <summary>A program file inside a package: its path there, its size and its SHA-256.</summary>
internal sealed record DriverFile(
    [property: JsonPropertyName("path")] string Path,
    [property: JsonPropertyName("sha256")] string Sha256,
    [property: JsonPropertyName("size")] long Size)
{
    #region Properties

    /// <summary>The file's own name, which is what it is kept under on this computer.</summary>
    [JsonIgnore]
    public string Name => Path[(Path.LastIndexOf('/') + 1)..];

    #endregion
}
