namespace Drover.Native.Platform;

/// <summary>
/// The pinned screen driver on this computer. The first time the person turns "Let bots use this screen" on, the
/// package is fetched from the address the pin names, its SHA-256 is checked, and only the program files the pin lists
/// are taken out of it, each checked against its own SHA-256, into the app's own data folder. Before every start each
/// of those files is hashed again, and one that differs is removed and never started. No install script runs, and
/// nothing is fetched from an address the pin does not name.
/// </summary>
/// <param name="pin">The version this build runs.</param>
/// <param name="system">This computer as the pin names it, or null where the driver has no package.</param>
/// <param name="folder">The folder of the app's own data the driver is kept in.</param>
/// <param name="http">Makes the client the package is fetched with.</param>
/// <param name="logger">Where a refused file is written, by its name and never its content.</param>
internal sealed class DriverStore(DriverPin pin, string? system, string folder, Func<HttpClient> http, ILogger logger)
{
    #region Constants

    /// <summary>The name of the HTTP client the package is fetched with: one of its own, with no cookie and no credential of this app.</summary>
    public const string HttpClient = "screen-driver";

    public const string FetchFailedSentence =
        "The screen driver could not be downloaded. Check this computer's connection, then turn \"Let bots use this screen\" off and on.";

    public const string WrongFileSentence =
        "The screen driver on this computer is not the file Drover expects, so it was not started. Turn \"Let bots use this screen\" off and on to fetch it again.";

    /// <summary>The longest a package may take to arrive.</summary>
    public static readonly TimeSpan FetchLimit = TimeSpan.FromMinutes(10);

    #endregion

    #region Properties

    /// <summary>The folder "Let bots use this screen" keeps the driver in, in the app's own data folder.</summary>
    public static string DefaultFolder => System.IO.Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Drover", "Screen", "driver");

    /// <summary>The package for this computer, or null where the driver has none.</summary>
    public DriverArtifact? Artifact => pin.For(system);

    /// <summary>The folder this version's program files are kept in.</summary>
    public string VersionFolder => System.IO.Path.Combine(folder, pin.Version);

    #endregion

    #region Public Methods

    /// <summary>
    /// The path of the program to start, after every program file was found to be the pinned one. Files that are
    /// missing are fetched first. A file that is not the pinned one is removed, and the start is refused in words.
    /// </summary>
    public async Task<string> Ready(CancellationToken cancellationToken)
    {
        var artifact = Artifact ?? throw new ScreenStartException(DesktopScreen.StartFailedSentence);

        if (artifact.Files.Any(file => !File.Exists(Kept(file))))
        {
            await Fetch(artifact, cancellationToken);
        }

        foreach (var file in artifact.Files)
        {
            if (!await IsPinned(Kept(file), file.Sha256, file.Size, cancellationToken))
            {
                logger.LogWarning("The screen driver's file {File} is not the pinned one, so it was removed and nothing was started.", file.Name);
                Forget(artifact);
                throw new ScreenStartException(WrongFileSentence);
            }
        }

        return Kept(artifact.Files.Single(file => string.Equals(file.Path, artifact.Run, StringComparison.Ordinal)));
    }

    #endregion

    #region Fetching

    private async Task Fetch(DriverArtifact artifact, CancellationToken cancellationToken)
    {
        Directory.CreateDirectory(VersionFolder);
        var package = System.IO.Path.Combine(VersionFolder, $"package-{Guid.CreateVersion7():N}.tmp");

        try
        {
            await Download(artifact, package, cancellationToken);

            if (!await IsPinned(package, artifact.Sha256, artifact.Size, cancellationToken))
            {
                logger.LogWarning("The screen driver's package is not the pinned one, so nothing was taken out of it.");
                throw new ScreenStartException(FetchFailedSentence);
            }

            await TakeOut(artifact, package, cancellationToken);
        }
        finally
        {
            File.Delete(package);
        }
    }

