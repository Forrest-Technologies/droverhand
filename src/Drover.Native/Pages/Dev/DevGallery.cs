#if DEBUG
namespace Drover.Native.Pages;

/// <summary>
/// For taking a picture of the conversation's samples with no server: a development build started with
/// <c>DROVER_DEV_GALLERY</c> set to some words shows the gallery's conversation sections whose titles hold them, in
/// place of the first screen. <c>DROVER_DEV_THEME</c> names the theme to show them in. The word <c>pane</c> shows one
/// sample conversation over its composer and status line instead, as wide as <c>DROVER_DEV_WIDTH</c> says, light or
/// black when <c>DROVER_DEV_MODE</c> says so, and thinking or with a turn of two messages when
/// <c>DROVER_DEV_STATE</c> says <c>thinking</c> or <c>turn</c>, at work on a tool when it says <c>working</c>, or after
/// a turn's work when it says <c>work</c>, with code when it says <c>code</c>, in the liveness style <c>DROVER_DEV_LIVENESS</c> names.
/// <c>DROVER_DEV_SECTION</c> shows the gallery section with that title in place of the pane's messages.
/// <c>DROVER_DEV_HEIGHT</c> makes the window that tall, for a section longer than the window.
/// <c>DROVER_DEV_OPEN</c> presses the pane's first buttons whose names hold its words, one for each word between
/// commas, a moment apart, as a person opening a turn's work and then a step of it would. The word <c>splash</c> shows the real splash alone, light when that says so.
/// The word <c>git</c> shows the git screen against samples (<see cref="GitSamples"/>).
/// Not in a product build.
/// </summary>
internal static class DevGallery
{
    #region Public Methods

    public static void ShowIfAsked(Window window)
    {
        if (Environment.GetEnvironmentVariable("DROVER_DEV_GALLERY") is not { Length: > 0 } wanted)
        {
            return;
        }

        var black = Environment.GetEnvironmentVariable("DROVER_DEV_MODE") is "black";
        if (Environment.GetEnvironmentVariable("DROVER_DEV_THEME") is { } id && BuiltInThemes.Get(id) is { } theme)
        {
            ThemeTokens.Apply(theme, black);
        }
        else if (black)
        {
            ThemeTokens.Apply(ThemeTokens.Current, black);
        }

        if (wanted is "splash")
        {
            var light = Environment.GetEnvironmentVariable("DROVER_DEV_MODE") is "light";
            window.Content = new Splash { RequestedTheme = light ? ElementTheme.Light : ElementTheme.Dark };
            return;
        }

        if (wanted is "git")
        {
            window.Content = GitSamples.Screen(window);
            return;
        }

        if (wanted is "pane")
        {
            window.Content = Pane();
            if (int.TryParse(Environment.GetEnvironmentVariable("DROVER_DEV_HEIGHT"), System.Globalization.CultureInfo.InvariantCulture, out var height))
            {
                window.AppWindow.Resize(new(window.AppWindow.Size.Width, height));
            }

            return;
        }

        var column = new StackPanel { Spacing = Tokens.Number("DvSpace5"), Padding = new(Tokens.Number("DvSpace4")) };
        foreach (var section in ChatSamples.Sections())
        {
            if (Title(section).Contains(wanted, StringComparison.OrdinalIgnoreCase))
            {
                column.Children.Add(section);
            }
        }

        var page = new ScrollViewer
        {
            Content = column,
            VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
            IsTabStop = false,
        };
        page.WhenShownOrRethemed(() => page.Background = Tokens.Brush(page, "DvBg1"));
        window.Content = page;
    }

    #endregion

    #region Private Methods

    // The pieces a conversation is made of, put together as its pane puts them, on the conversation's own surface.
    private static Grid Pane()
    {
        var pane = new Grid { HorizontalAlignment = HorizontalAlignment.Left };
        pane.RowDefinitions.Add(new() { Height = new(1, GridUnitType.Star) });
        pane.RowDefinitions.Add(new() { Height = GridLength.Auto });
        var wide = Environment.GetEnvironmentVariable("DROVER_DEV_WIDTH");
        if (double.TryParse(wide, System.Globalization.CultureInfo.InvariantCulture, out var width))
        {
            pane.Width = width;
        }

        var light = Environment.GetEnvironmentVariable("DROVER_DEV_MODE") is "light";
        pane.RequestedTheme = light ? ElementTheme.Light : ElementTheme.Dark;
        var state = Environment.GetEnvironmentVariable("DROVER_DEV_STATE");
        var working = state is "thinking" or "working";
        if (Environment.GetEnvironmentVariable("DROVER_DEV_LIVENESS") is { Length: > 0 } liveness)
        {
            ((App)Application.Current).Services.GetRequiredService<ThemeModel>().ChooseLiveness(liveness);
        }

        var list = state switch
        {
            "thinking" => ChatSamples.Thinking(),
            "working" => ChatSamples.Working(),
            "turn" => ChatSamples.Turn(),
            "work" => ChatSamples.Work(),
            "code" => ChatSamples.Code(),
            _ => ChatSamples.Finished(),
        };
        var composer = ChatSamples.ComposerAndStatus(
            new() { BotName = "Sample lead bot", Running = working }, list.Status);
        Grid.SetRow(composer, 1);
        // A gallery section in the pane's place for the messages, for pieces whose dialogs need a pane to open over.
        var pieces = Environment.GetEnvironmentVariable("DROVER_DEV_SECTION") is { Length: > 0 } title
            ? ChatSamples.Sections().Concat(ChatPieceSamples.Sections()).FirstOrDefault(section => Title(section).Equals(title, StringComparison.OrdinalIgnoreCase))
            : null;
        pane.Children.Add(pieces is null
            ? new MessageList { Model = list }
            : new ScrollViewer { Content = pieces, Padding = new(Tokens.Number("DvSpace4")), IsTabStop = false });
        pane.Children.Add(composer);
        if (Environment.GetEnvironmentVariable("DROVER_DEV_OPEN") is { Length: > 0 } open)
        {
            pane.Loaded += async (_, _) => await Press(pane, open.Split(',', StringSplitOptions.TrimEntries));
        }

        pane.WhenShownOrRethemed(() => pane.Background = Tokens.Brush(pane, "DvBg0"));
        return pane;
    }

    private static async Task Press(DependencyObject root, IReadOnlyList<string> names)
    {
        foreach (var name in names)
        {
            await Task.Delay(TimeSpan.FromSeconds(1));
            var button = Buttons(root).FirstOrDefault(found => AutomationProperties.GetName(found).Contains(name, StringComparison.OrdinalIgnoreCase));
            if (button is not null && FrameworkElementAutomationPeer.CreatePeerForElement(button) is IInvokeProvider peer)
            {
                peer.Invoke();
            }
        }
    }

    private static IEnumerable<ButtonBase> Buttons(DependencyObject root)
    {
        for (var index = 0; index < VisualTreeHelper.GetChildrenCount(root); index++)
        {
            var child = VisualTreeHelper.GetChild(root, index);
            if (child is ButtonBase button)
            {
                yield return button;
            }

            foreach (var inner in Buttons(child))
            {
                yield return inner;
            }
        }
    }

    private static string Title(GallerySection section) =>
        section.Children.OfType<TextBlock>().FirstOrDefault()?.Text ?? string.Empty;

    #endregion
}
#endif
