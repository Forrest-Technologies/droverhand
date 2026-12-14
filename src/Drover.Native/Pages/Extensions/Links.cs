namespace Drover.Native.Pages;

/// <summary>The links of the extensions screens, as tall as a control.</summary>
internal static class Links
{
    #region Public Methods

    public static Link Plain(string text, string address) => new()
    {
        Text = text,
        Address = address,
        MinHeight = Targets.Minimum,
        VerticalContentAlignment = VerticalAlignment.Center,
    };

    #endregion
}
