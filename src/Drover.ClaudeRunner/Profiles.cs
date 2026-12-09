namespace Drover.ClaudeRunner;

/// <summary>
/// The profiles on disk: one folder per profile, named by a random id the runner makes, holding the command line
/// tool's private configuration and nothing else. A caller names a profile only by its id, and an id that is not
/// exactly 32 lowercase hexadecimal characters is refused before any path is built, so no caller input becomes a path.
/// Every folder is mode 0700 and belongs to the runner's own non-root user.
/// </summary>
public sealed partial class Profiles(IOptions<RunnerOptions> options)
{
    #region Private Fields

    private const UnixFileMode OwnerOnly = UnixFileMode.UserRead | UnixFileMode.UserWrite | UnixFileMode.UserExecute;

    #endregion

    #region Public Methods

    /// <summary>A new random id: 128 bits, as 32 lowercase hexadecimal characters.</summary>
    public static string NewId() => Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(16));

    public static bool IsValidId(string? id) => id is not null && IdPattern().IsMatch(id);

    /// <summary>Makes the folder of a new profile, private to the runner's user. Throws when it already exists.</summary>
    public string Create(string id)
    {
        var path = PathOf(id);
        Directory.CreateDirectory(Root(), OwnerOnly);

        if (Directory.Exists(path))
        {
            throw new InvalidOperationException("A new profile's folder already exists.");
        }

        Directory.CreateDirectory(path, OwnerOnly);
        return path;
    }

    public bool Exists(string id) => IsValidId(id) && Directory.Exists(PathOf(id));

    /// <summary>Removes a profile's folder and all it holds. False when there was none.</summary>
    public bool Delete(string id)
    {
        if (!Exists(id))
        {
            return false;
        }

        Directory.Delete(PathOf(id), recursive: true);
        return true;
    }

    /// <summary>The folder of a profile. Throws for an id that is not one the runner could have made.</summary>
    public string PathOf(string id)
    {
        if (!IsValidId(id))
        {
            throw new ArgumentException("Not a profile id.", nameof(id));
        }

        return Path.Join(Root(), id);
    }

    #endregion

    #region Private Methods

    private string Root() => Path.GetFullPath(options.Value.ProfilesPath);

    [GeneratedRegex(@"^[0-9a-f]{32}\z", RegexOptions.CultureInvariant)]
    private static partial Regex IdPattern();

    #endregion
}
