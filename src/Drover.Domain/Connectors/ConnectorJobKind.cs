namespace Drover.Domain.Connectors;

/// <summary>What kind of work a connector job asks a person's computer to perform.</summary>
public enum ConnectorJobKind
{
    Run,
    ReadFile,
    WriteFile,
    ListFiles,
    Agent,
    ScreenWindows,
    ScreenLook,
    ScreenClick,
    ScreenType,
    ScreenKey,
    ScreenScroll,
    ScreenOpen,
    ScreenClipboardRead,
    ScreenClipboardWrite,
    ScreenNotifications,
}
