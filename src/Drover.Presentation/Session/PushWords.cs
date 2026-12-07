namespace Drover.Ui.Session;

/// <summary>Whether this device gets notifications, as the browser and the server report it.</summary>
public enum PushState
{
    Off,
    On,
    Blocked,
    NotSupported,
    NeedsHomeScreen,
    ServerNotReady,
    NeedsDistributor,
    DeviceBlocked,
}

/// <summary>Notifications on one device, in words. Every state says what is so and what to do about it.</summary>
public static class PushWords
{
    #region Properties

    /// <summary>What a notification will and will not show, said wherever a person can turn them on or off.</summary>
    public static string Contents => "Notifications name the bot and what happened. They never show message text.";

    #endregion

    #region Public Methods

    public static string Sentence(PushState state) => state switch
    {
        PushState.On => "This device gets notifications when a bot finishes or needs you.",
        PushState.Off => "This device does not get notifications when a bot finishes or needs you.",
        PushState.Blocked => "This browser blocks notifications from DroverHand. Allow them in the browser's settings for this site, then turn them on here.",
        PushState.NeedsHomeScreen => "Add DroverHand to the Home Screen to get notifications on this device. Use the browser's share menu, then open DroverHand from the Home Screen.",
        PushState.DeviceBlocked => "Your device is blocking DroverHand notifications. Allow them in system settings, then check again.",
        PushState.NeedsDistributor => "Install and set up a UnifiedPush distributor to receive notifications on this device.",
        PushState.ServerNotReady => "This server cannot send notifications yet. Its operator must set the public HTTPS address people use to open DroverHand.",
        _ => "This browser does not support web notifications. Open DroverHand in a browser that does.",
    };

    /// <summary>The one action for a state, or null when the next step is outside Drover.</summary>
    public static string? Action(PushState state) => state switch
    {
        PushState.Off => "Turn notifications on for this device",
        PushState.On => "Turn notifications off for this device",
        _ => null,
    };

    #endregion
}
