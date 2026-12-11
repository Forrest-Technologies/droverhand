namespace Drover.Companion.Phone;

/// <summary>
/// Finds the app a bot names among the apps a phone can start: by the name the phone shows under its icon, whole
/// and in any case first, then by the start of it, then by any part of it. Two apps that fit as well as each other
/// are never picked between: the bot is told both names.
/// </summary>
public static class PhoneApps
{
    #region Constants

    /// <summary>The most names a refusal lists when several apps fit.</summary>
    public const int MaxNamesListed = 8;

    #endregion

    #region Public Methods

    /// <summary>The one app <paramref name="name"/> means. Throws <see cref="ConnectorRefusedException"/> when none or several fit.</summary>
    public static PhoneApp Named(IReadOnlyList<PhoneApp> apps, string name)
    {
        var wanted = name.Trim();
        var shown = ScreenJobs.Shown(wanted, "that app");

        if (wanted.Length > 0)
        {
            foreach (var fits in (Func<string, bool>[])[
                label => string.Equals(label, wanted, StringComparison.OrdinalIgnoreCase),
                label => label.StartsWith(wanted, StringComparison.OrdinalIgnoreCase),
                label => label.Contains(wanted, StringComparison.OrdinalIgnoreCase)])
            {
                List<PhoneApp> found = [.. apps.Where(app => fits(app.Name.Trim())).DistinctBy(app => app.Package, StringComparer.Ordinal)];

                if (found.Count == 1)
                {
                    return found[0];
                }

                if (found.Count > 1)
                {
                    var names = string.Join(", ", found.Take(MaxNamesListed).Select(app => ScreenJobs.Shown(app.Name, app.Package)));
                    throw new ConnectorRefusedException($"Several apps fit {shown}: {names}. Give one of those names whole.");
                }
            }
        }

        throw new ConnectorRefusedException($"No app on this phone is called {shown}. Name it as the phone shows it under its icon.");
    }

    #endregion
}


/// <summary>An app a phone can start: the name it shows for it, and its package name, which is what limits go by.</summary>
public sealed record PhoneApp(string Name, string Package);
