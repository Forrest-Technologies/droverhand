namespace Drover.Native.Controls;

// Compiled into the app only for the screen checks. A link that opens an address outside the app would start a
// browser, so a check takes the address instead and sees what a person's press asked for.
public sealed partial class Link
{
    #region Properties

    /// <summary>Takes each address a link opens outside the app, in place of a browser, while set.</summary>
    internal static Action<Uri>? OpenedOutsideForCheck { get; set; }

    #endregion

    #region Private Methods

    static partial void TakeForCheck(Uri address, ref bool taken)
    {
        if (OpenedOutsideForCheck is { } seen)
        {
            seen(address);
            taken = true;
        }
    }

    #endregion
}
