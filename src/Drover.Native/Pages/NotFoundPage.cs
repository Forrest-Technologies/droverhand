namespace Drover.Native.Pages;

/// <summary>What is shown at an address that has no screen.</summary>
public sealed class NotFoundPage : Screen
{
    #region Constructors

    public NotFoundPage()
    {
        var page = new Grid();
        page.Children.Add(new Yard());
        page.Children.Add(new ScrollViewer { Content = new NotFound(), IsTabStop = false });
        Content = page;
    }

    #endregion

    #region Properties

    public override string Title => "Not found - DroverHand";

    #endregion
}