    /// <summary>Writes the package to a file, and stops as soon as it is longer than the pinned one.</summary>
    private async Task Download(DriverArtifact artifact, string package, CancellationToken cancellationToken)
    {
        using var limit = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        limit.CancelAfter(FetchLimit);

        try
        {
            using var client = http();
            using var response = await client.GetAsync(artifact.Url, HttpCompletionOption.ResponseHeadersRead, limit.Token);
            response.EnsureSuccessStatusCode();

            await using var from = await response.Content.ReadAsStreamAsync(limit.Token);
            await using var to = new FileStream(package, FileMode.CreateNew, FileAccess.Write, FileShare.None);
            var buffer = new byte[81920];
            long written = 0;

            while (await from.ReadAsync(buffer, limit.Token) is > 0 and var read)
            {
                written += read;

                if (written > artifact.Size)
                {
                    throw new InvalidDataException("The package is longer than the pinned one.");
                }

                await to.WriteAsync(buffer.AsMemory(0, read), limit.Token);
            }
        }
        catch (Exception failure) when (failure is HttpRequestException or IOException or InvalidDataException
            || (failure is OperationCanceledException && !cancellationToken.IsCancellationRequested))
        {
            logger.LogWarning("The screen driver's package could not be downloaded: {Failure}", failure.GetType().Name);
            throw new ScreenStartException(FetchFailedSentence);
        }
    }

    /// <summary>Takes only the pinned program files out of the package, each to a file that replaces the kept one once it is whole.</summary>
    private async Task TakeOut(DriverArtifact artifact, string package, CancellationToken cancellationToken)
    {
        await using var archive = await ZipFile.OpenReadAsync(package, cancellationToken);

        foreach (var file in artifact.Files)
        {
            var entry = archive.GetEntry(file.Path);

            if (entry is null || entry.Length != file.Size)
            {
                logger.LogWarning("The screen driver's package does not hold {File} as pinned.", file.Name);
                throw new ScreenStartException(FetchFailedSentence);
            }

            var taken = $"{Kept(file)}.{Guid.CreateVersion7():N}.tmp";

            try
            {
                await using (var from = await entry.OpenAsync(cancellationToken))
                await using (var to = new FileStream(taken, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                {
                    await from.CopyToAsync(to, cancellationToken);
                }

                if (!OperatingSystem.IsWindows())
                {
                    File.SetUnixFileMode(taken, UnixFileMode.UserRead | UnixFileMode.UserWrite | UnixFileMode.UserExecute);
                }

                File.Move(taken, Kept(file), overwrite: true);
            }
            finally
            {
                File.Delete(taken);
            }
        }
    }

    #endregion

    #region The Kept Files

    private string Kept(DriverFile file) => System.IO.Path.Combine(VersionFolder, file.Name);

    private void Forget(DriverArtifact artifact)
    {
        foreach (var file in artifact.Files)
        {
            try
            {
                File.Delete(Kept(file));
            }
            catch (Exception held) when (held is IOException or UnauthorizedAccessException)
            {
                logger.LogWarning("The screen driver's file {File} could not be removed: {Failure}", file.Name, held.GetType().Name);
            }
        }
    }

    private async Task<bool> IsPinned(string path, string sha256, long size, CancellationToken cancellationToken)
    {
        try
        {
            await using var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read, 81920, useAsync: true);

            if (stream.Length != size)
            {
                return false;
            }

            var hash = await SHA256.HashDataAsync(stream, cancellationToken);
            return CryptographicOperations.FixedTimeEquals(hash, Convert.FromHexString(sha256));
        }
        catch (Exception unreadable) when (unreadable is IOException or UnauthorizedAccessException)
        {
            logger.LogWarning("A file of the screen driver could not be read to check it: {Failure}", unreadable.GetType().Name);
            return false;
        }
    }

    #endregion
}


/// <summary>
/// The screen could not be started, for a reason the person can act on. Its message is one of this app's own fixed
/// sentences and is shown on the card; it never holds what the driver or the system said.
/// </summary>
internal sealed class ScreenStartException(string sentence) : Exception(sentence);
