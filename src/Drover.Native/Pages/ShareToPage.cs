namespace Drover.Native.Pages;

/// <summary>
/// Choose which bot's conversation gets what another app shared, as a draft. Nothing is sent until the person sends
/// it: the share waits in the one inbox, and the chosen bot's main conversation takes it when it opens.
/// </summary>
public sealed class ShareToPage : Screen
{
    #region Private Fields

    private readonly WorkLayout layout = new();

    private readonly StackPanel column = new() { Spacing = Tokens.Number("DvSpace3") };

    private readonly ShareToViewModel model = Make<ShareToViewModel>();

    #endregion

    #region Constructors

    public ShareToPage()
    {
        column.MaxWidth = Tokens.Number("DvMeasure");
        column.HorizontalAlignment = HorizontalAlignment.Left;
        layout.Body.Add(new ScreenHeader { Title = ShareToViewModel.Heading });
        layout.Body.Add(column);
        Content = layout;
        Refresh();
    }

    #endregion

    #region Properties

    public override string Title => ShareToViewModel.Title;

    #endregion

    #region Private Methods

    protected override Task Opened(RouteMatch<Type> route) => While(model.Open());

    private async Task While(Task work)
    {
        Refresh();
        try
        {
            await work;
        }
        finally
        {
            Refresh();
        }
    }

    private void Refresh()
    {
        var parts = column.Children;
        parts.Clear();
        if (model.ShowNothing)
        {
            parts.Add(new EmptyState { Cause = ShareToViewModel.NothingCause, ActionLabel = ShareToViewModel.GoToCrewLabel, ActionHref = Addresses.Home });
            return;
        }

        if (model.LeftOut is { } leftOut)
        {
            parts.Add(new StatusNote { Kind = NoteKind.Danger, Text = leftOut });
        }

        parts.Add(WhatWasShared());
        if (model.ShowFailed)
        {
            var failed = new EmptyState { Title = ShareToViewModel.FailedTitle, Cause = model.Problem ?? string.Empty, ActionLabel = ShareToViewModel.TryAgain };
            failed.Action += async (_, _) => await While(model.Load());
            parts.Add(failed);
        }
        else if (model.ShowLoading)
        {
            parts.Add(PageParts.Waiting(ShareToViewModel.LoadingNote));
        }
        else if (model.ShowNoBots)
        {
            parts.Add(new EmptyState { Cause = ShareToViewModel.NoBotsCause, ActionLabel = ShareToViewModel.GoToCrewLabel, ActionHref = Addresses.Home });
        }
        else
        {
            parts.Add(Styles.Text(ShareToViewModel.Ask, "DvTextH2"));
            parts.Add(Styles.Text(ShareToViewModel.Note, "DvTextLabel"));
            parts.Add(Choices());
        }

        var discard = new Button { Content = new TextBlock { Text = ShareToViewModel.DiscardLabel, TextWrapping = TextWrapping.Wrap }, Command = model.DiscardCommand, HorizontalAlignment = HorizontalAlignment.Left };
        AutomationProperties.SetName(discard, ShareToViewModel.DiscardLabel);
        parts.Add(discard);
    }

    private Facet WhatWasShared()
    {
        var frame = new Facet { Padding = new(Tokens.Number("DvSpace3")) };
        var what = new NamedGroup(ShareToViewModel.WhatYouSharedLabel, "DvSpace2");
        if (model.HasText)
        {
            var text = Styles.Text(model.Excerpt, "DvTextParagraph");
            text.IsTextSelectionEnabled = true;
            what.Children.Add(text);
        }

        if (model.HasFiles)
        {
            var files = new NamedGroup(string.Empty, "DvSpace2") { Role = AutomationControlType.List };
            foreach (var (name, size) in model.Files)
            {
                var line = new Grid { ColumnSpacing = Tokens.Number("DvSpace2") };
                line.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
                var file = Styles.Text(name);
                file.MaxLines = 2;
                file.TextTrimming = TextTrimming.CharacterEllipsis;
                ToolTipService.SetToolTip(file, name);
                line.Children.Add(file);
                if (size.Length > 0)
                {
                    line.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
                    var detail = Styles.Text(size, "DvTextCaption");
                    detail.VerticalAlignment = VerticalAlignment.Center;
                    Grid.SetColumn(detail, 1);
                    line.Children.Add(detail);
                }

                files.Children.Add(line);
            }

            what.Children.Add(files);
        }

        frame.Children.Add(what);
        return frame;
    }

    private NamedGroup Choices()
    {
        var list = new NamedGroup(ShareToViewModel.Ask, "DvSpace1") { Role = AutomationControlType.List };
        foreach (var choice in model.Choices)
        {
            var face = new Grid { ColumnSpacing = Tokens.Number("DvSpace2") };
            face.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
            face.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
            var avatar = new Avatar
            {
                BotName = choice.Name,
                Hue = choice.Hue,
                Size = (int)Tokens.Number("DvAvatar32"),
                VerticalAlignment = VerticalAlignment.Center,
            };
            AutomationProperties.SetAccessibilityView(avatar, AccessibilityView.Raw);
            face.Children.Add(avatar);
            var name = Styles.Text(choice.Name);
            name.VerticalAlignment = VerticalAlignment.Center;
            Grid.SetColumn(name, 1);
            face.Children.Add(name);
            var button = new BotChoiceButton { Content = face, Command = choice.ChooseCommand };
            AutomationProperties.SetName(button, choice.Name);
            list.Children.Add(button);
        }

        return list;
    }

    #endregion
}
