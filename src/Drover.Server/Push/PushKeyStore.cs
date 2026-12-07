namespace Drover.Server.Push;

/// <summary>
/// The server's Web Push key pair. It belongs to the whole server, not to a space: a browser holds one subscription
/// per site, made with this public key, whatever space its person works in. So it is not a space secret in the vault.
/// It is made at first start, encrypted with the key ring's Data Protection keys, and kept beside the key ring, so the
/// same backup holds both and a database dump alone never reveals it. A file that exists is never replaced: a new pair
/// would silently cut off every device that subscribed with the old one. One that cannot be read turns push off and
/// says why; it is never made again behind the operator's back.
/// </summary>
public sealed class PushKeyStore(string keyRingPath, IDataProtectionProvider protection, ILogger<PushKeyStore> logger)
{
    #region Private Fields

    public const string FileName = "web-push-keys";

    private const string Purpose = "Drover.Push.WebPushKeys.v1";

    private const int ReadAttempts = 50;

    private const int ReadPauseMilliseconds = 10;

    #endregion

    #region Properties

    public string FilePath => Path.Combine(keyRingPath, FileName);

    #endregion

    #region Public Methods

    /// <summary>
    /// The stored pair, or a new one stored now; or, when the stored pair cannot be read, push off with the reason.
    /// <paramref name="subject"/> is the contact push services see.
    /// </summary>
    public PushAvailability Open(string subject)
    {
        var protector = protection.CreateProtector(Purpose);

        if (!File.Exists(FilePath))
        {
            try
            {
                TryCreate(protector, subject);
            }
            catch (Exception exception) when (exception is IOException or UnauthorizedAccessException)
            {
                logger.LogError(exception, "The server cannot write its Web Push keys to {Folder}; notifications are off", keyRingPath);
                return PushAvailability.Off(
                    $"Notifications are off: the server cannot write its Web Push keys to {keyRingPath}. Make that folder writable by the server, then start it again.");
            }
        }

        return Read(protector, subject);
    }

    #endregion

    #region Private Methods

    /// <summary>
    /// Creates the file only if it is not there yet, and writes the new pair into that one file. A file created
    /// exclusively is the insert that decides the winner: when another server process got there first, this attempt
    /// fails at the create and the caller reads the stored pair, so two servers never hold different pairs.
    /// </summary>
    private void TryCreate(IDataProtector protector, string subject)
    {
        var keys = WebPushKeys.Generate(subject);
        var stored = Encoding.UTF8.GetBytes(protector.Protect(JsonSerializer.Serialize(new StoredKeys(keys.PublicKey, keys.PrivateKey))));
        var options = new FileStreamOptions
        {
            Mode = FileMode.CreateNew,
            Access = FileAccess.Write,
            Share = FileShare.None,
        };

        if (!OperatingSystem.IsWindows())
        {
            options.UnixCreateMode = UnixFileMode.UserRead | UnixFileMode.UserWrite;
        }

        var created = false;
        try
        {
            using (var writer = new FileStream(FilePath, options))
            {
                created = true;
                writer.Write(stored, 0, stored.Length);
                writer.Flush(flushToDisk: true);
            }

            logger.LogInformation("Made the server's Web Push key pair");
        }
        catch (IOException exception) when (!created && File.Exists(FilePath))
        {
            logger.LogInformation(exception, "Another server process made the Web Push key pair first; using it");
        }
    }

    /// <summary>
    /// Reads the stored pair while another process may still be writing the one it created. A writer holds the file
    /// exclusively until it is complete, so a reader waits for that and then sees the whole pair.
    /// </summary>
    private PushAvailability Read(IDataProtector protector, string subject)
    {
        for (var attempt = 1; ; attempt++)
        {
            try
            {
                var stored = JsonSerializer.Deserialize<StoredKeys>(protector.Unprotect(File.ReadAllText(FilePath)))
                    ?? throw new InvalidDataException($"{FileName} is empty.");
                return PushAvailability.On(new WebPushKeys { PublicKey = stored.PublicKey, PrivateKey = stored.PrivateKey, Subject = subject });
            }
            catch (Exception exception) when (attempt < ReadAttempts && IsReadFailure(exception))
            {
                logger.LogDebug(exception, "The server's Web Push keys are not ready to read yet; reading again");
                Thread.Sleep(ReadPauseMilliseconds);
            }
            catch (Exception exception) when (IsReadFailure(exception))
            {
                logger.LogError(exception, "The server's Web Push keys at {Path} cannot be read; notifications are off", FilePath);
                return PushAvailability.Off(
                    $"Notifications are off: {FilePath} cannot be read with the current key ring. Restore the key ring it was made with, or delete the file to make a new pair, after which every device has to turn notifications on again.");
            }
        }
    }

    private static bool IsReadFailure(Exception exception) =>
        exception is CryptographicException or JsonException or InvalidDataException or IOException;

    #endregion

    #region Stored Form

    private sealed record StoredKeys(string PublicKey, string PrivateKey);

    #endregion
}
