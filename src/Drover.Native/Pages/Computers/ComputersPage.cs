namespace Drover.Native.Pages;

/// <summary>
/// The person's own paired computers in this space. Its job: see which of your computers a bot can work on, and add or
/// remove one. Pairing opens a <see cref="Sheet"/> with the command built from the signed-in origin and a
/// <see cref="CopyButton"/>; removing acts at once with no confirmation dialog.
/// </summary>
public sealed class ComputersPage : Screen
{
    #region Private Fields

    private readonly WorkLayout layout = new();

    private readonly ComputersViewModel model = Make<ComputersViewModel>();

    private readonly ContentPresenter notice = new();

    private readonly StackPanel ready = new() { Spacing = Tokens.Number("DvSpace4") };

    private readonly Button addComputer = new()
    {
        Content = ComputersViewModel.AddComputerWords,
        Kind = ButtonKind.Primary,
        HorizontalAlignment = HorizontalAlignment.Left,
    };

    private readonly StatusNote actionProblem = new() { Kind = NoteKind.Danger };

    private readonly StackPanel list = new() { Spacing = Tokens.Number("DvSpace3") };

    private readonly Sheet pairingSheet = new() { Title = ComputersViewModel.PairingSheetTitle };

    private readonly StackPanel pairingBody = new() { Spacing = Tokens.Number("DvSpace4") };

    private string? noticeShown;

    private string? pairingShown;

    private bool updating;

    #endregion

    #region Constructors

    public ComputersPage()
    {
        Content = layout;
        layout.Body.Add(new ScreenHeader { Title = ComputersViewModel.ScreenTitle });
        layout.Body.Add(Styles.Text(ComputersViewModel.Job, "DvTextParagraph"));
        layout.Body.Add(notice);
        layout.Body.Add(ready);
        layout.Body.Add(pairingSheet);

        AutomationProperties.SetName(addComputer, ComputersViewModel.AddComputerWords);
        AutomationProperties.SetAutomationId(addComputer, "AddComputerButton");
        addComputer.Click += async (_, _) => await model.AddComputer();

        ready.Children.Add(addComputer);
        ready.Children.Add(actionProblem);
        ready.Children.Add(list);

        pairingSheet.Body = PageParts.SheetBody(pairingBody);
        pairingSheet.RegisterPropertyChangedCallback(Dialog.OpenProperty, (_, _) =>
        {
            if (!pairingSheet.Open && !updating && model.PairingOpen)
            {
                var refresh = model.PairingCommand is not null || model.PairingExpired;
                model.ClosePairing();
                if (refresh && model.State is ProjectScreenState.Ready)
                {
                    _ = model.Load();
                }
            }
        });

        model.PropertyChanged += (_, _) => Refresh();
        Unloaded += (_, _) => model.Leave();
        Refresh();
    }

    #endregion

    #region Properties

    public override string Title => "Computers · DroverHand";

    #endregion

    #region Private Methods

    protected override Task Opened(RouteMatch<Type> route) => model.Open();

    private void Refresh()
    {
        updating = true;
        try
        {
            ShowNotice();
            ShowReady();
            ShowPairing();
        }
        finally
        {
            updating = false;
        }
    }

    // The state that takes the screen's place is made once for each state, so its button keeps the focus.
    private void ShowNotice()
    {
        var state = model.State switch
        {
            ProjectScreenState.Loading => "loading",
            ProjectScreenState.Failed => $"failed:{model.LoadProblem}",
            ProjectScreenState.Ready when model.IsEmpty => "empty",
            _ => null,
        };

        if (state == noticeShown)
        {
            return;
        }

        noticeShown = state;
        notice.Shown(state is not null);
        notice.Content = state switch
        {
            null => null,
            "loading" => PageParts.Waiting(ComputersViewModel.LoadingWords),
            "empty" => Empty(),
            _ => Failed(),
        };
    }

    private void ShowReady()
    {
        var showingList = model.State is ProjectScreenState.Ready && !model.IsEmpty;
        ready.Shown(showingList);
        if (!showingList)
        {
            return;
        }

        addComputer.IsEnabled = !model.PairingLoading;
        actionProblem.Show(model.ActionProblem);
        list.Fill([.. model.Computers.Select(ComputerCard)]);
    }

    private void ShowPairing()
    {
        if (!model.PairingOpen)
        {
            pairingShown = null;
            pairingBody.Children.Clear();
            pairingSheet.Open = false;
            return;
        }

        var state = model.PairingLoading
            ? "loading"
            : model.PairingProblem is { } problem
                ? $"problem:{problem}"
                : model.PairingExpired
                    ? "expired"
                    : model.PairingCommand is { } command
                        ? $"command:{command}"
                        : "empty";

        if (state != pairingShown)
        {
            pairingShown = state;
            pairingBody.Fill(DrawPairing());
        }

        pairingSheet.Open = true;
    }

