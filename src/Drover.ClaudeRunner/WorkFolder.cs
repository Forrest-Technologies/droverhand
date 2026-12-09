namespace Drover.ClaudeRunner;

/// <summary>An empty folder of its own for one command, private to the runner's user, removed when disposed.</summary>
public sealed class WorkFolder : IDisposable
{
    #region Constructors

    private WorkFolder(string path) => Path = path;

    #endregion

    #region Properties

    public string Path { get; }

    #endregion

    #region Public Methods

    public static WorkFolder Create(string root)
    {
        const UnixFileMode OwnerOnly = UnixFileMode.UserRead | UnixFileMode.UserWrite | UnixFileMode.UserExecute;
        var full = System.IO.Path.GetFullPath(root);
        Directory.CreateDirectory(full, OwnerOnly);
        var path = System.IO.Path.Join(full, Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(16)));
        Directory.CreateDirectory(path, OwnerOnly);
        return new WorkFolder(path);
    }

    #endregion

    #region Interface Implementations

    public void Dispose()
    {
        if (Directory.Exists(Path))
        {
            Directory.Delete(Path, recursive: true);
        }
    }

    #endregion
}
