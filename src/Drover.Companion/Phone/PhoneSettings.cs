namespace Drover.Companion.Phone;

/// <summary>
/// The person's three switches on this phone, as its screen words them. Each is theirs alone: nothing the server
/// sends reads or sets one. The defaults are the careful ones: the phone asks before a bot takes it over in a
/// conversation, password and money apps stay refused, and a touch pauses. <c>AllowEveryApp</c> is full auto: no
/// question before a bot takes over.
/// </summary>
public sealed record PhoneSwitches(
    [property: JsonPropertyName("allowEveryApp")] bool AllowEveryApp = false,
    [property: JsonPropertyName("allowGuardedApps")] bool AllowGuardedApps = false,
    [property: JsonPropertyName("pauseOnTouch")] bool PauseOnTouch = true)
{
    #region Properties

    /// <summary>
    /// The first two switches as the choices <see cref="ScreenJobs"/> checks by, which is the only way they reach a
    /// check. A phone asks once per conversation for the whole screen, not for each app. A phone has no switch for the refused keys or the refused text, so those stay refused, and on Android
    /// turning the refused apps off lifts only the ones that keep secrets or money
    /// (<see cref="ScreenLimits.PersonMayLift"/>). The third switch is the companion's own.
    /// </summary>
    [JsonIgnore]
    public ScreenChoices Choices => ScreenChoices.Safe with { AskForEachApp = !AllowEveryApp, RefuseApps = !AllowGuardedApps, AskOnceForTheScreen = true };

    #endregion
}


/// <summary>
/// Keeps <see cref="PhoneSwitches"/> in a file in the companion's own storage. A file that is missing or cannot be
/// read gives the careful defaults, never a looser setting.
/// </summary>
public sealed class PhoneSettings(string file, ILogger logger)
{
    #region Public Methods

    public PhoneSwitches Read()
    {
        try
        {
            return File.Exists(file) ? JsonSerializer.Deserialize<PhoneSwitches>(File.ReadAllText(file)) ?? new PhoneSwitches() : new PhoneSwitches();
        }
        catch (Exception unreadable) when (unreadable is IOException or JsonException or UnauthorizedAccessException)
        {
            logger.LogWarning(unreadable, "The switches could not be read, so each is as it starts.");
            return new PhoneSwitches();
        }
    }

    /// <summary>False when the switches could not be kept, so they are as before after a restart.</summary>
    public bool Write(PhoneSwitches switches)
    {
        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(file))!);
            File.WriteAllText(file, JsonSerializer.Serialize(switches));
            return true;
        }
        catch (Exception unwritable) when (unwritable is IOException or UnauthorizedAccessException)
        {
            logger.LogWarning(unwritable, "The switches could not be saved.");
            return false;
        }
    }

    #endregion
}
