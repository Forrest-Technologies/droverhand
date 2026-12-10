namespace Drover.Connector;

/// <summary>
/// Keeps the connector's credential in one file only the person's own account can read: created with mode 0600 on
/// Linux and macOS, and with an access list for the current user alone on Windows. A file others can read is refused.
/// </summary>
public sealed class FileTokenStore(string path) : IConnectorTokenStore
{
    #region Constants

    private const UnixFileMode OwnerOnly = UnixFileMode.UserRead | UnixFileMode.UserWrite;

    private const UnixFileMode OthersCanReach =
        UnixFileMode.GroupRead | UnixFileMode.GroupWrite | UnixFileMode.GroupExecute
        | UnixFileMode.OtherRead | UnixFileMode.OtherWrite | UnixFileMode.OtherExecute;

    private static readonly JsonSerializerOptions json = new(JsonSerializerOptions.Web) { WriteIndented = true };

    #endregion

    #region Properties

    public string Path => path;

    #endregion

    #region Interface Implementations

    public async Task<ConnectorCredential?> Load(CancellationToken cancellationToken)
    {
        if (!File.Exists(path))
        {
            return null;
        }

        if (!OperatingSystem.IsWindows() && (File.GetUnixFileMode(path) & OthersCanReach) != 0)
        {
            throw new ConnectorRefusedException(
                $"Other people on this computer can read {path}. Run: chmod 600 \"{path}\", then start the connector again.");
        }

        await using var stream = File.OpenRead(path);
        return await JsonSerializer.DeserializeAsync<ConnectorCredential>(stream, json, cancellationToken);
    }

    public async Task Save(ConnectorCredential credential, CancellationToken cancellationToken)
    {
        Directory.CreateDirectory(System.IO.Path.GetDirectoryName(System.IO.Path.GetFullPath(path))!);
        var temporary = $"{path}.new";
        File.Delete(temporary);

        await using (var stream = Create(temporary))
        {
            await JsonSerializer.SerializeAsync(stream, credential, json, cancellationToken);
        }

        File.Move(temporary, path, overwrite: true);
    }

    public Task Delete(CancellationToken cancellationToken)
    {
        File.Delete(path);
        return Task.CompletedTask;
    }

    #endregion

    #region Private Methods

    private static FileStream Create(string file)
    {
        if (OperatingSystem.IsWindows())
        {
            return CreateForCurrentUser(file);
        }

        return new FileStream(file, new FileStreamOptions
        {
            Mode = FileMode.CreateNew,
            Access = FileAccess.Write,
            Share = FileShare.None,
            UnixCreateMode = OwnerOnly,
        });
    }

    [SupportedOSPlatform("windows")]
    private static FileStream CreateForCurrentUser(string file)
    {
        var security = new FileSecurity();
        security.SetAccessRuleProtection(isProtected: true, preserveInheritance: false);
        var user = WindowsIdentity.GetCurrent().User ?? throw new ConnectorRefusedException("The current Windows account could not be read.");
        security.AddAccessRule(new FileSystemAccessRule(user, FileSystemRights.FullControl, AccessControlType.Allow));
        return new FileInfo(file).Create(FileMode.CreateNew, FileSystemRights.Write, FileShare.None, 4096, FileOptions.None, security);
    }

    #endregion
}