    private IEnumerable<UIElement> DrawPairing()
    {
        if (model.PairingLoading)
        {
            yield return PageParts.Waiting(ComputersViewModel.PairingLoadingWords);
            yield break;
        }

        if (model.PairingProblem is { } problem)
        {
            yield return new StatusNote { Kind = NoteKind.Danger, Text = problem };
            yield return QuietAction(ComputersViewModel.TryAgainWords, () => _ = model.AddComputer());
            yield break;
        }

        if (model.PairingExpired)
        {
            yield return new StatusNote { Kind = NoteKind.Info, Text = ComputersViewModel.PairingExpiredSentence };
            yield return QuietAction(ComputersViewModel.AddComputerWords, () => _ = model.AddComputer());
            yield break;
        }

        if (model.PairingCommand is { } command)
        {
            yield return CommandFrame(command);
            yield return Styles.Text(ComputersViewModel.PairingInstructions, "DvTextParagraph");
            yield return Styles.Text(ComputersViewModel.PairingPrivacyNotice, "DvTextSecondary");
        }
    }

    private Facet CommandFrame(string command)
    {
        var row = new Grid { ColumnSpacing = Tokens.Number("DvSpace2") };
        row.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        row.ColumnDefinitions.Add(new() { Width = GridLength.Auto });

        var words = Styles.Text(command, "DvTextMono");
        words.TextWrapping = TextWrapping.Wrap;
        words.IsTextSelectionEnabled = true;
        words.VerticalAlignment = VerticalAlignment.Center;
        AutomationProperties.SetName(words, ComputersViewModel.CommandAccessibleName(command));

        var copy = new CopyButton
        {
            Label = ComputersViewModel.CopyCommandLabel,
            Text = () => model.PairingCommand ?? string.Empty,
            VerticalAlignment = VerticalAlignment.Top,
        };
        AutomationProperties.SetAutomationId(copy, "CopyPairingCommand");
        Grid.SetColumn(copy, 1);

        row.Children.Add(words);
        row.Children.Add(copy);

        var frame = new Facet { Padding = new(Tokens.Number("DvSpace3")) };
        frame.Children.Add(row);
        return frame;
    }

    private EmptyState Empty()
    {
        var empty = new EmptyState
        {
            Cause = ComputersViewModel.EmptySentence,
            ActionLabel = ComputersViewModel.AddComputerWords,
        };
        AutomationProperties.SetAutomationId(empty, "ComputersEmptyState");
        empty.Action += async (_, _) => await model.AddComputer();
        return empty;
    }

    private EmptyState Failed()
    {
        var hasDetail = !string.IsNullOrWhiteSpace(model.LoadProblem)
            && !string.Equals(model.LoadProblem, ComputersViewModel.LoadFailedSentence, StringComparison.Ordinal);
        var failed = new EmptyState
        {
            Title = hasDetail ? ComputersViewModel.LoadFailedSentence : null,
            Cause = hasDetail ? model.LoadProblem! : ComputersViewModel.LoadFailedSentence,
            ActionLabel = ComputersViewModel.TryAgainWords,
        };
        AutomationProperties.SetAutomationId(failed, "ComputersFailedState");
        failed.Action += async (_, _) => await model.Load();
        return failed;
    }

    private Facet ComputerCard(ComputerRow row)
    {
        var name = PageParts.CardTitle(row.Name);

        var status = Styles.Text(row.StatusText, "DvTextLabel");
        var statusToken = row.Connected ? "DvOk" : "DvText3";
        status.WhenShownOrRethemed(() => status.Foreground = Tokens.Brush(status, statusToken));

        var folders = new StackPanel { Spacing = Tokens.Number("DvSpace1") };
        if (row.Folders.Count == 0)
        {
            folders.Children.Add(Styles.Text(ComputersViewModel.NoFoldersWords, "DvTextSecondary"));
        }
        else
        {
            foreach (var folder in row.Folders)
            {
                var path = Styles.Text(folder, "DvTextMono");
                path.TextWrapping = TextWrapping.Wrap;
                folders.Children.Add(path);
            }
        }

        List<UIElement> parts = [name, status, folders];

        if (row.Allowances.Count > 0)
        {
            var badges = new FlowPanel { Gap = Tokens.Number("DvSpace2") };
            foreach (var allowance in row.Allowances)
            {
                badges.Children.Add(new Badge { Text = allowance, Kind = BadgeKind.Neutral, Wraps = true });
            }

            parts.Add(badges);
        }

        var remove = new Button
        {
            Content = ComputersViewModel.RemoveWords,
            Kind = ButtonKind.Danger,
            HorizontalAlignment = HorizontalAlignment.Left,
            IsEnabled = !model.IsRemoving(row.Id),
        };
        AutomationProperties.SetName(remove, row.RemoveLabel);
        remove.Click += async (_, _) => await model.Remove(row.Id);
        parts.Add(remove);

        return PageParts.Card([.. parts]);
    }

    private static Button QuietAction(string label, Action act)
    {
        var button = new Button
        {
            Content = label,
            Kind = ButtonKind.Quiet,
            HorizontalAlignment = HorizontalAlignment.Left,
        };
        AutomationProperties.SetName(button, label);
        button.Click += (_, _) => act();
        return button;
    }

    #endregion
}
