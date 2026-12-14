namespace Drover.Native.Session;

/// <summary>
/// What the app is, as the account menu's About dialog shows it: the version and platform a bug report asks for, and
/// saving the diagnostic log to attach to one.
/// </summary>
public sealed class AboutDrover : StackPanel
{
    #region Private Fields

    private readonly AboutViewModel model =
        ActivatorUtilities.CreateInstance<AboutViewModel>(((App)Application.Current).Services);

    private readonly StatusNote notice = new();

    #endregion

    #region Constructors

    public AboutDrover()
    {
        Spacing = Tokens.Number("DvSpace2");
        AutomationProperties.SetLiveSetting(notice, AutomationLiveSetting.Polite);

        Children.Add(Fact("Version", model.Version));
#if DROVER_PLAY
        Children.Add(new Link
        {
            Text = "Check for updates on Google Play",
            Address = "https://play.google.com/store/apps/details?id=com.forresttechnologies.drover.client",
        });
#endif
        Children.Add(Fact("Platform", model.Platform));
        Children.Add(Styles.Text(AboutViewModel.Kept, "DvTextSecondary"));
        Children.Add(SaveButton());
        Children.Add(notice);

        model.PropertyChanged += (_, _) => ShowNotice();
    }

    #endregion

    #region Private Methods

    private static Grid Fact(string label, string value)
    {
        var fact = new Grid { ColumnSpacing = Tokens.Number("DvSpace2") };
        fact.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        fact.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        var title = Styles.Text(label, "DvTextLabel");
        title.VerticalAlignment = VerticalAlignment.Center;
        fact.Children.Add(title);
        var text = Styles.Text(value);
        text.TextAlignment = TextAlignment.Right;
        text.IsTextSelectionEnabled = true;
        Grid.SetColumn(text, 1);
        fact.Children.Add(text);
        return fact;
    }

    private Button SaveButton()
    {
        var save = new Button
        {
            Kind = ButtonKind.Primary,
            Content = "Save diagnostics",
            HorizontalAlignment = HorizontalAlignment.Left,
        };
        save.Click += async (_, _) =>
        {
            save.IsEnabled = false;
            await model.SaveDiagnostics(PlatformFiles.SaveLog);
            save.IsEnabled = true;
        };
        return save;
    }

    private void ShowNotice()
    {
        notice.Kind = model.NoticeIsProblem ? NoteKind.Danger : NoteKind.Ok;
        notice.Text = model.Notice;
    }

    #endregion
}
