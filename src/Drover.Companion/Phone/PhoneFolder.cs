namespace Drover.Companion.Phone;

/// <summary>
/// The one folder the person offered on this phone: the address of the tree the system's folder picker returned, and
/// the name it showed for it. The address is the system's own and only the system's picker makes one, so the
/// companion cannot reach a folder the person did not pick. It is never sent to the server: the server is told the name.
/// </summary>
public sealed record PhoneFolder(
    [property: JsonPropertyName("tree")] string Tree,
    [property: JsonPropertyName("name")] string Name);


/// <summary>
/// Keeps <see cref="PhoneFolder"/> in a file in the companion's own storage. A file that is missing or cannot be read
/// offers no folder, never one the person did not pick.
/// </summary>
public sealed class PhoneFolderFile(string file, ILogger logger)
{
    #region Public Methods

    /// <summary>The folder kept, or null when none is kept or the file cannot be read.</summary>
    public PhoneFolder? Read()
    {
        try
        {
            return File.Exists(file) && JsonSerializer.Deserialize<PhoneFolder>(File.ReadAllText(file)) is { Tree.Length: > 0 } folder
                ? folder
                : null;
        }
        catch (Exception unreadable) when (unreadable is IOException or JsonException or UnauthorizedAccessException)
        {
            logger.LogWarning(unreadable, "The offered folder could not be read, so no folder is offered.");
            return null;
        }
    }

    /// <summary>False when the folder could not be kept, so none is offered after a restart.</summary>
    public bool Write(PhoneFolder folder)
    {
        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(file))!);
            File.WriteAllText(file, JsonSerializer.Serialize(folder));
            return true;
        }
        catch (Exception unwritable) when (unwritable is IOException or UnauthorizedAccessException)
        {
            logger.LogWarning(unwritable, "The offered folder could not be saved.");
            return false;
        }
    }

    /// <summary>Forgets the folder. False when the file could not be removed.</summary>
    public bool Clear()
    {
        try
        {
            File.Delete(file);
            return true;
        }
        catch (Exception unremovable) when (unremovable is IOException or UnauthorizedAccessException)
        {
            logger.LogWarning(unremovable, "The offered folder could not be forgotten.");
            return false;
        }
    }

    #endregion
}
