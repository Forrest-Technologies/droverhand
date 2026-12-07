namespace Drover.Ui.Pages.Extensions;

/// <summary>The sentences the extensions screen says about an extension.</summary>
public static class ExtensionWords
{
    #region Public Methods

    /// <summary>What the extension holds, in one line: its tool server, its themes, its rules.</summary>
    public static string Holds(ExtensionConnectionSummary? connection, ExtensionParts parts)
    {
        List<string> held = [];

        if (connection is not null)
        {
            held.Add($"Tool server {connection.Name}");
        }

        if (parts.Themes.Count > 0)
        {
            held.Add(Count(parts.Themes.Count, "theme"));
        }

        if (parts.Rules.Count > 0)
        {
            held.Add(Count(parts.Rules.Count, "rule"));
        }

        return held.Count > 0 ? string.Join(" · ", held) : "This extension is empty. You can remove it.";
    }

    public static string Holds(ExtensionSummary extension) => Holds(extension.Connection, extension.Parts);

    /// <summary>How Drover signs in to a tool server, in words a person reads before connecting.</summary>
    public static string Auth(string auth, string? headerName, bool asksForValue) => auth switch
    {
        "header" when asksForValue => $"A header named {headerName}. Enter its value when you connect. DroverHand stores it as a secret.",
        "header" => $"A header named {headerName}, using a secret setting you enter when you connect. DroverHand stores it as a secret.",
        "oauth" => "Each person signs in to the server from the Tools screen.",
        _ => "No credentials.",
    };

    public static string ConnectionStatus(ExtensionConnectionSummary connection) => connection.Status switch
    {
        "ready" => "Connected",
        "failed" => "Not answering",
        _ => "Connected, not listed yet",
    };

    public static string ToolState(SuggestedToolState tool) => tool.ToolId is null ? "The server does not list this tool." : string.Empty;

    /// <summary>What a setting's field says under it: the file's own help, and for a secret that it is not kept in sight.</summary>
    public static string SettingHint(ExtensionSetting setting) =>
        setting.Type is ExtensionSetting.Secret
            ? $"{setting.Help} Stored encrypted. DroverHand will not show it again.".TrimStart()
            : setting.Help;

    public static string Imported(ExtensionSummary extension) =>
        extension.Connection is { Available: true } ? $"Imported {extension.Name}. Connect its tool server below."
        : $"Imported {extension.Name}.";

    public static string Removed(ExtensionSummary extension) => $"Removed {extension.Name}.";

    public static string RemoveQuestion(ExtensionSummary extension) => $"Remove {extension.Name}?";

    /// <summary>What goes with the extension, said before a person removes it.</summary>
    public static string RemoveConsequence(ExtensionSummary extension)
    {
        List<string> gone = [];

        if (extension.Connection?.ConnectionId is not null)
        {
            gone.Add($"This also removes the connection to {extension.Connection.Name}, its credentials, and every bot's grants for its tools.");
        }

        if (extension.Parts.Themes.Count > 0)
        {
            gone.Add("Its themes will disappear. Anyone using one will return to the default look.");
        }

        if (extension.Parts.Rules.Count > 0)
        {
            gone.Add("Its rules will no longer be suggested. Rules already added to bots will stay.");
        }

        return gone.Count > 0 ? string.Join(' ', gone) : "This extension is empty, so removing it changes nothing else.";
    }

    public static string Count(int count, string thing) => count == 1 ? $"1 {thing}" : $"{count} {thing}s";

    #endregion
}
