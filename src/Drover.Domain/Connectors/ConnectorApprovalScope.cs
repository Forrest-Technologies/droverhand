namespace Drover.Domain.Connectors;

/// <summary>
/// What a once-per-conversation approval of a person's own computer covers. Each is asked for and given on its own:
/// approving one never approves the other.
/// </summary>
public enum ConnectorApprovalScope
{
    /// <summary>Working in the computer's folders: commands, files and agent programs.</summary>
    Folder,

    /// <summary>Seeing and using the apps on the computer's screen.</summary>
    Screen,
}
