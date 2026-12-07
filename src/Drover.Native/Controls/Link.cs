namespace Drover.Native.Controls;

/// <summary>
/// A link: words in the color of intent that take a person to an address, underlined under the pointer or the keyboard. An address inside the app goes through
/// the app's navigator, so it is one step of history; any other address opens outside the app.
/// </summary>
public sealed partial class Link : PlainButton
{
    #region Constructors

    public Link()
    {
        (Ink, HoverInk, HoverFill, Radius) = ("DvEmber", "DvEmber", null, null);
        MinHeight = 0;
        Padding = new(0);
        HorizontalAlignment = HorizontalAlignment.Left;
        FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary["DvWeightLabel"];
        Click += (_, _) => Follow();
    }

    #endregion

    #region Properties

    public static readonly DependencyProperty AddressProperty = Dp.Register<Link, string?>(nameof(Address), null);

    public static readonly DependencyProperty TextProperty =
        Dp.Register<Link, string>(nameof(Text), string.Empty, link => link.Content = new TextBlock
        {
            Text = link.Text,
            TextWrapping = TextWrapping.Wrap,
        });

    /// <summary>Where the link goes: an address of <see cref="Addresses"/>, or an absolute address outside the app.</summary>
    public string? Address
    {
        get => (string?)GetValue(AddressProperty);
        set => SetValue(AddressProperty, value);
    }

    /// <summary>The words of the link. They say where it goes.</summary>
    public string Text
    {
        get => (string)GetValue(TextProperty);
        set => SetValue(TextProperty, value);
    }

    /// <summary>
    /// Opens an outside address beside the app instead of in its place: in a browser, a new tab. For a page a person
    /// visits and comes back from by hand, such as a host's page for a sign-in code, while the app keeps waiting.
    /// </summary>
    public bool OpensBeside { get; init; }

    /// <summary>Opens a sign-in page without replacing the form, even if the browser blocks the new tab.</summary>
    internal bool KeepsFormOpen { get; init; }

    /// <summary>Takes an address inside the app to its screen. The app sets it once, at startup.</summary>
    public static Action<string>? Opener { get; set; }

    #endregion

    #region Public Methods

    internal static Task OpenOutside(Uri address)
    {
        if (IsPlaceholder(address))
        {
            return Task.CompletedTask;
        }

        var taken = false;
        TakeForCheck(address, ref taken);
        if (taken)
        {
            return Task.CompletedTask;
        }

#if __WASM__
        if (OperatingSystem.IsBrowser())
        {
            Browser.OpenOutside(address.AbsoluteUri);
            return Task.CompletedTask;
        }
#endif
        return Launcher.LaunchUriAsync(address).AsTask();
    }

    /// <summary>
    /// Opens an outside address beside the app: a new tab in a browser, the device's own browser elsewhere. A browser
    /// that blocks the new tab gets the address in this one, so the link never does nothing.
    /// </summary>
    internal static Task OpenBeside(Uri address)
    {
        if (IsPlaceholder(address))
        {
            return Task.CompletedTask;
        }

#if __WASM__
        if (OperatingSystem.IsBrowser())
        {
            if (!Browser.OpenNewTab(address.AbsoluteUri))
            {
                Browser.OpenOutside(address.AbsoluteUri);
            }

            return Task.CompletedTask;
        }
#endif
        return Launcher.LaunchUriAsync(address).AsTask();
    }

    internal static Task OpenWithoutLeaving(Uri address)
    {
        if (IsPlaceholder(address))
        {
            return Task.CompletedTask;
        }

#if __WASM__
        if (OperatingSystem.IsBrowser())
        {
            try
            {
                // With noopener, a successful open and a blocked popup both return null.
                Browser.OpenIsolatedTab(address.AbsoluteUri, "_blank", "noopener,noreferrer");
                return Task.CompletedTask;
            }
            catch (JSException exception)
            {
                throw new DeviceCallFailedException("The sign-in page could not be opened.", exception);
            }
        }
#endif
        return PlatformShell.OpenOutside(address.AbsoluteUri);
    }

    internal static Task Download(string address)
    {
#if __WASM__
        if (OperatingSystem.IsBrowser() && Uri.TryCreate(address, UriKind.Absolute, out var uri)
            && !IsPlaceholder(uri) && uri.GetLeftPart(UriPartial.Authority) == Browser.Origin)
        {
            PlatformFiles.DownloadAddress(uri.AbsoluteUri);
        }
#endif
        return Task.CompletedTask;
    }

    internal static bool IsPlaceholder(Uri address)
    {
        var host = address.IdnHost.TrimEnd('.');
        return host.EndsWith(".invalid", StringComparison.OrdinalIgnoreCase)
            || host.Equals("invalid", StringComparison.OrdinalIgnoreCase);
    }

    #endregion

    #region Private Methods

    protected override AutomationPeer OnCreateAutomationPeer() => new RoleButtonPeer(this, AutomationControlType.Hyperlink);

    // A link stands on a line of its own, told apart by its color and weight. The underline answers the pointer and
    // the keyboard, so a screen of links is not a screen of underlines.
    protected override void Painted()
    {
        if (Content is TextBlock words)
        {
            words.TextDecorations = IsEnabled && (IsHovered || HasKeyboardFocus)
                ? Windows.UI.Text.TextDecorations.Underline
                : Windows.UI.Text.TextDecorations.None;
        }
    }

    // Compiled away in a product build. The screen checks implement it to see which address was opened outside the
    // app without starting a browser.
    static partial void TakeForCheck(Uri address, ref bool taken);

    private void Follow()
    {
        if (Address is not { Length: > 0 } address)
        {
            return;
        }

        if (Uri.TryCreate(address, UriKind.Absolute, out var outside) && outside.Scheme is "http" or "https" or "mailto")
        {
            if (KeepsFormOpen)
            {
                _ = OpenWithoutLeaving(outside);
                return;
            }

            _ = OpensBeside ? OpenBeside(outside) : OpenOutside(outside);
            return;
        }

        Opener?.Invoke(address);
    }

    #endregion
}
