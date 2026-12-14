namespace Drover.Native.Session;

/// <summary>
/// On a device only: which server the app is connected to, and the way to point it at another. In a browser the
/// app is served by its server, so there is no such choice and nothing is shown.
/// </summary>
public sealed class ServerChoice : StackPanel
{
    public ServerChoice()
    {
        if (((App)Application.Current).Services.GetService<IServerChoice>() is not { } choice)
        {
            Visibility = Visibility.Collapsed;
            return;
        }

        Spacing = Tokens.Number("DvSpace1");
        var host = Styles.Text(choice.Host, "DvTextMono");
        host.TextWrapping = TextWrapping.NoWrap;
        host.TextTrimming = TextTrimming.CharacterEllipsis;
        host.IsTextSelectionEnabled = true;
        ToolTipService.SetToolTip(host, choice.Host);

        var change = new Button { Content = "Use another server", HorizontalAlignment = HorizontalAlignment.Left };
        change.Click += async (_, _) => await choice.Change();
        Children.Add(Styles.Text("Server", "DvTextLabel"));
        Children.Add(host);
        Children.Add(change);
    }
}
